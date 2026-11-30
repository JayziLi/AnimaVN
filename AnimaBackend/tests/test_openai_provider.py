import asyncio
import json

import httpx
import pytest

from app.llm.base import ChatMessage
from app.llm.errors import LLMError
from app.llm.openai_provider import OpenAICompatibleProvider


def run(coro):
    return asyncio.run(coro)


def install_transport(monkeypatch, handler) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr("app.llm.openai_provider.make_http_client", lambda: client)
    return client


def test_complete_preserves_openai_message_roles_and_model(monkeypatch):
    captured: dict = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["authorization"] = request.headers.get("authorization")
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 0,
                "model": "model-a",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "模型回复"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = OpenAICompatibleProvider("secret", "https://llm.test/v1")
            return await provider.complete(
                [
                    ChatMessage(role="system", content="系统提示"),
                    ChatMessage(role="system", content="示例里的一句", name="example_assistant"),
                    ChatMessage(role="user", content="你好"),
                ],
                "model-a",
            )
        finally:
            await client.aclose()

    reply = run(scenario())

    assert reply == "模型回复"
    assert captured == {
        "path": "/v1/chat/completions",
        "authorization": "Bearer secret",
        "payload": {
            "messages": [
                {"role": "system", "content": "系统提示"},
                {"role": "system", "content": "示例里的一句", "name": "example_assistant"},
                {"role": "user", "content": "你好"},
            ],
            "model": "model-a",
        },
    }


COMPLETION = {
    "id": "chatcmpl-test",
    "object": "chat.completion",
    "created": 0,
    "model": "model-a",
    "choices": [
        {"index": 0, "message": {"role": "assistant", "content": "好"}, "finish_reason": "stop"}
    ],
}


@pytest.mark.parametrize(
    ("thinking", "extra"),
    [
        (None, {}),
        ("off", {"thinking": {"type": "disabled"}}),
        ("low", {"reasoning_effort": "low"}),
        ("max", {"reasoning_effort": "max"}),
    ],
)
def test_thinking_level_rides_along_on_complete_and_stream(monkeypatch, thinking, extra):
    payloads: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        payloads.append(payload)
        if payload.get("stream"):
            return httpx.Response(
                200, headers={"content-type": "text/event-stream"}, content=b"data: [DONE]\n\n"
            )
        return httpx.Response(200, json=COMPLETION)

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = OpenAICompatibleProvider("secret", "https://llm.test/v1", thinking)
            messages = [ChatMessage(role="user", content="你好")]
            await provider.complete(messages, "model-a")
            _ = [chunk async for chunk in provider.stream(messages, "model-a")]
        finally:
            await client.aclose()

    run(scenario())

    assert len(payloads) == 2
    for payload in payloads:
        assert {k: v for k, v in payload.items() if k not in ("model", "messages", "stream")} == extra


def test_local_openai_compatible_endpoint_works_without_user_api_key(monkeypatch):
    captured_authorization = None

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_authorization
        captured_authorization = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-local",
                "object": "chat.completion",
                "created": 0,
                "model": "local",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "本地回复"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = OpenAICompatibleProvider(None, "http://127.0.0.1:11434/v1")
            return await provider.complete([ChatMessage(role="user", content="你好")], "local")
        finally:
            await client.aclose()

    assert run(scenario()) == "本地回复"
    assert captured_authorization == "Bearer sk-no-key"


def test_complete_rejects_success_response_without_choices(monkeypatch):
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-empty",
                "object": "chat.completion",
                "created": 0,
                "model": "model-a",
                "choices": [],
            },
        )

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = OpenAICompatibleProvider("secret", "https://llm.test/v1")
            return await provider.complete([ChatMessage(role="user", content="你好")], "model-a")
        finally:
            await client.aclose()

    with pytest.raises(LLMError, match="^Empty response: no choices$"):
        run(scenario())


def test_list_models_returns_remote_ids_in_remote_order(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {"id": "model-z", "object": "model", "created": 0, "owned_by": "test"},
                    {"id": "model-a", "object": "model", "created": 0, "owned_by": "test"},
                ],
            },
        )

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = OpenAICompatibleProvider("secret", "https://llm.test/v1")
            return await provider.list_models()
        finally:
            await client.aclose()

    assert run(scenario()) == ["model-z", "model-a"]


