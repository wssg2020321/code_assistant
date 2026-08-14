import json
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage


def format_content(content: Any) -> str:
    """把 message content 规范成可读字符串。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False, default=str))
            else:
                parts.append(str(item))
        return "\n".join(p for p in parts if p)
    return str(content)


def print_section(title: str, body: str) -> None:
    body = (body or "").strip()
    if not body:
        return
    print(f"\n[{title}]")
    print(body)
    print("-" * 40, flush=True)


def _reasoning_of(msg: Any) -> str:
    reasoning = ""
    if isinstance(getattr(msg, "additional_kwargs", None), dict):
        reasoning = msg.additional_kwargs.get("reasoning_content") or ""
    if not reasoning:
        reasoning = getattr(msg, "reasoning_content", None) or ""
    return str(reasoning or "")


def print_ai_message(msg: AIMessage, round_idx: int, node: str = "") -> None:
    """打印一轮模型输出：思考 → 工具调用 → 最终文本。"""
    prefix = f"{node} · " if node else ""
    print_section(f"{prefix}思考 #{round_idx}", _reasoning_of(msg))

    if msg.tool_calls:
        lines = []
        for call in msg.tool_calls:
            name = call.get("name", "")
            args = call.get("args", {})
            call_id = call.get("id", "")
            try:
                args_text = json.dumps(args, ensure_ascii=False, indent=2)
            except TypeError:
                args_text = str(args)
            lines.append(f"- 工具: {name}\n  id: {call_id}\n  参数:\n{args_text}")
        print_section(f"{prefix}工具调用 #{round_idx}", "\n".join(lines))

    content = format_content(msg.content)
    if content and not msg.tool_calls:
        title = "最终结果" if node in ("", "coder") else f"{prefix}输出"
        print_section(title, content)
    elif content:
        print_section(f"{prefix}模型文本 #{round_idx}", content)


def print_tool_message(msg: ToolMessage) -> None:
    name = getattr(msg, "name", "") or "unknown"
    call_id = getattr(msg, "tool_call_id", "") or ""
    body = format_content(msg.content)
    header = f"工具结果 · {name}"
    if call_id:
        header += f" ({call_id})"
    print_section(header, body or "(空结果)")


def print_stream_update(chunk: dict, round_counter: list[int]) -> None:
    """解析 astream(updates) 的每个节点更新并打印。"""
    StreamPrinter._print_updates(chunk, round_counter, skip_ai_body=False)


def _unpack_stream_item(item: Any) -> tuple[tuple, str | None, Any]:
    """Normalize astream yields with subgraphs + multiple stream modes."""
    if not isinstance(item, tuple):
        return ((), None, item)
    if len(item) == 3:
        ns, mode, data = item
        return (ns or (), str(mode), data)
    if len(item) == 2:
        a, b = item
        if isinstance(a, str) and a in ("updates", "messages", "values", "custom"):
            return ((), a, b)
        return (a or (), None, b)
    return ((), None, item)


class StreamPrinter:
    """实时打印思考 token、工具调用与工具结果。

    父图把 coder 子图当成一个节点；必须 astream(subgraphs=True)，
    否则要等整轮 coder（含全部工具循环）结束才有 updates。
    """

    def __init__(self) -> None:
        self.round_counter = [0]
        self._streamed_reasoning = False
        self._streamed_content = False
        self._open_section: str | None = None
        self._seen_tool_calls: set[str] = set()
        self._seen_tool_results: set[str] = set()

    def consume(self, item: Any) -> None:
        ns, mode, data = _unpack_stream_item(item)
        if mode == "messages" or (
            mode is None and isinstance(data, tuple) and len(data) == 2
        ):
            self._on_messages(data, ns)
            return
        if mode in (None, "updates") and isinstance(data, dict):
            self._on_updates(data, ns)

    def close(self) -> None:
        self._end_section()

    def _node_label(self, ns: tuple, fallback: str = "") -> str:
        if fallback:
            return fallback
        if not ns:
            return ""
        last = str(ns[-1]) if ns else ""
        return last.split(":")[0] if last else ""

    def _begin_section(self, title: str) -> None:
        if self._open_section == title:
            return
        self._end_section()
        print(f"\n[{title}]", flush=True)
        self._open_section = title

    def _end_section(self) -> None:
        if self._open_section:
            print("\n" + "-" * 40, flush=True)
            self._open_section = None

    def _on_messages(self, data: Any, ns: tuple) -> None:
        msg = data
        meta: dict = {}
        if isinstance(data, tuple) and len(data) == 2:
            msg, meta = data
            if not isinstance(meta, dict):
                meta = {}
        node = str(meta.get("langgraph_node") or self._node_label(ns) or "")
        prefix = f"{node} · " if node else ""

        if isinstance(msg, ToolMessage):
            call_id = getattr(msg, "tool_call_id", "") or ""
            if call_id and call_id in self._seen_tool_results:
                return
            if call_id:
                self._seen_tool_results.add(call_id)
            self._end_section()
            print_tool_message(msg)
            return

        if not isinstance(msg, (AIMessage, AIMessageChunk)):
            return

        reasoning = _reasoning_of(msg)
        if reasoning:
            self._begin_section(f"{prefix}思考")
            print(reasoning, end="", flush=True)
            self._streamed_reasoning = True

        text = format_content(msg.content)
        if text:
            title = f"{prefix}输出" if prefix else "输出"
            if node in ("", "coder", "model"):
                title = f"{prefix}输出" if prefix else "输出"
            self._begin_section(title)
            print(text, end="", flush=True)
            self._streamed_content = True

    def _on_updates(self, chunk: dict, ns: tuple) -> None:
        self._print_updates(
            chunk,
            self.round_counter,
            skip_ai_body=self._streamed_reasoning or self._streamed_content,
            node_fallback=self._node_label(ns),
            seen_tool_calls=self._seen_tool_calls,
            seen_tool_results=self._seen_tool_results,
            end_section=self._end_section,
        )
        self._streamed_reasoning = False
        self._streamed_content = False

    @staticmethod
    def _print_updates(
        chunk: dict,
        round_counter: list[int],
        *,
        skip_ai_body: bool = False,
        node_fallback: str = "",
        seen_tool_calls: set[str] | None = None,
        seen_tool_results: set[str] | None = None,
        end_section=None,
    ) -> None:
        if end_section:
            end_section()
        for node, update in chunk.items():
            if not isinstance(update, dict):
                continue
            label = str(node) if str(node) != "__self__" else node_fallback
            if "scratchpad" in update and update["scratchpad"] and not update.get("messages"):
                print_section(f"{label} · scratchpad", str(update["scratchpad"]))
            messages = update.get("messages")
            if not messages:
                continue
            for msg in messages:
                if isinstance(msg, AIMessage) and not isinstance(msg, AIMessageChunk):
                    round_counter[0] += 1
                    if skip_ai_body:
                        if msg.tool_calls:
                            lines = []
                            for call in msg.tool_calls:
                                call_id = call.get("id", "") or ""
                                if seen_tool_calls is not None and call_id:
                                    if call_id in seen_tool_calls:
                                        continue
                                    seen_tool_calls.add(call_id)
                                name = call.get("name", "")
                                args = call.get("args", {})
                                try:
                                    args_text = json.dumps(args, ensure_ascii=False, indent=2)
                                except TypeError:
                                    args_text = str(args)
                                lines.append(
                                    f"- 工具: {name}\n  id: {call_id}\n  参数:\n{args_text}"
                                )
                            if lines:
                                print_section(
                                    f"{label} · 工具调用 #{round_counter[0]}",
                                    "\n".join(lines),
                                )
                    else:
                        if seen_tool_calls is not None:
                            for call in msg.tool_calls or []:
                                call_id = call.get("id", "") or ""
                                if call_id:
                                    seen_tool_calls.add(call_id)
                        print_ai_message(msg, round_counter[0], node=label)
                elif isinstance(msg, ToolMessage):
                    call_id = getattr(msg, "tool_call_id", "") or ""
                    if seen_tool_results is not None and call_id:
                        if call_id in seen_tool_results:
                            continue
                        seen_tool_results.add(call_id)
                    print_tool_message(msg)
