"""Computer-Use 录制后处理能力。"""

from pathlib import Path

__all__ = ["run_pipeline"]


def run_pipeline(project_name: str, *, language: str = "zh-CN") -> Path:
    # ZIP 操作无需加载视频处理与模型客户端。
    from .pipeline import run_pipeline as run

    return run(project_name, language=language)