def test_stream_separates_reasoning_and_text_and_ignores_usage_only_frames(monkeypatch):
    frames = [
        {
            "id": "chunk-1",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "model-a",
            "choices": [
                {
                    "index": 0,
                    "delta": {"reasoning_content": "先思考"},
                    "finish_reason": None,
                }
            ],
        },
        {
            "id": "chunk-2",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "model-a",
            "choices": [
                {"index": 0, "delta": {"reasoning": "，继续想"}, "finish_reason": None}
            ],
        },
        {
            "id": "chunk-3",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "model-a",
            "choices": [
                {"index": 0, "delta": {"content": "再回答"}, "finish_reason": None}
            ],
        },
        {
            "id": "chunk-4",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "model-a",
            "choices": [],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
        },
    ]
    body = "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames) + "data: [DONE]\n\n"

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
            provider = OpenAICompatibleProvider("secret", "https://llm.test/v1")
            return [
                chunk
                async for chunk in provider.stream(
                    [ChatMessage(role="user", content="你好")], "model-a"
                )
            ]
        finally:
            await client.aclose()

    chunks = run(scenario())

    assert [(chunk.reasoning, chunk.text) for chunk in chunks] == [
        ("先思考", ""),
        ("，继续想", ""),
        ("", "再回答"),
    ]


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "^401 Unauthorized: upstream detail$"),
        (403, "^403 Forbidden: upstream detail$"),
        (404, "^404 Not Found: upstream detail$"),
        (429, "^429 Too Many Requests: upstream detail$"),
        (500, "^500 Internal Server Error: upstream detail$"),
    ],
)
def test_http_errors_carry_status_and_upstream_message(monkeypatch, status: int, expected: str):
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            headers={"x-should-retry": "false"},
            json={"error": {"message": "upstream detail", "type": "test_error"}},
        )

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = OpenAICompatibleProvider("secret", "https://llm.test/v1")
            return await provider.complete([ChatMessage(role="user", content="你好")], "model-a")
        finally:
            await client.aclose()

    with pytest.raises(LLMError, match=expected):
        run(scenario())


NGINX_301 = (
    "<html>\n<head><title>301 Moved Permanently</title></head>\n<body>\n"
    "<center><h1>301 Moved Permanently</h1></center>\n</body>\n</html>"
)


@pytest.mark.parametrize(
    ("base_url", "status", "expected"),
    [
        ("https://llm.test", 301, "from https://llm.test (HTTP 301)"),
        ("https://llm.test/", 404, "from https://llm.test (HTTP 404)"),
        ("https://llm.test/v1", 301, "from https://llm.test/v1 (HTTP 301)"),
    ],
)
def test_web_page_response_is_explained_as_wrong_base_url(monkeypatch, base_url, status, expected):
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            headers={"content-type": "text/html", "location": "https://elsewhere.test/models"},
            content=NGINX_301.encode(),
        )

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            return await OpenAICompatibleProvider("secret", base_url).list_models()
        finally:
            await client.aclose()

    with pytest.raises(LLMError) as err:
        run(scenario())

    assert err.value.explained
    assert "Got a web page instead of an API response" in err.value.message
    assert expected in err.value.message
    assert "<html>" not in err.value.message


def _status_error(monkeypatch, response: httpx.Response, base_url="https://llm.test/v1"):
    async def handler(_request: httpx.Request) -> httpx.Response:
        return response

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            return await OpenAICompatibleProvider("secret", base_url).complete(
                [ChatMessage(role="user", content="hi")], "model-a"
            )
        finally:
            await client.aclose()

    with pytest.raises(LLMError) as err:
        run(scenario())
    return err.value.message


def test_status_error_with_plain_text_body_uses_that_text(monkeypatch):
    msg = _status_error(
        monkeypatch,
        httpx.Response(502, headers={"x-should-retry": "false"}, content=b"upstream connect error"),
    )
    assert msg == "502 Bad Gateway: upstream connect error"


def test_status_error_without_body_keeps_only_status(monkeypatch):
    msg = _status_error(monkeypatch, httpx.Response(429, headers={"x-should-retry": "false"}))
    assert msg == "429 Too Many Requests"


def test_status_error_accepts_string_error_field(monkeypatch):
    msg = _status_error(
        monkeypatch,
        httpx.Response(402, headers={"x-should-retry": "false"}, json={"error": "Insufficient Balance"}),
    )
    assert msg == "402 Payment Required: Insufficient Balance"


def test_status_error_unwraps_a_list_body(monkeypatch):
    # Gemini 的 OpenAI 兼容接口把错误包在一个数组里(2026-11-10 实测原文)
    msg = _status_error(
        monkeypatch,
        httpx.Response(
            400,
            headers={"x-should-retry": "false"},
            json=[
                {
                    "error": {
                        "code": 400,
                        "message": 'Invalid JSON payload received. Unknown name "thinking": Cannot find field.',
                        "status": "INVALID_ARGUMENT",
                    }
                }
            ],
        ),
    )
    assert msg == '400 Bad Request: Invalid JSON payload received. Unknown name "thinking": Cannot find field.'


def test_timeout_and_connect_errors_are_plain_facts(monkeypatch):
    def failing(exc):
        async def handler(request: httpx.Request) -> httpx.Response:
            raise exc(("boom"), request=request)

        return handler

    for exc, expected in [
        (httpx.ReadTimeout, "Request to https://llm.test/v1 timed out"),
        (httpx.ConnectError, "Cannot connect to https://llm.test/v1: boom"),
    ]:
        client = install_transport(monkeypatch, failing(exc))

        async def scenario():
            try:
                provider = OpenAICompatibleProvider("secret", "https://llm.test/v1")
                provider._client = provider._client.with_options(max_retries=0)
                return await provider.complete([ChatMessage(role="user", content="hi")], "model-a")
            finally:
                await client.aclose()

        with pytest.raises(LLMError) as err:
            run(scenario())
        assert err.value.message == expected


