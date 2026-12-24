import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from scripts.build_teaching_skill import build_skill

REPO = Path(__file__).resolve().parents[1]


class TeachingTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "示教 测试"
        archive = build_skill(REPO, self.folder)
        with ZipFile(archive) as bundle:
            bundle.extractall(self.folder)
        skill = self.folder / "computer-use-teaching"
        self.cli = skill / "scripts/teach.py"
        self.root = self.folder / "Recording_20261224_123456"
        self.inputs = self.root / "inputs"
        self.inputs.mkdir(parents=True)
        self.state = self.folder / "state.json"
        self.state.write_text(json.dumps(dict(state="completed", recording_id=self.root.name)))

    def run_cli(self, command, *args, success=True):
        proc = subprocess.run([sys.executable, "-I", "-X", "utf8", str(self.cli),
                               command, str(self.folder), *args], cwd=self.folder,
                              capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode == 0, success, proc.stderr)
        return json.loads(proc.stdout) if success else proc.stderr

    def test_bundle(self):
        skill = self.cli.parents[1]
        for path in ("SKILL.md", "scripts/setup.py", "references/semantic-generation.md",
                     "lib/cua_recorder/overlay_win32.py", "requirements.txt"):
            self.assertTrue((skill / path).is_file())
        self.assertFalse((skill / "lib/cua_record/trace_generator.py").exists())
        with self.assertRaises(FileExistsError):
            build_skill(REPO, self.folder)
        self.assertEqual(self.run_cli("status")["state"], "completed")
        self.state.write_text('{"state":"cancelled"}')
        self.assertIn("cancelled", self.run_cli("preprocess", success=False))

    def test_extracted_workflow(self):
        import cv2
        import numpy as np

        video = self.inputs / f"{self.root.name}.mp4"
        writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"mp4v"), 10, (640, 480))
        self.assertTrue(writer.isOpened())
        for _ in range(20):
            writer.write(np.zeros((480, 640, 3), dtype=np.uint8))
        writer.release()
        messages = [(0, json.dumps({"0": {"width": 640, "height": 480}})),
                    (500, "LClick at (130, 130)"), (520, "LRelease at (130, 130)"),
                    (600, "Key Press: x"), (700, "Key Press: y"), (900, "Recording Stopped")]
        log = self.inputs / f"{self.root.name}.txt"
        log.write_text("".join(json.dumps(dict(timestamp=f"00:00:00.{ms:03d}", message=msg))
                               + "\n" for ms, msg in messages))
        result = self.run_cli("preprocess")
        actions = json.loads(Path(result["actions"]).read_text(encoding="utf-8"))
        self.assertEqual([a["type"] for a in actions], ["click", "input"])
        self.assertNotIn("xy", json.dumps(actions))
        for action in actions:
            self.assertTrue((self.root / action["screenshot_crop"]).is_file())
        trace = Path(result["trace"])
        data = dict(skill=dict(name="测试", description="示教", goal="录入"), trajectory=[])
        trace.write_text(json.dumps(data))
        self.assertIn("trajectory", self.run_cli("finalize", success=False))
        for i, action in enumerate(actions, 1):
            op = dict(type=action["type"], prompt="搜索框")
            if i == 2:
                op.update(locatePrompt="搜索框", value="xy")
            data["trajectory"].append(dict(step_idx=i, caption=dict(
                observation="界面", action="点击搜索框" if i == 1 else "输入{{input_2}}",
                expectation="更新", operation=op)))
        trace.write_text(json.dumps(data))
        self.assertIn("value", self.run_cli("finalize", success=False))
        op["value"] = "{{input_2}}"
        trace.write_text(json.dumps(data))
        target = self.folder / "结果"
        self.run_cli("finalize", "--output", target)
        self.assertIn("2. 输入{{input_2}}", (target / "steps.md").read_text(encoding="utf-8"))
        self.assertIn("FileExistsError", self.run_cli("finalize", "--output", target, success=False))

    def test_worker_control(self):
        # Run the packaged worker with a simulated desktop in an isolated interpreter.
        script = """
import runpy, sys
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock
entry = runpy.run_path(sys.argv[1])
folder = Path(sys.argv[2])
cli = ModuleType('cua_recorder.cli')
media = ModuleType('cua_recorder.media')
sys.modules[cli.__name__] = cli
sys.modules[media.__name__] = media
media.inspect_media = Mock()
media.require_recording_capabilities = Mock()
cli.RecorderOverlay = object()
cli._select_display = Mock()
cli.RecordingSession = Mock()
def run(stream, emit):
    emit('armed')
    assert entry['status'](folder)['state'] == 'armed'
    emit('recording')
    (folder / 'stop').touch()
    assert next(stream) == 'stop'
    return dict(recording_id='Recording_1')
cli.RecordingSession.return_value.run.side_effect = run
entry['worker'](folder, '0')
assert cli.RecordingSession.call_args.kwargs['overlay_factory'] is cli.RecorderOverlay
assert entry['status'](folder)['state'] == 'completed'
"""
        subprocess.run([sys.executable, "-I", "-c", script, str(self.cli), str(self.folder)],
                       check=True)
