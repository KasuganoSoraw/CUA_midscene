"""Build the standalone teaching skill without installing runtime dependencies."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile


def build_skill(repository: Path, output: Path, force: bool = False) -> Path:
    name = "computer-use-teaching"
    target = output / f"{name}.zip"
    if target.exists() and not force:
        raise FileExistsError(f"{target} 已存在，使用 --force 覆盖")
    files = {
        path: repository / "teaching" / path for path in (
            "SKILL.md", "requirements.txt", "scripts/setup.py", "scripts/teach.py",
            "references/semantic-generation.md",
        )
    }
    files["lib/cua_record/LICENSE"] = repository / "record/LICENSE"
    for module in ("log_processor.py", "screenshot_processor.py"):
        files[f"lib/cua_record/{module}"] = repository / "record/src/cua_record" / module
    recorder = repository / "recorder/src/cua_recorder"
    if not (recorder / "session.py").is_file():
        raise FileNotFoundError(recorder / "session.py")
    for source in sorted(recorder.glob("*.py")):
        files[f"lib/cua_recorder/{source.name}"] = source
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        archive = Path(temp) / target.name
        with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
            bundle.writestr(f"{name}/lib/cua_record/__init__.py", "")
            for path, source in files.items():
                bundle.write(source, f"{name}/{path}")
        archive.replace(target)
    return target