# ---- 不在后台悄悄重发 ----


def _call(provider: OpenAICompatibleProvider, streaming: bool):
    messages = [ChatMessage(role="user", content="hi")]
    if streaming:
        return _drain(provider.stream(messages, "model-a"))
    return provider.complete(messages, "model-a")


async def _drain(events) -> list:
    return [chunk async for chunk in events]


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("status", [500, 502, 524, 429])
def test_中转站回5xx或429时只发一次_不在后台悄悄重发(monkeypatch, status, streaming):
    # 不带 x-should-retry:中转站真回错时就是这样,SDK 默认会照这个重发两次
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json={"error": {"message": "upstream detail"}})

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            return await _call(OpenAICompatibleProvider("secret", "https://llm.test/v1"), streaming)
        finally:
            await client.aclose()

    with pytest.raises(LLMError, match="upstream detail"):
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
            return await _call(OpenAICompatibleProvider("secret", "https://llm.test/v1"), streaming)
        finally:
            await client.aclose()

    with pytest.raises(LLMError) as err:
        run(scenario())
    assert err.value.message == "Request to https://llm.test/v1 timed out"
    assert len(calls) == 1


# ---- 地址栏留空 = 官方地址,不改读环境变量 ----


MODELS = {"object": "list", "data": [{"id": "model-a", "object": "model", "created": 0, "owned_by": "t"}]}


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
            return await OpenAICompatibleProvider("sk-official", base_url).list_models()
        finally:
            await client.aclose()

    run(scenario())
    return seen


@pytest.mark.parametrize("base_url", [None, "", "  "])
@pytest.mark.parametrize("env", ["https://relay.invalid/v1", ""])
def test_地址栏留空就连官方地址_不改读环境变量里的中转站(monkeypatch, env, base_url):
    # "" 是 Docker 里 OPENAI_BASE_URL: ${OPENAI_BASE_URL:-} 在宿主机没设时的样子
    monkeypatch.setenv("OPENAI_BASE_URL", env)

    seen = _list_models_seen(monkeypatch, base_url)

    assert [(r.url.host, r.url.path) for r in seen] == [("api.openai.com", "/v1/models")]
    assert seen[0].headers["authorization"] == "Bearer sk-official"


def test_自己填的地址照常生效_环境变量也盖不掉(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://relay.invalid/v1")

    seen = _list_models_seen(monkeypatch, "https://llm.test/v1")

    assert [(r.url.host, r.url.path) for r in seen] == [("llm.test", "/v1/models")]


def test_地址留空时连不上_报错写的就是实际去连的官方地址(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://relay.invalid/v1")
    hosts: list[str] = []

    async def refuse(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(LLMError) as err:
        _list_models_seen(monkeypatch, None, refuse)
    assert set(hosts) == {"api.openai.com"}
    assert err.value.message == "Cannot connect to https://api.openai.com/v1: refused"


# ---- 流开始以后才出错 ----


FIRST_CHUNK = {
    "id": "chunk-1",
    "object": "chat.completion.chunk",
    "created": 0,
    "model": "model-a",
    "choices": [{"index": 0, "delta": {"content": "Hello"}, "finish_reason": None}],
}


def _stream_then_fail(monkeypatch, exc: Exception) -> tuple[list[str], LLMError]:
    """先正常吐一块,然后连接出问题(中转站卡住 / 断开)"""

    async def body():
        yield f"data: {json.dumps(FIRST_CHUNK)}\n\n".encode()
        raise exc

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body())

    client = install_transport(monkeypatch, handler)
    got: list[str] = []

    async def scenario():
        try:
            provider = OpenAICompatibleProvider("secret", "https://llm.test/v1")
            async for chunk in provider.stream([ChatMessage(role="user", content="hi")], "model-a"):
                got.append(chunk.text)
        finally:
            await client.aclose()

    with pytest.raises(LLMError) as err:
        run(scenario())
    return got, err.value


def test_流写到一半读超时_报错说超时_不是空的Request_failed(monkeypatch):
    got, err = _stream_then_fail(monkeypatch, httpx.ReadTimeout(""))

    assert got == ["Hello"]
    assert err.message == "Request to https://llm.test/v1 timed out"
    assert err.explained


def test_流写到一半连接断了_报错说中断了_冒号后面不是空的(monkeypatch):
    got, err = _stream_then_fail(monkeypatch, httpx.ReadError(""))

    assert got == ["Hello"]
    assert err.message == "Stream interrupted: ReadError"
    assert err.explained
