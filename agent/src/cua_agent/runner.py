"""一次调用内无状态、可测试的 CUA Agent Tool Calling loop。"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal, TypeAlias, cast
from uuid import uuid4

from .contracts import (
    InvocationRequest,
    InvocationResult,
    InvocationStatus,
    JsonValue,
    ToolTrace,
)
from .definition import CUA_AGENT_DEFINITION, load_agent_definition
from .events import AgentEvent, AgentEventType
from .model import (
    ModelClient,
    ModelContentDelta,
    ModelMessage,
    ModelResponse,
    ModelStreamComplete,
    ModelToolCall,
)
from .openai_compatible import ModelRequestError
from .runtime_client import (
    CancellationCheck,
    ManagedRuntimeClientProtocol,
    RuntimeCancelledError,
    RuntimeClientProtocol,
    RuntimeEventSink,
    RuntimeMethodError,
    RuntimeProgressEvent,
)
from .tools import CuaToolRegistry, ToolDefinition, create_cua_tool_registry

EventSinkResult: TypeAlias = Awaitable[None] | None
EventSink: TypeAlias = Callable[[AgentEvent], EventSinkResult]
RuntimeClientFactory: TypeAlias = Callable[[], ManagedRuntimeClientProtocol]
FinalResponseMode: TypeAlias = Literal["structured", "plain"]
logger = logging.getLogger(__name__)

FINAL_RESPONSE_PROTOCOL = """
## 最终响应协议

当你不再调用 Tool 时，只输出一个 JSON object，不要添加 Markdown code fence：
{"status":"completed","reply":"..."}
或
{"status":"needs-input","reply":"..."}
`reply` 使用调用方任务所使用的语言；调用方明确指定其他语言时遵循其要求。
""".strip()

RESPONSE_LANGUAGE_ENV = "CUA_AGENT_LANGUAGE"

RESPONSE_LANGUAGE_POLICIES: dict[str, str] = {
    "zh-CN": """
## 回复语言规则

要求的回复语言是中文。

所有面向调用方的自然语言回复必须使用中文，包括执行前说明、执行过程中的
进度说明、需要调用方补充信息时的追问、错误解释和最终执行结果。

仅当调用方在任务中明确要求使用其他语言回复时，才改用该语言。

不得翻译 Tool 参数、执行参数、机器可读数据，以及必须输入到目标应用
中的文本（如任务要求输入「Hello」时必须原样输入，不得译为 你好）。
""".strip(),
    "en-US": """
## Response Language Policy

The required response language is English.

All user-facing natural-language communications MUST use English,
including execution status messages, progress updates, clarification
requests, error explanations, and final responses.

Only change the response language when the caller explicitly requests
another language in the task.

Do not translate tool arguments, execution parameters, machine-readable
data, or text that must be entered into the target application (if the
task requires typing 「你好」, type 「你好」 as-is, never translate it
to Hello).
""".strip(),
}

DEFAULT_RESPONSE_LANGUAGE = "zh-CN"


def _response_language() -> str:
    """当前 Invocation 的回复语言（zh-CN / en-US），默认 zh-CN。

    与 ``response_language_policy`` 同读 CUA_AGENT_LANGUAGE；未设置时
    默认中文（固定事件文案原行为）。
    """
    language = os.environ.get(RESPONSE_LANGUAGE_ENV, "").strip().lower()
    return "en-US" if language.startswith("en") else "zh-CN"


def _event_text(zh: str, en: str) -> str:
    """固定事件文案按当前回复语言选择中英文。"""
    return zh if _response_language() == "zh-CN" else en


def response_language_policy() -> str | None:
    """读取 CUA_AGENT_LANGUAGE 并返回对应的回复语言规则文本。

    每次 Invocation 初始化时调用（不在 import 阶段缓存）：宿主执行链路
    每次唤起 CUA 都重建 env，中途切换 UI 语言后下一次 invocation 即生效。
    未设置或值不认识时返回 ``None``（不注入语言规则，行为与之前一致）。
    """
    language = os.environ.get(RESPONSE_LANGUAGE_ENV, "").strip().lower()
    if language.startswith("zh"):
        policy = RESPONSE_LANGUAGE_POLICIES["zh-CN"]
    elif language.startswith("en"):
        policy = RESPONSE_LANGUAGE_POLICIES["en-US"]
    else:
        # 语言注入链排查关键信号：env 未到达进程内 runner 时落此处，
        # 语言规则不注入，回复语言回落 instructions.md 主体语言。
        logger.warning(
            "CUA response language policy NOT injected: %s unset or invalid "
            "(value=%r); replies will follow the instructions language",
            RESPONSE_LANGUAGE_ENV, language,
        )
        return None
    logger.info(
        "CUA response language policy injected: %s=%s",
        RESPONSE_LANGUAGE_ENV, language,
    )
    return policy

FINALIZATION_PROTOCOL = """
## 成功终态回复

