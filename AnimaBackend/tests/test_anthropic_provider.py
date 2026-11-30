import asyncio
import json
import logging

import httpx
import pytest

from app.llm.anthropic_provider import AnthropicProvider
from app.llm.base import ChatMessage
from app.llm.errors import LLMError

EPHEMERAL = {"type": "ephemeral"}


def run(coro):
    return asyncio.run(coro)


def sse_response(events: list[dict]) -> httpx.Response:
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(
        200, headers={"content-type": "text/event-stream"}, content=body.encode()
    )


def install_transport(monkeypatch, handler) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr("app.llm.anthropic_provider.make_http_client", lambda: client)
    return client


def message_response(text_blocks: list[str]) -> dict:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-test",
        "content": [{"type": "text", "text": text} for text in text_blocks],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 2, "output_tokens": 3},
    }


def test_complete_moves_system_messages_out_of_turn_history(monkeypatch):
    captured: dict = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["api_key"] = request.headers.get("x-api-key")
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json=message_response(["第一段", "第二段"]))

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = AnthropicProvider("anthropic-secret", "https://anthropic.test")
            return await provider.complete(
                [
                    ChatMessage(role="system", content="系统一"),
                    ChatMessage(role="system", content="系统二"),
                    ChatMessage(role="user", content="你好"),
                    ChatMessage(role="assistant", content="旧回复"),
                ],
                "claude-test",
            )
        finally:
            await client.aclose()

    reply = run(scenario())

    assert reply == "第一段第二段"
    assert captured["path"] == "/v1/messages"
    assert captured["api_key"] == "anthropic-secret"
    # cache breakpoints on the system prompt and the newest turn
    assert captured["payload"] == {
        "max_tokens": 16000,
        "messages": [
            {"role": "user", "content": "你好"},
            {
                "role": "assistant",
                "content": [{"type": "text", "text": "旧回复", "cache_control": EPHEMERAL}],
            },
        ],
        "model": "claude-test",
        "system": [{"type": "text", "text": "系统一\n\n系统二", "cache_control": EPHEMERAL}],
    }


def test_blank_newest_turn_gets_no_cache_breakpoint(monkeypatch):
    captured_payload = None

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_payload
        captured_payload = json.loads(request.content)
        return httpx.Response(200, json=message_response(["回复"]))

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = AnthropicProvider("secret", "https://anthropic.test")
            return await provider.complete(
                [
                    ChatMessage(role="user", content="你好"),
                    ChatMessage(role="assistant", content="  "),
                ],
                "claude-test",
            )
        finally:
            await client.aclose()

    run(scenario())

    # the API rejects whitespace-only text blocks, so leave such a turn as-is
    assert captured_payload["messages"][-1] == {"role": "assistant", "content": "  "}


def test_complete_logs_cache_usage(monkeypatch, caplog):
    async def handler(_request: httpx.Request) -> httpx.Response:
        response = message_response(["回复"])
        response["usage"] = {
            "input_tokens": 50,
            "cache_read_input_tokens": 900,
            "cache_creation_input_tokens": 100,
            "output_tokens": 30,
        }
        return httpx.Response(200, json=response)

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = AnthropicProvider("secret", "https://anthropic.test")
            return await provider.complete([ChatMessage(role="user", content="你好")], "claude-test")
        finally:
            await client.aclose()

    caplog.set_level(logging.INFO, logger="app.llm.anthropic_provider")
    run(scenario())

    assert "缓存读 900 · 缓存写 100 · 未缓存 50 · 输出 30 · 命中 86%" in caplog.text


def test_complete_allows_no_system_message(monkeypatch):
    captured_payload = None

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_payload
        captured_payload = json.loads(request.content)
        return httpx.Response(200, json=message_response(["回复"]))

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = AnthropicProvider("secret", "https://anthropic.test")
            return await provider.complete([ChatMessage(role="user", content="你好")], "claude-test")
        finally:
            await client.aclose()

    assert run(scenario()) == "回复"
    assert captured_payload["system"] == ""


def test_complete_returns_only_text_blocks(monkeypatch):
    async def handler(_request: httpx.Request) -> httpx.Response:
        response = message_response(["公开回答"])
        response["content"].insert(
            0,
            {
                "type": "thinking",
                "thinking": "内部思考",
                "signature": "test-signature",
            },
        )
        return httpx.Response(200, json=response)

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = AnthropicProvider("secret", "https://anthropic.test")
            return await provider.complete([ChatMessage(role="user", content="你好")], "claude-test")
        finally:
            await client.aclose()

    assert run(scenario()) == "公开回答"


