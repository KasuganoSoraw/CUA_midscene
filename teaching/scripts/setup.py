"""Provision an isolated Windows recording environment."""
import argparse
import os
from pathlib import Path
import platform
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheelhouse", type=Path)
    args = parser.parse_args()
    if (sys.platform != "win32" or sys.version_info[:2] != (3, 12)
            or platform.machine().lower() not in ("amd64", "x86_64") or sys.maxsize < 2**32):
        parser.error("需要 Windows x64 和 64 位 CPython 3.12")
    env = Path(os.environ["LOCALAPPDATA"]) / "CUATeaching" / "py312"
    python = env / "Scripts/python.exe"
    if not python.is_file():
        venv.create(env, with_pip=True)
    pip = [str(python), "-I", "-m", "pip"]
    options = []
    if args.wheelhouse:
        if not args.wheelhouse.is_dir():
            parser.error("离线 wheelhouse 目录不存在")
        options = ["--no-index", "--find-links", str(args.wheelhouse.resolve())]
    subprocess.run([*pip, "--disable-pip-version-check", "install", "--only-binary=:all:",
                    *options, "-r", str(ROOT / "requirements.txt")], check=True)
    subprocess.run([*pip, "check"], check=True)
    print(f"Python: {python}", flush=True)
    return subprocess.call([str(python), "-I", str(ROOT / "scripts/teach.py"), "doctor"])


if __name__ == "__main__":
    sys.exit(main())
