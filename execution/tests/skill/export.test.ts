import assert from 'node:assert/strict';
import { access, mkdir, mkdtemp, readFile, readdir, realpath, rm, symlink, writeFile } from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import test from 'node:test';
import { readFixtureZip, useArchivePython } from '../helpers/archive-python.js';
import { backupGenerationSkill } from '../../review/service/generation-backup.js';
import { synchronizeGeneration } from '../../review/service/generation-sync.js';
import { createSkillArchive, ensureSkillArchive } from '../../cua/skills/archive.js';
import { availableSkillName, occupiedSkillNames } from '../../cua/skills/names.js';
import { listSkills } from '../../cua/skills/assets.js';
import { resolveSkillExportRoot } from '../../cua/data-paths.js';
import { createSkillFixture } from '../helpers/skill-fixture.js';

test('ZIP 直接包含单个 Skill 文件与证据，没有额外临时目录包装', async (t) => {
  const options = { pythonExecutable: useArchivePython(t) };
  const root = await mkdtemp(path.join(os.tmpdir(), 'cua-skill-zip-'));
  try {
    const source = await createSkillFixture(path.join(root, 'skills'));
    await writeFile(path.join(source, 'source', '定位图.png'), 'image bytes');
    const zipPath = path.join(root, 'alarm-query.zip');
    await createSkillArchive(source, 'alarm-query', zipPath, options);
    const entries = readFixtureZip(await readFile(zipPath));
    assert.deepEqual(Object.keys(entries).sort(), ['SKILL.md', 'cua-manifest.json', 'source/processed-log-sc.json', 'source/showui-trace.json', 'source/定位图.png', 'task.json', 'task.yaml']);
    assert.equal(new TextDecoder().decode(entries['source/定位图.png']), 'image bytes');
    await assert.rejects(createSkillArchive(source, 'alarm-query', path.join(source, 'archive.zip')), /不能位于/);
    await assert.rejects(createSkillArchive(source, 'alarm-query', zipPath, options), /EEXIST/);
    await ensureSkillArchive(source, 'alarm-query', zipPath, options);
    await writeFile(path.join(source, 'source', '定位图.png'), 'other bytes');
    await assert.rejects(ensureSkillArchive(source, 'alarm-query', zipPath, options), /不一致|mismatch/);
    await writeFile(zipPath, 'broken');
    await assert.rejects(ensureSkillArchive(source, 'alarm-query', zipPath, options), /损坏|Invalid/);
    assert.equal(await readFile(zipPath, 'utf8'), 'broken');
    const outside = path.join(root, 'outside');
    await mkdir(outside);
    await symlink(outside, path.join(source, 'linked'), 'junction');
    await assert.rejects(createSkillArchive(source, 'alarm-query', path.join(root, 'unsafe.zip')), /符号链接/);
  } finally { await rm(root, { recursive: true, force: true }); }
});

test('普通 Skill 的规范名称及实际目录名均参与重名检查，但不进入工作台列表', async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'cua-skill-names-'));
  try {
    await mkdir(path.join(root, 'different-directory'));
    await writeFile(path.join(root, 'different-directory', 'SKILL.md'), '---\nname: alarm-query\n---\n');
    await mkdir(path.join(root, 'broken-skill'));
    await writeFile(path.join(root, 'broken-skill', 'SKILL.md'), 'not frontmatter');
    const names = await occupiedSkillNames(root);
    assert.ok(names.has('different-directory'));
    assert.ok(names.has('alarm-query'));
    assert.ok(names.has('broken-skill'));
    assert.deepEqual(await listSkills(root), []);
    assert.equal(availableSkillName('alarm-query', names, () => 'a3f91c'), 'alarm-query-a3f91c');
    assert.equal(availableSkillName('free-name', names, () => { throw new Error('must not need random'); }), 'free-name');
    await assert.rejects(access(path.join(root, 'different-directory', 'task.json')));
  } finally { await rm(root, { recursive: true, force: true }); }
});

test('冲突后缀保持 64 字符限制、合法名称和有限尝试', () => {
  const name = 'a'.repeat(64);
  assert.equal(availableSkillName(name, new Set([name]), () => 'abcdef').length, 64);
  let index = 0;
  const occupied = new Set(['alarm-query', 'alarm-query-abcdef']);
  assert.equal(availableSkillName('alarm-query', occupied, () => ['abcdef', '123456'][index++]), 'alarm-query-123456');
  assert.throws(() => availableSkillName('alarm-query', occupied, () => 'abcdef'), /未占用/);
  assert.throws(() => availableSkillName('alarm-query', occupied, () => '../bad'), /随机后缀/);
});