def test_list_models_returns_remote_ids(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "type": "model",
                        "id": "claude-a",
                        "display_name": "Claude A",
                        "created_at": "2026-01-01T00:00:00Z",
                    },
                    {
                        "type": "model",
                        "id": "claude-b",
                        "display_name": "Claude B",
                        "created_at": "2026-01-02T00:00:00Z",
                    },
                ],
                "has_more": False,
                "first_id": "claude-a",
                "last_id": "claude-b",
            },
        )

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = AnthropicProvider("secret", "https://anthropic.test")
            return await provider.list_models()
        finally:
            await client.aclose()

    assert run(scenario()) == ["claude-a", "claude-b"]


@pytest.mark.parametrize(
    ("thinking", "extra"),
    [
        (None, {}),
        ("off", {"thinking": {"type": "disabled"}}),
        ("low", {"output_config": {"effort": "low"}}),
        ("max", {"output_config": {"effort": "max"}}),
    ],
)
def test_thinking_level_rides_along_on_complete_and_stream(monkeypatch, thinking, extra):
    payloads: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        payloads.append(payload)
        if payload.get("stream"):
            return sse_response(
                [
                    {"type": "message_start", "message": message_response([])},
                    {"type": "message_stop"},
                ]
            )
        return httpx.Response(200, json=message_response(["好"]))

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = AnthropicProvider("secret", "https://anthropic.test", thinking)
            messages = [ChatMessage(role="user", content="你好")]
            await provider.complete(messages, "claude-test")
            _ = [chunk async for chunk in provider.stream(messages, "claude-test")]
        finally:
            await client.aclose()

    run(scenario())

    assert len(payloads) == 2
    known = ("model", "messages", "system", "max_tokens", "stream")
    for payload in payloads:
        assert {k: v for k, v in payload.items() if k not in known} == extra


def test_stream_separates_thinking_and_text_deltas(monkeypatch):
    events = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": message_response([]),
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "thinking_delta", "thinking": "先思考"},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "signature_delta", "signature": "signature"},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 2,
                "delta": {"type": "text_delta", "text": "再回答"},
            },
        ),
        (
            "message_stop",
            {"type": "message_stop"},
        ),
    ]
    body = "".join(
        f"event: {event}\ndata: {json.dumps(data)}\n\n" for event, data in events
    )

    async def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=body.encode(),
        )

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = AnthropicProvider("secret", "https://anthropic.test")
            return [
                chunk
                async for chunk in provider.stream(
                    [ChatMessage(role="user", content="你好")], "claude-test"
                )
            ]
        finally:
            await client.aclose()

    chunks = run(scenario())

    assert [(chunk.reasoning, chunk.text) for chunk in chunks] == [
        ("先思考", ""),
        ("", "再回答"),
    ]


def stream_scenario(client: httpx.AsyncClient, messages: list[ChatMessage]):
    async def scenario():
        try:
            provider = AnthropicProvider("secret", "https://anthropic.test")
            return [chunk async for chunk in provider.stream(messages, "claude-test")]
        finally:
            await client.aclose()

    return scenario()


def test_stream_sends_cache_breakpoints(monkeypatch):
    captured_payload = None

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_payload
        captured_payload = json.loads(request.content)
        return sse_response(
            [
                {"type": "message_start", "message": message_response([])},
                {"type": "message_stop"},
            ]
        )

    client = install_transport(monkeypatch, handler)
    run(
        stream_scenario(
            client,
            [ChatMessage(role="system", content="设定"), ChatMessage(role="user", content="你好")],
        )
    )

    assert captured_payload["system"] == [
        {"type": "text", "text": "设定", "cache_control": EPHEMERAL}
    ]
    assert captured_payload["messages"] == [
        {
            "role": "user",
            "content": [{"type": "text", "text": "你好", "cache_control": EPHEMERAL}],
        }
    ]


def test_stream_logs_cache_usage(monkeypatch, caplog):
    start = message_response([])
    start["usage"] = {
        "input_tokens": 50,
        "cache_read_input_tokens": 900,
        "cache_creation_input_tokens": 100,
        "output_tokens": 1,
    }

    async def handler(_request: httpx.Request) -> httpx.Response:
        return sse_response(
            [
                {"type": "message_start", "message": start},
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "回复"},
                },
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": 30},
                },
                {"type": "message_stop"},
            ]
        )

    client = install_transport(monkeypatch, handler)
    caplog.set_level(logging.INFO, logger="app.llm.anthropic_provider")
    run(stream_scenario(client, [ChatMessage(role="user", content="你好")]))

    assert "缓存读 900 · 缓存写 100 · 未缓存 50 · 输出 30 · 命中 86%" in caplog.text
    assert "截断" not in caplog.text


