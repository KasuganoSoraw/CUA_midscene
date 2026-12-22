"""Installed as cua_sdk. The host supplies a Node-compatible executable."""

from pathlib import Path


def runtime_root() -> Path:
    """Absolute directory for GDECLAW_COMPUTER_USE_ROOT."""
    return Path(__file__).resolve().parent / "runtime"