test('临时根支持系统默认与配置优先级，拒绝正式根及链接别名下的导出', async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'cua-export-path-'));
  const previous = process.env.CUA_SKILL_EXPORT_TEMP_ROOT;
  const skills = path.join(root, 'skills');
  const executionRoot = path.join(root, 'execution');
  try {
    process.env.CUA_SKILL_EXPORT_TEMP_ROOT = '';
    assert.equal(await resolveSkillExportRoot(skills, executionRoot), await realpath(os.tmpdir()));
    delete process.env.CUA_SKILL_EXPORT_TEMP_ROOT;
    await writeFile(path.join(root, '.env'), `CUA_SKILL_EXPORT_TEMP_ROOT=${path.join(root, 'from-env')}\n`);
    assert.match(await resolveSkillExportRoot(skills, executionRoot), /from-env$/);
    await writeFile(path.join(root, '.env.local'), `CUA_SKILL_EXPORT_TEMP_ROOT=${path.join(root, 'from-local')}\n`);
    assert.match(await resolveSkillExportRoot(skills, executionRoot), /from-local$/);
    process.env.CUA_SKILL_EXPORT_TEMP_ROOT = path.join(root, 'process-temp');
    assert.match(await resolveSkillExportRoot(skills, executionRoot), /process-temp$/);
    for (const invalid of ['relative', skills, path.join(skills, 'exports')]) {
      process.env.CUA_SKILL_EXPORT_TEMP_ROOT = invalid;
      await assert.rejects(resolveSkillExportRoot(skills, executionRoot), /绝对路径|不得位于/);
    }
    await mkdir(skills);
    await symlink(skills, path.join(root, 'alias'), 'junction');
    process.env.CUA_SKILL_EXPORT_TEMP_ROOT = path.join(root, 'alias', 'exports');
    await assert.rejects(resolveSkillExportRoot(skills, executionRoot), /不得位于/);
    assert.deepEqual(await readdir(skills), []);
    const file = path.join(root, 'not-directory');
    await writeFile(file, 'file');
    process.env.CUA_SKILL_EXPORT_TEMP_ROOT = file;
    await assert.rejects(resolveSkillExportRoot(skills, executionRoot), /不可用/);
  } finally {
    if (previous === undefined) delete process.env.CUA_SKILL_EXPORT_TEMP_ROOT; else process.env.CUA_SKILL_EXPORT_TEMP_ROOT = previous;
    await rm(root, { recursive: true, force: true });
  }
});

test('备份从指定 executionRoot 解析 Python，重试校验旧包且不覆盖损坏的备份', async (t) => {
  const python = useArchivePython(t);
  const root = await mkdtemp(path.join(os.tmpdir(), 'cua-archive-backup-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const skills = path.join(root, 'skills');
  const draft = path.join(root, 'draft');
  const executionRoot = path.join(root, 'execution');
  await createSkillFixture(skills);
  await writeFile(path.join(root, '.env.local'), `CUA_PYTHON_EXECUTABLE=${python}\n`);
  const backup = () => backupGenerationSkill(skills, draft, 'alarm-query', executionRoot);
  const zip = await backup();
  assert.ok(zip);
  assert.equal(await backup(), zip);
  await writeFile(zip, 'broken');
  await assert.rejects(backup(), /损坏|Invalid/);
  assert.equal(await readFile(zip, 'utf8'), 'broken');
});

test('工作台发现损坏的草稿 ZIP 时，在删除和上传之前停止', async (t) => {
  const python = useArchivePython(t);
  const dataRoot = await mkdtemp(path.join(os.tmpdir(), 'cua-broken-draft-'));
  t.after(() => rm(dataRoot, { recursive: true, force: true }));
  const skillsRoot = path.join(dataRoot, 'skills');
  const draftRoot = path.join(dataRoot, 'workbench', 'drafts', 'draft');
  await createSkillFixture(draftRoot);
  const old = await createSkillFixture(skillsRoot);
  await writeFile(path.join(dataRoot, '.env.local'), `CUA_PYTHON_EXECUTABLE=${python}\n`);
  await writeFile(path.join(draftRoot, 'alarm-query.zip'), 'broken');
  const calls: string[] = [];
  await assert.rejects(synchronizeGeneration({
    dataRoot, skillsRoot, executionRoot: path.join(dataRoot, 'execution'),
    log: () => {}, beforeDelete: () => { calls.push('delete'); },
  }, {
    draftRoot, skillName: 'alarm-query', cardId: 'card', recordingId: 'recording',
    phase: 'publishing', error: '', log: '',
  }, { publish: async () => { calls.push('publish'); } }), /损坏|Invalid/);
  assert.deepEqual(calls, []);
  await access(path.join(old, 'SKILL.md'));
});
