import { execFileSync } from 'node:child_process';
import path from 'node:path';
import type { TestContext } from 'node:test';
import { fileURLToPath } from 'node:url';

export function useArchivePython(t: TestContext): string {
  const old = process.env.PYTHONPATH;
  const src = fileURLToPath(new URL('../../../record/src/', import.meta.url));
  process.env.PYTHONPATH = [src, old].filter(Boolean).join(path.delimiter);
  t.after(() => {
    if (old === undefined) delete process.env.PYTHONPATH;
    else process.env.PYTHONPATH = old;
  });
  return archivePython();
}

function archivePython(): string {
  const python = process.env.CUA_PYTHON_EXECUTABLE || (process.platform === 'win32' ? 'python' : 'python3');
  return execFileSync(python, ['-c', 'import sys; print(sys.executable)'], { encoding: 'utf8' }).trim();
}

// Independent reader for small generated test archives.
export function readFixtureZip(bytes: Uint8Array): Record<string, Buffer> {
  const data = execFileSync(archivePython(), ['-c', `
import base64, io, json, sys, zipfile
with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())) as z:
    assert len(z.namelist()) == len(set(z.namelist()))
    print(json.dumps({n: base64.b64encode(z.read(n)).decode() for n in z.namelist()}))
`], { input: bytes, encoding: 'utf8' });
  const entries: Record<string, string> = JSON.parse(data);
  return Object.fromEntries(Object.entries(entries).map(([name, value]) => [name, Buffer.from(value, 'base64')]));
}
