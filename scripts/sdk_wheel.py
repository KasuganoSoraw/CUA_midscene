"""Package a verified Component into one host-platform wheel, without Node itself."""

from __future__ import annotations

import base64
import configparser
import csv
import hashlib
import io
import re
import sysconfig
import tempfile
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.component_manifest import ComponentValidationError, verify_component


def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def pack_sdk(component: Path, output: Path, *, force: bool = False) -> Path:
    manifest = verify_component(component)
    version = manifest["version"]
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version):
        raise ComponentValidationError(f"SDK 版本需要数字版本号：{version}")
    # npm installs native binaries (e.g. sharp) for the build host.
    platform = sysconfig.get_platform().replace("-", "_").replace(".", "_")
    tag = f"py3-none-{platform}"
    stem = f"cua_sdk-{version}"
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"{stem}-{tag}.whl"
    if target.exists() and not force:
        raise FileExistsError(f"SDK 已存在，使用 --force 重建：{target}")

    runtime = component / "runtime"
    for asset in ("dist/review/web/index.html", "node_modules/@midscene/core/package.json",
                  "node_modules/@midscene/computer/package.json"):
        if not (runtime / asset).is_file():
            raise ComponentValidationError(f"SDK runtime 缺少 {asset}")

    with tempfile.TemporaryDirectory(dir=output) as tmp:
        staged = Path(tmp) / target.name
        with ZipFile(staged, "w", ZIP_DEFLATED) as wheel:
            _write_sdk(wheel, component, manifest, stem, tag)
        staged.replace(target)
    return target


def _write_sdk(wheel: ZipFile, component: Path, manifest: dict, stem: str, tag: str) -> None:
    info = f"{stem}.dist-info"
    records = io.StringIO(newline="")
    writer = csv.writer(records)
    seen = set()

    def add(name: str, data: bytes) -> None:
        if name in seen or ".." in name.split("/") or "\\" in name or name.startswith("/"):
            raise ComponentValidationError(f"SDK 文件路径冲突或非法：{name}")
        seen.add(name)
        wheel.writestr(name, data)
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")
        writer.writerow([name, "sha256=" + digest.decode("ascii"), len(data)])

    packages = manifest["python"]["packages"]
    internal = {_normalized(p["distribution"]) for p in packages}
    requires = set()
    python = {manifest["python"]["requiresPython"]}
    scripts = {}
    licenses = []
    for package in packages:
        module = package["module"]
        with ZipFile(component / package["wheel"]) as src:
            meta_path, = [n for n in src.namelist() if n.endswith(".dist-info/METADATA")]
            prefix = meta_path.removesuffix("METADATA")
            meta = BytesParser().parsebytes(src.read(meta_path))
            if _normalized(meta["Name"]) != _normalized(package["distribution"]):
                raise ComponentValidationError(f"发行包名不匹配：{module}")
            if meta["Requires-Python"]:
                python.add(meta["Requires-Python"])
            for req in meta.get_all("Requires-Dist", []):
                if _normalized(re.split(r"[^A-Za-z0-9._-]", req, 1)[0]) not in internal:
                    requires.add(req)
            entries = prefix + "entry_points.txt"
            if entries in src.namelist():
                config = configparser.ConfigParser(interpolation=None)
                config.optionxform = str
                config.read_string(src.read(entries).decode())
                for key, value in config["console_scripts"].items():
                    if key in scripts:
                        raise ComponentValidationError(f"CLI 重名：{key}")
                    scripts[key] = value
            for name in src.namelist():
                if name.endswith("/"):
                    continue
                if name.startswith(module + "/"):
                    add(name, src.read(name))
                elif name.startswith(prefix + "licenses/"):
                    license_path = module + "/" + name.removeprefix(prefix + "licenses/")
                    add(f"{info}/licenses/{license_path}", src.read(name))
                    licenses.append(license_path)
            if module + "/__init__.py" not in seen:
                raise ComponentValidationError(f"缺少 Python 包：{module}")

    add("cua_sdk/__init__.py", Path(__file__).with_name("sdk_resources.py").read_bytes())
    runtime = component / "runtime"
    for file in sorted(runtime.rglob("*")):
        if file.is_file():
            add("cua_sdk/runtime/" + file.relative_to(runtime).as_posix(), file.read_bytes())

    metadata = [
        "Metadata-Version: 2.4", "Name: cua-sdk", f"Version: {manifest['version']}",
        "Summary: Computer Use SDK with Midscene runtime",
        "Requires-Python: " + ",".join(sorted(python)),
        *(f"Requires-Dist: {req}" for req in sorted(requires)),
        *(f"License-File: {path}" for path in licenses),
    ]
    add(f"{info}/METADATA", ("\n".join(metadata) + "\n\n").encode())
    add(f"{info}/WHEEL", (
        f"Wheel-Version: 1.0\nGenerator: cua-sdk\nRoot-Is-Purelib: false\nTag: {tag}\n"
    ).encode())
    entries = "[console_scripts]\n" + "".join(f"{k} = {v}\n" for k, v in scripts.items())
    add(f"{info}/entry_points.txt", entries.encode())
    writer.writerow([f"{info}/RECORD", "", ""])
    wheel.writestr(f"{info}/RECORD", records.getvalue().encode())
