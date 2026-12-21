"""Create and verify single-Skill ZIPs without extracting untrusted entries."""

import argparse
import os
import stat
import sys
from pathlib import Path
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile
from zlib import error as ZlibError


def _files(root: Path) -> dict[str, Path]:
    files = {}
    pending = list(root.iterdir())
    while pending:
        item = pending.pop()
        info = item.lstat()
        if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or stat.S_ISLNK(info.st_mode) or not item.resolve().is_relative_to(root)):
            raise ValueError("invalid Skill link")
        name = item.relative_to(root).as_posix()
        if ":" in name or "\\" in name:
            raise ValueError("invalid Skill path")
        if stat.S_ISREG(info.st_mode):
            files[name] = item
        elif stat.S_ISDIR(info.st_mode):
            pending.extend(item.iterdir())
        else:
            raise ValueError("invalid Skill entry")
    return files


def _verify(archive: ZipFile, files: dict[str, Path]) -> None:
    entries = archive.infolist()
    if len(entries) != len(files) or {e.filename for e in entries} != files.keys():
        raise ValueError("unexpected or duplicate ZIP entry")
    for entry in entries:
        source = files[entry.filename]
        if (entry.orig_filename != entry.filename or entry.file_size != source.stat().st_size
                or stat.S_ISLNK(entry.external_attr >> 16) or entry.flag_bits & 1):
            raise ValueError("invalid ZIP entry")
        with source.open("rb") as expected, archive.open(entry) as actual:
            while True:
                data = expected.read(65536)
                if data != actual.read(65536):
                    raise ValueError("ZIP content mismatch")
                if not data:
                    break


def process(action: str, root: Path, target: Path) -> None:
    root = root.resolve(strict=True)
    if action not in ("create", "verify") or not root.is_dir() or target.resolve().is_relative_to(root):
        raise ValueError("invalid archive location")
    files = _files(root)
    if action == "verify":
        if not stat.S_ISREG(target.lstat().st_mode):
            raise ValueError("not a regular archive")
        with ZipFile(target) as archive:
            _verify(archive, files)
        return

    # Only clean up an output created by this invocation.
    stream = open(target, "x+b", opener=lambda path, flags: os.open(path, flags, 0o600))
    try:
        with stream:
            with ZipFile(stream, "w", ZIP_DEFLATED, compresslevel=6, strict_timestamps=False) as archive:
                for name, source in files.items():
                    archive.write(source, name)
            with ZipFile(stream) as archive:
                _verify(archive, files)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("create", "verify"))
    parser.add_argument("root", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    try:
        process(args.action, args.root, args.target)
    except FileExistsError:
        print("SKILL_ZIP_EXISTS", file=sys.stderr)
        return 1
    except (BadZipFile, ValueError, EOFError, ZlibError, NotImplementedError):
        print("SKILL_ZIP_INVALID", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
