"""Incremental OpenAI-compatible Chat Completions streaming helpers."""

from types import SimpleNamespace
from time import perf_counter
from collections.abc import Mapping


def stream_chat_completion(client, request_args, *, include_usage=False):
    """Yield text deltas followed by a reconstructed completion object.

    Tool calls are assembled by index because function names, IDs, and JSON
    arguments may arrive in separate stream chunks. No tool is executed here.
    """
    args = dict(request_args)
    args["stream"] = True
    if include_usage:
        args["stream_options"] = {"include_usage": True}

    started = perf_counter()
    stream = client.chat.completions.create(**args)
    response = getattr(stream, "response", None)
    headers = getattr(response, "headers", None)
    response_headers = dict(headers) if isinstance(headers, Mapping) else {}
    text_parts = []
    calls_by_index = {}
    usage = None
    first_token_ms = None

    try:
        for chunk in stream:
            chunk_usage = getattr(chunk, "usage", None)
            if chunk_usage is not None:
                usage = chunk_usage

            for choice in getattr(chunk, "choices", None) or []:
                delta = getattr(choice, "delta", None)
                if delta is None:
                    continue

                content = getattr(delta, "content", None)
                if isinstance(content, str) and content:
                    if first_token_ms is None:
                        first_token_ms = round(
                            (perf_counter() - started) * 1000, 2
                        )
                    text_parts.append(content)
                    yield ("content", content)

                for fragment in getattr(delta, "tool_calls", None) or []:
                    index = getattr(fragment, "index", 0)
                    item = calls_by_index.setdefault(index, {
                        "id": "",
                        "type": "function",
                        "name": "",
                        "arguments": "",
                    })
                    call_id = getattr(fragment, "id", None)
                    if isinstance(call_id, str) and call_id:
                        item["id"] = call_id

                    call_type = getattr(fragment, "type", None)
                    if isinstance(call_type, str) and call_type:
                        item["type"] = call_type

                    function = getattr(fragment, "function", None)
                    if function is not None:
                        name = getattr(function, "name", None)
                        arguments = getattr(function, "arguments", None)
                        if isinstance(name, str) and name:
                            item["name"] += name
                        if isinstance(arguments, str) and arguments:
                            item["arguments"] += arguments
    finally:
        close = getattr(stream, "close", None)
        if callable(close):
            close()

    tool_calls = []
    serialized_tool_calls = []
    for index in sorted(calls_by_index):
        item = calls_by_index[index]
        if not item["id"] or not item["name"]:
            raise ValueError("The provider returned an incomplete streamed tool call.")
        tool_calls.append(SimpleNamespace(
            id=item["id"],
            type=item["type"],
            function=SimpleNamespace(
                name=item["name"],
                arguments=item["arguments"],
            ),
        ))
        serialized_tool_calls.append({
            "id": item["id"],
            "type": item["type"],
            "function": {
                "name": item["name"],
                "arguments": item["arguments"],
            },
        })

    text = "".join(text_parts)
    message = SimpleNamespace(content=text or None, tool_calls=tool_calls or None)

    def model_dump(exclude_none=True):
        result = {"role": "assistant"}
        if text or not exclude_none:
            result["content"] = text or None
        if serialized_tool_calls or not exclude_none:
            result["tool_calls"] = serialized_tool_calls or None
        return result

    message.model_dump = model_dump
    completion = SimpleNamespace(
        choices=[SimpleNamespace(message=message)],
        usage=usage,
        headers=response_headers,
        elapsed_ms=round((perf_counter() - started) * 1000, 2),
        first_token_ms=first_token_ms,
    )
    yield ("complete", completion)
