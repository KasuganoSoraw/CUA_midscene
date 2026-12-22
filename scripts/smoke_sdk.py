"""Run with the interpreter that installed cua-sdk. No source paths or GUI required."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--javascript", default=os.getenv("GDECLAW_JS_RUNTIME_EXECUTABLE") or "node")
    args = parser.parse_args()
    executable = shutil.which(args.javascript)
    if not executable:
        parser.error("请用 --javascript 指定 Node.js 可执行文件")
    # -I excludes both PYTHONPATH and the checkout, including when run from the repo.
    probe = subprocess.check_output(
        [sys.executable, "-I", "-c", """
import cua_sdk, cua_record, cua_recorder
from cua_agent import CuaAgent, InvocationRequest
from cua_agent.events import AgentEvent
from cua_agent.runtime_client import JsonlRuntimeClient, RuntimeProcessConfig
from cua_agent.openai_compatible import OpenAICompatibleModelClient
from importlib.metadata import distribution
import json
sdk = distribution("cua-sdk")
for module in ("cua_agent", "cua_record", "cua_recorder"):
    if not sdk.locate_file(module + "/__main__.py").is_file():
        raise RuntimeError(module)
print(json.dumps(str(cua_sdk.runtime_root())))
"""],
        text=True,
    )
    root = Path(json.loads(probe))
    for asset in ("dist/review/web/index.html", "package.json", "schemas",
                  "node_modules/@midscene/computer/package.json"):
        if not (root / asset).exists():
            raise RuntimeError(f"缺少 SDK 资源：{root / asset}")
    request = {
        "schemaVersion": "1.0", "requestId": "sdk-smoke", "method": "catalog",
        "payload": {"action": "list-scenes"},
    }
    result = subprocess.run(
        [executable, str(root / "dist/runtime-bridge/worker.js")],
        cwd=root, input=json.dumps(request) + "\n", text=True, encoding="utf-8",
        stdout=subprocess.PIPE, check=True, timeout=30,
    )
    response = json.loads(result.stdout)
    if response.get("requestId") != request["requestId"] or response.get("ok") is not True:
        raise RuntimeError(f"Runtime bridge 返回失败：{response}")
    print(f"CUA SDK smoke OK: {root}")


if __name__ == "__main__":
    main()