def test_stream_warns_when_reply_hits_max_tokens(monkeypatch, caplog):
    async def handler(_request: httpx.Request) -> httpx.Response:
        return sse_response(
            [
                {"type": "message_start", "message": message_response([])},
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "自分の"},
                },
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "max_tokens", "stop_sequence": None},
                    "usage": {"output_tokens": 16000},
                },
                {"type": "message_stop"},
            ]
        )

    client = install_transport(monkeypatch, handler)
    caplog.set_level(logging.INFO, logger="app.llm.anthropic_provider")
    run(stream_scenario(client, [ChatMessage(role="user", content="你好")]))

    assert "回复被截断" in caplog.text


def test_complete_warns_when_reply_hits_max_tokens(monkeypatch, caplog):
    truncated = message_response(["自分の"])
    truncated["stop_reason"] = "max_tokens"

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=truncated)

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = AnthropicProvider("secret", "https://anthropic.test")
            return await provider.complete([ChatMessage(role="user", content="你好")], "claude-test")
        finally:
            await client.aclose()

    caplog.set_level(logging.INFO, logger="app.llm.anthropic_provider")
    run(scenario())

    assert "回复被截断" in caplog.text


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "^401 Unauthorized: detail$"),
        (403, "^403 Forbidden: detail$"),
        (404, "^404 Not Found: detail$"),
        (429, "^429 Too Many Requests: detail$"),
        (500, "^500 Internal Server Error: detail$"),
    ],
)
def test_http_errors_carry_status_and_upstream_message(monkeypatch, status: int, expected: str):
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            headers={"x-should-retry": "false"},
            json={"type": "error", "error": {"type": "test_error", "message": "detail"}},
        )

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = AnthropicProvider("secret", "https://anthropic.test")
            return await provider.complete([ChatMessage(role="user", content="你好")], "claude-test")
        finally:
            await client.aclose()

    with pytest.raises(LLMError, match=expected):
        run(scenario())


def test_timeout_and_connect_errors_are_plain_facts(monkeypatch):
    for exc, expected in [
        (httpx.ReadTimeout, "Request to https://anthropic.test timed out"),
        (httpx.ConnectError, "Cannot connect to https://anthropic.test: boom"),
    ]:

        async def handler(request: httpx.Request, exc=exc) -> httpx.Response:
            raise exc("boom", request=request)

        client = install_transport(monkeypatch, handler)

        async def scenario():
            try:
                provider = AnthropicProvider("secret", "https://anthropic.test")
                provider._client = provider._client.with_options(max_retries=0)
                return await provider.complete([ChatMessage(role="user", content="hi")], "claude-test")
            finally:
                await client.aclose()

        with pytest.raises(LLMError) as err:
            run(scenario())
        assert err.value.message == expected


# ---- 不在后台悄悄重发 ----


async def _drain(events) -> list:
    return [chunk async for chunk in events]


def _call(provider: AnthropicProvider, streaming: bool):
    messages = [ChatMessage(role="user", content="hi")]
    if streaming:
        return _drain(provider.stream(messages, "claude-test"))
    return provider.complete(messages, "claude-test")


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("status", [500, 529, 429])
def test_中转站回5xx或429时只发一次_不在后台悄悄重发(monkeypatch, status, streaming):
    # 不带 x-should-retry:中转站真回错时就是这样,SDK 默认会照这个重发两次
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            status, json={"type": "error", "error": {"type": "api_error", "message": "detail"}}
        )

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            return await _call(AnthropicProvider("secret", "https://anthropic.test"), streaming)
        finally:
            await client.aclose()

    with pytest.raises(LLMError, match="detail"):
        run(scenario())
    assert len(calls) == 1


@pytest.mark.parametrize("streaming", [False, True])
def test_读超时也只发一次(monkeypatch, streaming):
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("", request=request)

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            return await _call(AnthropicProvider("secret", "https://anthropic.test"), streaming)
        finally:
            await client.aclose()

    with pytest.raises(LLMError) as err:
        run(scenario())
    assert err.value.message == "Request to https://anthropic.test timed out"
    assert len(calls) == 1