最近一次终态 Tool 已成功完成本次任务。不得再调用、建议调用或模拟调用任何 Tool。
不得通过新的 GUI 操作确认或验证结果。

只根据原始任务和已有 Tool Result，按照以下规则输出面向调用方的普通文本：

### 1. 执行结果
- 简要说明本次电脑操作的实际执行情况，不声称未执行的操作已成功。
- 操作过程可以概括，不需要逐步复述全部操作。
- 如果任务仅涉及电脑操作，没有信息读取结果，正常简要说明执行结果。

### 2. 观察与读取结果
- 检查 Tool Result 中的 `executor.midsceneResult`，包括 Replay 的
  `read-step-*` 和自适应执行返回的 `aiActOutput`。
- 凡是 Tool 已直接返回的界面观察、查询或读取信息，必须在最终 `reply`
  中忠实反馈，不得仅以“任务已完成”或操作摘要代替。
- 文件名、列表项目、参数名称、数值、单位及其对应关系等具体信息，
  应准确、完整地保留，不得因简化回复而遗漏。
- 如果读取结果与操作步骤混合在同一段 `aiActOutput` 中，应提取其中
  已获得的观察信息，并与简要操作摘要一同返回。
- 只传递 Tool 已经取得的信息，不额外分析业务含义，不推测、补充或
  编造未确认的内容；无法确认的信息应如实说明。
- 不回显密码、Token 等敏感信息。

### 3. 执行报告与产物
- `cua_execute` 的 Tool Result 包含非空 `reportPath` 时，必须在最终回复中
  原样返回该路径，不得修改或省略。
- 执行报告路径是最终自然语言回复中唯一允许出现的执行产物路径。
- 不要返回 `runDir`、`finalScreenshotPath`、resolved/prompt/result/source
  文件路径或其他内部运行路径。
- 不得为了补充或验证业务信息而重新读取截图、执行报告或执行任何 GUI
  操作；这些执行产物由调用方自行消费和分析。

### 4. 回复格式
- 使用调用方任务所使用的语言；调用方明确指定其他语言时遵循其要求。
- 优先保证读取结果完整，其次保持操作摘要简洁，避免无关说明。
- 只输出普通文本，不要输出 JSON、`status`/`reply` envelope 或
  Markdown code fence。
