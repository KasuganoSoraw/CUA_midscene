"""Local teaching CLI. The host Agent supplies visual reasoning and writes the trace."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
sys.path.insert(0, str(ROOT / "lib"))
TERMINAL = {"completed", "failed", "cancelled"}


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    # A concurrent Windows status reader can briefly block replacement.
    for attempt in range(10):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def controls(folder):
    # A detached process has no stdin. Keep the recorder's control channel alive.
    while not (folder / "stop").exists():
        time.sleep(0.25)
    yield "stop"


def worker(folder, display):
    def publish(event, **fields):
        save(folder / "state.json", dict(session=str(folder), pid=os.getpid(), state=event, **fields))

    try:
        from cua_recorder.cli import _select_display, RecorderOverlay, RecordingSession
        from cua_recorder.media import inspect_media, require_recording_capabilities

        capabilities = inspect_media()
        require_recording_capabilities(capabilities)
        session = RecordingSession(capabilities=capabilities, display=_select_display(display),
                                   output_root=folder, overlay_factory=RecorderOverlay)

        def update(event, **fields):
            if event not in TERMINAL:
                publish(event, **fields)

        result = session.run(controls(folder), update)
        publish("cancelled" if result.get("cancelled") else "completed", **result)
    except Exception as error:
        publish("failed", error=str(error))


def prepare(output, display):
    output.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="teaching-", dir=output))
    with (folder / "worker.log").open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-I", "-X", "utf8", str(SCRIPT), "_worker", str(folder), "--display-id", display],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=ROOT,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008,  # DETACHED_PROCESS
        )
    for _ in range(200):
        if (folder / "state.json").exists():
            return status(folder)
        if process.poll() is not None:
            break
        time.sleep(0.1)
    (folder / "stop").touch()
    raise RuntimeError(f"悬浮框启动失败或超时，请查看 {folder / 'worker.log'}")


def status(folder):
    info = read(folder / "state.json")
    if info["state"] not in TERMINAL and sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x00100000, False, info["pid"])  # SYNCHRONIZE
        try:
            if not handle or kernel.WaitForSingleObject(wintypes.HANDLE(handle), 0) != 258:
                info = read(folder / "state.json")
                if info["state"] not in TERMINAL:
                    raise RuntimeError(f"录制进程已退出或不可访问，请检查 {folder / 'worker.log'}")
        finally:
            if handle:
                kernel.CloseHandle(wintypes.HANDLE(handle))
    return info


def evidence(index, item):
    raw = item["action"].strip()
    event = raw.split()[0].split(":")[0].lower()
    kind = {
        "lclick": "click", "ldoubleclick": "doubleClick", "ldblclick": "doubleClick",
        "rclick": "rightClick", "rdoubleclick": "rightClick", "type": "input",
        "paste": "input", "press": "keyboard", "hotkey": "keyboard",
    }.get(event, "aiAct")
    result = {k: item[k] for k in ("timestamp", "coords", "path", "screenshot_full",
                                   "screenshot_crop", "screenshot_reference") if item.get(k) is not None}
    result.update(step_idx=index, type=kind, event=event)
    if kind == "input":
        result["value"] = "{{input_%d}}" % index
    elif kind == "keyboard":
        result["key"] = raw[len(event):].lstrip(": ")
    return result


def preprocess(root):
    from cua_record.log_processor import LogProcessor
    from cua_record.screenshot_processor import VideoScreenshotExtractor

    source = root / "inputs" / f"{root.name}.txt"
    with contextlib.redirect_stdout(sys.stderr):
        LogProcessor().process_log_file(str(source), str(root / f"{root.name}_processed_log.json"))
        items, _, _ = VideoScreenshotExtractor().process_project(str(root))
    if not items:
        raise ValueError("未检测到操作，请重新录制")
    actions = [evidence(i, item) for i, item in enumerate(items, 1)]
    save(root / "actions.json", actions)
    return dict(actions=str(root / "actions.json"), count=len(actions),
                trace=str(root / f"{root.name}_trace.json"))


def require_text(obj, key, where):
    if not isinstance(obj, dict) or not isinstance(obj.get(key), str) or not obj[key].strip():
        raise ValueError(f"{where}.{key} 需要非空字符串")
    return obj[key].strip()


def finalize(root, output):
    actions = read(root / "actions.json")
    trace = read(root / f"{root.name}_trace.json")
    skill = trace["skill"]
    name, description, goal = [require_text(skill, field, "skill")
                               for field in ("name", "description", "goal")]
    steps = trace["trajectory"]
    if not actions or not isinstance(steps, list) or len(steps) != len(actions):
        raise ValueError(f"trajectory 必须包含 {len(actions)} 个步骤")
    lines = [f"# {name}", "", description, "", f"目标：{goal}", ""]
    for i, (step, action) in enumerate(zip(steps, actions), 1):
        label = f"step {i}"
        if step.get("step_idx") != i:
            raise ValueError(f"{label} 编号错误")
        caption = step["caption"]
        for key in ("observation", "action", "expectation"):
            require_text(caption, key, label)
        operation = caption["operation"]
        kind = action["type"]
        if operation.get("type") != kind:
            raise ValueError(f"{label} 应为 {kind}")
        if kind != "keyboard":
            require_text(operation, "prompt", label)
        if kind == "input":
            require_text(operation, "locatePrompt", label)
        for field in ("value", "key"):
            if field in action and operation.get(field) != action[field]:
                raise ValueError(f"{label} 请沿用 actions.json 中的 {field}")
        lines.append(f"{i}. {caption['action'].strip()}")
    output.mkdir(parents=True, exist_ok=True)
    target = output / "steps.md"
    with target.open("x", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    return dict(steps=str(target), count=len(steps))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("doctor", "displays", "prepare", "_worker", "status", "stop", "preprocess", "finalize"):
        cmd = commands.add_parser(name)
        if name in ("prepare", "_worker"):
            cmd.add_argument("--display-id", required=True)
        if name in ("prepare", "finalize"):
            cmd.add_argument("--output", type=Path, required=name == "prepare")
        if name not in ("doctor", "displays", "prepare"):
            cmd.add_argument("session", type=Path)
    args = parser.parse_args()
    command = args.command
    if command in ("doctor", "displays", "prepare", "_worker") and sys.platform != "win32":
        parser.error("录制需要交互式 Windows 桌面")
    if command in ("doctor", "displays"):
        from cua_recorder.cli import main as recorder_cli
        if command == "doctor":
            import importlib.metadata
            for spec in (ROOT / "requirements.txt").read_text().splitlines():
                package, version = spec.split("==")
                if importlib.metadata.version(package) != version:
                    raise RuntimeError(f"需要 {spec}，请重新执行 setup.py")
            import cv2, numpy  # Verify binary imports before recording.
        return recorder_cli([command])
    if command == "prepare":
        result = prepare(args.output.resolve(), args.display_id)
    else:
        folder = args.session.resolve()
        if command == "_worker":
            worker(folder, args.display_id)
            return 0
        result = status(folder)
        if command == "stop" and result["state"] not in TERMINAL:
            (folder / "stop").touch()
            result["stop_requested"] = True
        if command in ("preprocess", "finalize"):
            if result["state"] != "completed":
                raise ValueError(f"录制尚未完成，当前状态 {result['state']}")
            root = (folder / result["recording_id"]).resolve()
            if root.parent != folder or not root.name.startswith("Recording_"):
                raise ValueError("无效的录制目录")
            result = preprocess(root) if command == "preprocess" else finalize(root, args.output or root)
    print(json.dumps(result, ensure_ascii=False))
    return int(result.get("state") == "failed")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