# ---- 地址栏留空 = 官方地址,不改读环境变量 ----


MODELS = {"data": [{"type": "model", "id": "claude-a", "display_name": "A", "created_at": "2026-01-01T00:00:00Z"}], "has_more": False}


def _list_models_seen(monkeypatch, base_url, handler=None) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    async def default(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=MODELS)

    async def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return await (handler or default)(request)

    client = install_transport(monkeypatch, recording)

    async def scenario():
        try:
            return await AnthropicProvider("sk-ant-official", base_url).list_models()
        finally:
            await client.aclose()

    run(scenario())
    return seen


@pytest.mark.parametrize("base_url", [None, "", "  "])
def test_地址栏留空就连官方地址_不改读环境变量里的中转站(monkeypatch, base_url):
    # 用中转跑 Claude Code 的人常在用户级环境变量里设 ANTHROPIC_BASE_URL,启动器会整个传给后端
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://relay.invalid")

    seen = _list_models_seen(monkeypatch, base_url)

    assert [(r.url.host, r.url.path) for r in seen] == [("api.anthropic.com", "/v1/models")]
    assert seen[0].headers["x-api-key"] == "sk-ant-official"


def test_自己填的地址照常生效_环境变量也盖不掉(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://relay.invalid")

    seen = _list_models_seen(monkeypatch, "https://anthropic.test")

    assert [(r.url.host, r.url.path) for r in seen] == [("anthropic.test", "/v1/models")]


def test_地址留空时连不上_报错写的就是实际去连的官方地址(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://relay.invalid")
    hosts: list[str] = []

    async def refuse(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(LLMError) as err:
        _list_models_seen(monkeypatch, None, refuse)
    assert set(hosts) == {"api.anthropic.com"}
    assert err.value.message == "Cannot connect to https://api.anthropic.com: refused"


# ---- 流开始以后才出错 ----


def _stream_collect(monkeypatch, handler) -> tuple[list[str], LLMError]:
    client = install_transport(monkeypatch, handler)
    got: list[str] = []

    async def scenario():
        try:
            provider = AnthropicProvider("secret", "https://anthropic.test")
            async for chunk in provider.stream([ChatMessage(role="user", content="hi")], "claude-test"):
                got.append(chunk.text)
        finally:
            await client.aclose()

    with pytest.raises(LLMError) as err:
        run(scenario())
    return got, err.value


TEXT_DELTA = {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello"}}


@pytest.mark.parametrize(
    ("error_type", "upstream", "expected"),
    [
        ("overloaded_error", "Overloaded", "529: Overloaded"),
        ("api_error", "Internal server error", "500 Internal Server Error: Internal server error"),
        ("rate_limit_error", "Slow down", "429 Too Many Requests: Slow down"),
        # 中转站自己起名的类型查不到对应的状态码,就只说流断了 + 原话
        ("relay_upstream_error", "上游断开", "Stream interrupted: 上游断开"),
    ],
)
@pytest.mark.parametrize("after_text", [False, True])
def test_流开始以后推来error事件_报错不再写成200_OK(monkeypatch, error_type, upstream, expected, after_text):
    events = [{"type": "message_start", "message": message_response([])}]
    if after_text:
        events.append(TEXT_DELTA)
    events.append({"type": "error", "error": {"type": error_type, "message": upstream}})

    async def handler(_request: httpx.Request) -> httpx.Response:
        return sse_response(events)

    got, err = _stream_collect(monkeypatch, handler)

    assert got == (["Hello"] if after_text else [])
    assert err.message == expected


def _then_fail(exc: Exception):
    async def body():
        start = {"type": "message_start", "message": message_response([])}
        yield f"event: message_start\ndata: {json.dumps(start)}\n\n".encode()
        yield f"event: content_block_delta\ndata: {json.dumps(TEXT_DELTA)}\n\n".encode()
        raise exc

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body())

    return handler


def test_流写到一半读超时_报错说超时_不是空的Request_failed(monkeypatch):
    got, err = _stream_collect(monkeypatch, _then_fail(httpx.ReadTimeout("")))

    assert got == ["Hello"]
    assert err.message == "Request to https://anthropic.test timed out"
    assert err.explained


def test_流写到一半连接断了_报错说中断了_冒号后面不是空的(monkeypatch):
    got, err = _stream_collect(monkeypatch, _then_fail(httpx.ReadError("")))

    assert got == ["Hello"]
    assert err.message == "Stream interrupted: ReadError"
    assert err.explained