""".strip()


def _initial_messages(
    task: str,
    instructions: str = CUA_AGENT_DEFINITION.instructions,
    language_policy: str | None = None,
) -> list[ModelMessage]:
    # 语言规则合并进首条 System Prompt（不追加新的 system message，
    # 保持既有"messages 只能在开头包含一个 system message"的不变式）。
    content = f"{instructions}\n\n{FINAL_RESPONSE_PROTOCOL}"
    if language_policy:
        content = f"{content}\n\n{language_policy}"
    return [
        ModelMessage(role="system", content=content),
        ModelMessage(role="user", content=task),
    ]


def _failed_execution_output(
    call: ModelToolCall, error: Exception,
) -> dict[str, JsonValue] | None:
    if call.name != "cua_execute" or not isinstance(error, RuntimeMethodError):
        return None
    if error.details is None:
        return None
    report = error.details.get("reportPath")
    if not isinstance(report, str) or not report.strip() or "\n" in report or "\r" in report:
        return None
    if not (PureWindowsPath(report).is_absolute() or PurePosixPath(report).is_absolute()):
        return None
    return {"reportPath": report}


class CuaAgent:
    """供 Host Adapter 或 Review 调试入口调用的高层无状态 Agent。"""

    def __init__(
        self,
        model_client: ModelClient,
        runtime_client_factory: RuntimeClientFactory,
        *,
        data_root: str | None = None,
        max_turns: int = 8,
        create_invocation_id: Callable[[], str] | None = None,
        freeform_only: bool = False,
    ) -> None:
        if max_turns <= 0:
            raise ValueError("max_turns 必须大于 0")
        self._model_client = model_client
        self._runtime_client_factory = runtime_client_factory
        self._data_root = data_root
        self._freeform_only = freeform_only
        self._max_turns = max_turns
        self._create_invocation_id = create_invocation_id or (lambda: str(uuid4()))

    async def invoke(
        self,
        request: InvocationRequest,
        *,
        event_sink: EventSink | None = None,
        cancelled: CancellationCheck | None = None,
    ) -> InvocationResult:
        invocation_id = request.invocation_id or self._create_invocation_id()
        await _emit(event_sink, AgentEvent(
            invocation_id, "agent.started",
            _event_text("CUA Agent 已启动", "CUA Agent started"),
        ))
        try:
            _check_cancelled(cancelled)
            async with self._runtime_client_factory() as runtime_client:
                task, tools, instructions = self._invocation_context(request, runtime_client)
                return await self._run_loop(
                    invocation_id,
                    task,
                    tools,
                    instructions=instructions,
                    event_sink=event_sink,
                    cancelled=cancelled,
                )
        except RuntimeCancelledError as error:
            await _emit(event_sink, AgentEvent(invocation_id, "cancelled", str(error)))
            return InvocationResult(
                invocation_id=invocation_id,
                status=InvocationStatus.CANCELLED,
                reply=str(error),
                error=str(error),
            )
        except ModelRequestError as error:
            logger.exception("CUA Agent 模型请求失败：%s", error)
            message = error.user_message
            await _emit(event_sink, AgentEvent(invocation_id, "failed", message))
            return InvocationResult(
                invocation_id=invocation_id,
                status=InvocationStatus.FAILED,
                reply=message,
                error=message,
            )
        except Exception as error:
            message = str(error) or error.__class__.__name__
            await _emit(event_sink, AgentEvent(invocation_id, "failed", message))
            return InvocationResult(
                invocation_id=invocation_id,
                status=InvocationStatus.FAILED,
                reply=message,
                error=message,
            )

    def _invocation_context(
        self, request: InvocationRequest, runtime: RuntimeClientProtocol,
    ) -> tuple[str, CuaToolRegistry, str]:
        expected = request.execution
        if expected is None:
            expected = {"strategy": "freeform", "goal": request.task}
        if self._freeform_only and expected["strategy"] != "freeform":
            raise ValueError("freeform_only=True 不接受结构化任务绑定")
        task = request.task + "\n\n调用方确认的 cua_execute 参数，必须原样使用：\n" + json.dumps(
            expected, ensure_ascii=False,
        )
        tools = create_cua_tool_registry(
            runtime, data_root=self._data_root, freeform_only=self._freeform_only,
            expected_execution=expected,
        )
        instructions = load_agent_definition(
            freeform_only=self._freeform_only,
        ).instructions
        return task, tools, instructions

    async def _run_loop(
        self,
        invocation_id: str,
        task: str,
        tools: CuaToolRegistry,
        *,
        instructions: str,
        event_sink: EventSink | None,
        cancelled: CancellationCheck | None,
    ) -> InvocationResult:
        messages = _initial_messages(task, instructions, response_language_policy())
        traces: list[ToolTrace] = []

        for turn in range(1, self._max_turns + 1):
            _check_cancelled(cancelled)
            await _emit_turn(event_sink, invocation_id, turn)
            response = await _stream_model_turn(
                self._model_client,
                tuple(messages),
                tools.definitions,
                invocation_id,
                turn,
                event_sink,
                cancelled,
                response_mode="structured",
            )
            if not response.tool_calls:
                return await self._finish_response(
                    invocation_id, response, traces, turn, event_sink
                )
            messages.append(
                ModelMessage(
                    role="assistant",
                    content=response.content,
                    tool_calls=response.tool_calls,
                )
            )
            for call in response.tool_calls:
                result = await self._run_tool_call(
                    invocation_id, turn, call, tools, messages, traces, event_sink, cancelled
                )
                if result is not None:
                    return result
        return await self._max_turns_result(invocation_id, traces, event_sink)

    async def _max_turns_result(
        self, invocation_id: str, traces: list[ToolTrace], event_sink: EventSink | None,
    ) -> InvocationResult:
        message = _event_text(
            f"Agent 在 {self._max_turns} 轮内未生成最终结果",
            f"Agent did not produce a final result within {self._max_turns} turns",
        )
        await _emit(event_sink, AgentEvent(invocation_id, "failed", message))
        return InvocationResult(
            invocation_id=invocation_id, status=InvocationStatus.FAILED,
            reply=message, tool_calls=tuple(traces), error=message,
        )

    async def _finish_response(
        self, invocation_id: str, response: ModelResponse, traces: list[ToolTrace],
        turn: int, event_sink: EventSink | None,
    ) -> InvocationResult:
        if response.content is None:
            raise ValueError("Agent model 缺少最终回复")
        status = (
            InvocationStatus.NEEDS_INPUT
            if response.final_status == "needs-input"
            else InvocationStatus.COMPLETED
        )
        event_type: AgentEventType = (
            "needs-input" if status is InvocationStatus.NEEDS_INPUT else "agent.completed"
        )
        await _emit(
            event_sink,
            AgentEvent(
                invocation_id,
                event_type,
                response.content,
                {"turn": turn, "reply": response.content.strip()},
            ),
        )
        return InvocationResult(
            invocation_id=invocation_id,
            status=status,
            reply=response.content.strip(),
            tool_calls=tuple(traces),
        )


    async def _run_tool_call(
        self, invocation_id: str, turn: int, call: ModelToolCall,
        tools: CuaToolRegistry, messages: list[ModelMessage], traces: list[ToolTrace],
        event_sink: EventSink | None, cancelled: CancellationCheck | None,
    ) -> InvocationResult | None:
        _check_cancelled(cancelled)
        await _emit_tool_started(event_sink, invocation_id, turn, call)
        if call.name == "cua_execute":
            await _emit(
                event_sink,
                AgentEvent(
                    invocation_id,
                    "execution.started",
                    _event_text(
                        "Computer-Use 执行已开始",
                        "Computer-Use execution started",
                    ),
                    {"callId": call.call_id, "turn": turn},
                ),
            )
        try:
            result = await tools.call(
                call.name,
                call.arguments,
                cancelled=cancelled,
                on_event=(
                    _runtime_progress_sink(event_sink, invocation_id, turn, call)
                    if call.name == "cua_execute" and event_sink is not None
                    else None
                ),
            )
        except RuntimeCancelledError:
            raise
        except Exception as error:
            return await self._failed_tool_call(
                invocation_id, turn, call, traces, event_sink, error
            )
        await self._record_tool_result(invocation_id, turn, call, traces, event_sink, result)

        messages.append(
            ModelMessage(
                role="tool",
                content=json.dumps(result, ensure_ascii=False),
                tool_call_id=call.call_id,
            )
        )
        if _is_terminal_tool_success(call, result):
            return await self._finalize(
                invocation_id,
                messages,
                traces,
                turn=turn + 1,
                event_sink=event_sink,
                cancelled=cancelled,
            )

        return None

    @staticmethod
    def _cua_execute_failure_reply(output: dict | None) -> str:
        """cua_execute 失败时面向调用方的 reply（按当前语言切换）。"""
        reply = _event_text(
            "本次电脑操作未能正常完成。",
            "This computer operation did not complete normally.",
        )
        if output is not None:
            reply += _event_text(
                f"\n执行报告：{output['reportPath']}",
                f"\nExecution report: {output['reportPath']}",
            )
        else:
            reply += _event_text(
                "\n本次没有可用的执行报告。",
                "\nNo execution report is available for this run.",
            )
        reply += _event_text(
            "\n未自动重试或切换执行模式，详细错误已保留在诊断信息中。",
            "\nNo automatic retry or mode switch was performed; the "
            "detailed error is preserved in the diagnostic information.",
        )
        return reply

    async def _failed_tool_call(
        self, invocation_id: str, turn: int, call: ModelToolCall, traces: list[ToolTrace],
        event_sink: EventSink | None, error: Exception,
    ) -> InvocationResult:
        message = str(error) or error.__class__.__name__
        output = _failed_execution_output(call, error)
        if call.name == "cua_execute":
            reply = self._cua_execute_failure_reply(output)
        else:
            reply = _event_text(
                f"{call.name} 执行失败：{message}",
                f"{call.name} failed: {message}",
            )
        traces.append(
            ToolTrace(
                call_id=call.call_id,
                tool=call.name,
                input=dict(call.arguments),
                status="failed",
                output=output,
                error=message,
            )
        )
        await _emit(
            event_sink,
            AgentEvent(
                invocation_id,
                "tool.completed",
                _event_text(f"{call.name} 执行失败", f"{call.name} failed"),
                {
                    "callId": call.call_id,
                    "tool": call.name,
                    "turn": turn,
                    "status": "failed",
                    "error": message,
                    **({"output": output} if output is not None else {}),
                },
            ),
        )
        failed_message = reply if call.name == "cua_execute" else message
        await _emit(event_sink, AgentEvent(invocation_id, "failed", failed_message, output))
        return InvocationResult(
            invocation_id=invocation_id,
            status=InvocationStatus.FAILED,
            reply=reply,
            tool_calls=tuple(traces),
            data=output,
            error=message,
        )

    async def _record_tool_result(
        self, invocation_id: str, turn: int, call: ModelToolCall, traces: list[ToolTrace],
        event_sink: EventSink | None, result: dict[str, JsonValue],
    ) -> None:
        traces.append(
            ToolTrace(
                call_id=call.call_id,
                tool=call.name,
                input=dict(call.arguments),
                status="succeeded",
                output=result,
            )
        )
        await _emit(
            event_sink,
            AgentEvent(
                invocation_id,
                "tool.completed",
                _event_text(f"{call.name} 执行完成", f"{call.name} completed"),
                {
                    "callId": call.call_id,
                    "tool": call.name,
                    "turn": turn,
                    "status": "succeeded",
                    "output": result,
                },
            ),
        )

    async def _finalize(
        self,
        invocation_id: str,
        messages: list[ModelMessage],
        traces: list[ToolTrace],
        *,
        turn: int,
        event_sink: EventSink | None,
        cancelled: CancellationCheck | None,
    ) -> InvocationResult:
        _check_cancelled(cancelled)
        finalization_messages = _build_finalization_messages(
            messages, language_policy=response_language_policy(),
        )
        response = _normalize_final_response(
            await _await_model_response(
                self._model_client.complete(finalization_messages, ()),
                cancelled,
            ),
            "plain",
        )
        _check_cancelled(cancelled)
        if response.content is None:
            raise ValueError("Agent model 缺少最终回复")
        reply = response.content
        await _emit(
            event_sink,
            AgentEvent(
                invocation_id,
                "agent.completed",
                reply,
                {"turn": turn, "reply": reply},
            ),
        )
        return InvocationResult(
            invocation_id=invocation_id,
            status=InvocationStatus.COMPLETED,
            reply=reply,
            tool_calls=tuple(traces),
        )


def _is_terminal_tool_success(
    call: ModelToolCall,
    result: Mapping[str, object],
) -> bool:
    return call.name == "cua_execute" and result.get("status") == "succeeded"


def _build_finalization_messages(
    messages: list[ModelMessage],
    instructions: str | None = None,
    *,
    language_policy: str | None = None,
) -> tuple[ModelMessage, ...]:
    if not messages or messages[0].role != "system" or messages[0].content is None:
        raise ValueError("Agent messages 必须以包含内容的 system message 开头")
    if any(message.role == "system" for message in messages[1:]):
        raise ValueError("Agent messages 只能在开头包含一个 system message")
    # 语言策略追加在 FINAL_RESPONSE_PROTOCOL 之后：先剥语言策略再剥协议，
    # 避免 removesuffix 因尾部多了语言规则而失配（残留会让 instructions
    # 里重复语言规则）。剥离的语言规则随后按参数重新拼回，保证 finalize
    # 阶段的最终回复同样受语言约束。
    system_content = messages[0].content
    policy = language_policy or ""
    if policy and system_content.endswith(f"\n\n{policy}"):
        system_content = system_content.removesuffix(f"\n\n{policy}")
    active_instructions = instructions or system_content.removesuffix(
        f"\n\n{FINAL_RESPONSE_PROTOCOL}",
    )
    final_instructions = f"{active_instructions}\n\n{FINALIZATION_PROTOCOL}"
    if policy:
        final_instructions = f"{final_instructions}\n\n{policy}"
    return (
        ModelMessage(role="system", content=final_instructions),
        *messages[1:],
    )


async def _emit_turn(event_sink: EventSink | None, invocation_id: str, turn: int) -> None:
    await _emit(event_sink, AgentEvent(
        invocation_id, "progress",
        _event_text(
            f"正在进行第 {turn} 轮任务判断",
            f"Processing turn {turn}",
        ),
        {"turn": turn},
    ))


async def _emit_tool_started(
    event_sink: EventSink | None,
    invocation_id: str,
    turn: int,
    call: ModelToolCall,
) -> None:
    await _emit(
        event_sink,
        AgentEvent(
            invocation_id,
            "tool.started",
            _event_text(f"正在调用 {call.name}", f"Calling {call.name}"),
            {
                "callId": call.call_id,
                "tool": call.name,
                "turn": turn,
                "arguments": call.arguments,
            },
        ),
    )


def _runtime_progress_sink(
    event_sink: EventSink | None,
    invocation_id: str,
    turn: int,
    call: ModelToolCall,
) -> RuntimeEventSink:
    async def forward(event: RuntimeProgressEvent) -> None:
        await _emit(
            event_sink,
            AgentEvent(
                invocation_id,
                "execution.progress",
                event.message,
                {
                    "callId": call.call_id,
                    "tool": call.name,
                    "turn": turn,
                    **event.data,
                },
            ),
        )

    return forward


async def _stream_model_turn(
    model_client: ModelClient,
    messages: tuple[ModelMessage, ...],
    definitions: tuple[ToolDefinition, ...],
    invocation_id: str,
    turn: int,
    event_sink: EventSink | None,
    cancelled: CancellationCheck | None,
    *,
    response_mode: FinalResponseMode,
) -> ModelResponse:
    response: ModelResponse | None = None
    stream = model_client.stream(messages, definitions)
    while True:
        try:
            item = await _next_model_item(stream, cancelled)
        except StopAsyncIteration:
            break
        _check_cancelled(cancelled)
        if isinstance(item, ModelStreamComplete):
            response = item.response
        elif not isinstance(item, ModelContentDelta):
            raise ValueError("模型流包含未知事件")
    if response is None:
        raise ValueError("模型流缺少完整响应")
    if response.tool_calls:
        if response.content is not None and response.content.strip():
            explanation = response.content.strip()
            await _emit(
                event_sink,
                AgentEvent(invocation_id, "assistant.started", data={"turn": turn}),
            )
            await _emit(
                event_sink,
                AgentEvent(
                    invocation_id,
                    "assistant.delta",
                    data={"turn": turn, "text": explanation},
                ),
            )
            await _emit(
                event_sink,
                AgentEvent(invocation_id, "assistant.completed", data={"turn": turn}),
            )
        return response
    return _normalize_final_response(response, response_mode)


def _normalize_final_response(
    response: ModelResponse,
    response_mode: FinalResponseMode,
) -> ModelResponse:
    if response_mode == "structured":
        return _structured_final_response(response)
    return ModelResponse(content=_plain_final_reply(response))


def _structured_final_response(response: ModelResponse) -> ModelResponse:
    if response.tool_calls:
        raise ValueError("结构化最终响应不得包含 Tool call")
    if response.content is None or not response.content.strip():
        raise ValueError("结构化最终响应缺少 content")
    if response.final_status is not None:
        return ModelResponse(
            content=response.content.strip(),
            final_status=response.final_status,
        )
    try:
        value: object = json.loads(response.content)
    except json.JSONDecodeError as error:
        raise ValueError("结构化最终响应必须是单个 JSON object") from error
    if not isinstance(value, dict) or set(value) != {"status", "reply"}:
        raise ValueError("结构化最终响应必须且只能包含 status 和 reply")
    status = value.get("status")
    reply = value.get("reply")
    if status not in ("completed", "needs-input"):
        raise ValueError("结构化最终响应 status 无效")
    if not isinstance(reply, str) or not reply.strip():
        raise ValueError("结构化最终响应 reply 必须是非空字符串")
    return ModelResponse(
        content=reply.strip(),
        final_status=cast(Literal["completed", "needs-input"], status),
    )


def _plain_final_reply(response: ModelResponse) -> str:
    if response.tool_calls:
        raise ValueError("普通最终响应不得包含 Tool call")
    if response.content is None or not response.content.strip():
        raise ValueError("普通最终响应缺少 content")
    reply = response.content.strip()
    contains_envelope = "{" in reply and '"status"' in reply and '"reply"' in reply
    if reply.startswith("{") or reply.startswith("```") or contains_envelope:
        raise ValueError("普通最终响应不得包含 JSON envelope 或 Markdown code fence")
    return reply


async def _next_model_item(
    stream: AsyncIterator[ModelContentDelta | ModelStreamComplete],
    cancelled: CancellationCheck | None,
) -> ModelContentDelta | ModelStreamComplete:
    async def read_next() -> ModelContentDelta | ModelStreamComplete:
        return await anext(stream)

    pending = asyncio.create_task(read_next())
    try:
        while not pending.done():
            _check_cancelled(cancelled)
            await asyncio.wait({pending}, timeout=0.1)
        _check_cancelled(cancelled)
        return pending.result()
    finally:
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


async def _await_model_response(
    response: Awaitable[ModelResponse],
    cancelled: CancellationCheck | None,
) -> ModelResponse:
    pending = asyncio.ensure_future(response)
    try:
        while not pending.done():
            _check_cancelled(cancelled)
            await asyncio.wait({pending}, timeout=0.1)
        _check_cancelled(cancelled)
        return pending.result()
    finally:
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


async def _emit(event_sink: EventSink | None, event: AgentEvent) -> None:
    if event_sink is None:
        return
    result = event_sink(event)
    if inspect.isawaitable(result):
        await result


def _check_cancelled(cancelled: CancellationCheck | None) -> None:
    if cancelled is not None and cancelled():
        raise RuntimeCancelledError("CUA Agent invocation 已取消")
