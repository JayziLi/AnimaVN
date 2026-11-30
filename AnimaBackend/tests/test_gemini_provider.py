import asyncio
import json

import httpx
import pytest

from app.llm.base import ChatMessage
from app.llm.errors import LLMError
from app.llm.gemini_provider import GeminiProvider
from app.llm.thinking import gemini_params

OFFICIAL = "https://generativelanguage.googleapis.com/v1beta"


def run(coro):
    return asyncio.run(coro)


def install_transport(monkeypatch, handler) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr("app.llm.gemini_provider.make_http_client", lambda: client)
    return client


def sse(chunks: list[dict]) -> httpx.Response:
    body = "".join(f"data: {json.dumps(c)}\r\n\r\n" for c in chunks)
    return httpx.Response(
        200, headers={"content-type": "text/event-stream"}, content=body.encode()
    )


def reply(*parts: dict, finish: str | None = "STOP") -> dict:
    cand: dict = {"content": {"role": "model", "parts": list(parts)}}
    if finish:
        cand["finishReason"] = finish
    return {"candidates": [cand]}


def msgs(*pairs: tuple[str, str]) -> list[ChatMessage]:
    return [ChatMessage(role=r, content=c) for r, c in pairs]


async def collect(provider, messages, model="m"):
    return [c async for c in provider.stream(messages, model)]


def complete_with(monkeypatch, handler, messages, *, base_url=None, model="m", thinking=None):
    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            return await GeminiProvider("key", base_url, thinking).complete(messages, model)
        finally:
            await client.aclose()

    return run(scenario())


def stream_with(monkeypatch, handler, messages, *, base_url=None, model="m", thinking=None):
    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            return await collect(GeminiProvider("key", base_url, thinking), messages, model)
        finally:
            await client.aclose()

    return run(scenario())


# ---- 档位翻译 ----


@pytest.mark.parametrize(
    "level, expected",
    [
        (None, {"includeThoughts": True}),
        ("off", {"thinkingBudget": 0}),
        ("low", {"includeThoughts": True, "thinkingLevel": "low"}),
        ("high", {"includeThoughts": True, "thinkingLevel": "medium"}),
        ("max", {"includeThoughts": True, "thinkingLevel": "high"}),
    ],
)
def test_gemini_params_translate_each_level(level, expected):
    assert gemini_params(level) == expected


def test_thinking_config_goes_into_generation_config(monkeypatch):
    seen: list[dict] = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=reply({"text": "好"}))

    complete_with(monkeypatch, handler, msgs(("user", "你好")), thinking="low")
    assert seen[0]["generationConfig"] == {
        "thinkingConfig": {"includeThoughts": True, "thinkingLevel": "low"}
    }


# ---- 地址、认证 ----


def test_blank_base_url_uses_official_endpoint_and_key_header(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=reply({"text": "好"}))

    complete_with(monkeypatch, handler, msgs(("user", "你好")), model="gem-1")
    req = seen[0]
    assert str(req.url) == f"{OFFICIAL}/models/gem-1:generateContent"
    assert req.method == "POST"
    assert req.headers["x-goog-api-key"] == "key"


@pytest.mark.parametrize(
    "base_url",
    [None, OFFICIAL, "https://generativelanguage.googleapis.com/v1beta/openai"],
)
def test_google_itself_gets_only_its_own_key_header(monkeypatch, base_url):
    # 2026-11-10 实测:官方接口收到 Authorization: Bearer <API key> 会回 401
    # 「API keys are not supported by this API. Expected OAuth2 access token」
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=reply({"text": "好"}))

    complete_with(monkeypatch, handler, msgs(("user", "你好")), base_url=base_url)
    assert seen[0].headers["x-goog-api-key"] == "key"
    assert "authorization" not in seen[0].headers


def test_other_addresses_also_get_a_bearer_header(monkeypatch):
    # 中转站聊天接口认 x-goog-api-key,模型列表接口却只认 Bearer(teamorouter 实测 401),两个都带
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "gem-1"}]})
        return httpx.Response(200, json=reply({"text": "好"}))

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            provider = GeminiProvider("key", "https://relay.test/v1beta")
            await provider.complete(msgs(("user", "你好")), "m")
            await collect(provider, msgs(("user", "你好")))
            return await provider.list_models()
        finally:
            await client.aclose()

    assert run(scenario()) == ["gem-1"]
    assert len(seen) == 3
    for request in seen:
        assert request.headers["x-goog-api-key"] == "key"
        assert request.headers["authorization"] == "Bearer key"


@pytest.mark.parametrize(
    "given",
    [
        "https://relay.test/v1beta",
        "https://relay.test/v1beta/",
        "https://relay.test/v1beta/openai",
        "https://relay.test/v1beta/openai/",
    ],
)
def test_base_url_trailing_slash_and_openai_suffix_are_removed(monkeypatch, given):
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=reply({"text": "好"}))

    complete_with(monkeypatch, handler, msgs(("user", "你好")), base_url=given)
    assert str(seen[0].url) == "https://relay.test/v1beta/models/m:generateContent"


def test_models_prefix_is_stripped_from_the_model_name(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=reply({"text": "好"}))

    complete_with(monkeypatch, handler, msgs(("user", "你好")), model="models/gem-1")
    assert seen[0].url.path == "/v1beta/models/gem-1:generateContent"


def test_stream_uses_sse_path(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return sse([reply({"text": "好"})])

    stream_with(monkeypatch, handler, msgs(("user", "你好")), model="gem-1")
    assert seen[0].url.path == "/v1beta/models/gem-1:streamGenerateContent"
    assert seen[0].url.query == b"alt=sse"
    assert seen[0].headers["x-goog-api-key"] == "key"


# ---- 消息转换 ----


def body_for(monkeypatch, messages) -> dict:
    seen: list[dict] = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=reply({"text": "好"}))

    complete_with(monkeypatch, handler, messages)
    return seen[0]


def test_empty_and_blank_messages_are_dropped(monkeypatch):
    body = body_for(monkeypatch, msgs(("system", "  "), ("user", ""), ("user", "你好"), ("assistant", "\n")))
    assert "systemInstruction" not in body
    assert body["contents"] == [{"role": "user", "parts": [{"text": "你好"}]}]


def test_leading_system_messages_become_system_instruction(monkeypatch):
    body = body_for(
        monkeypatch,
        msgs(("system", "甲"), ("system", "乙"), ("user", "你好")),
    )
    assert body["systemInstruction"] == {"parts": [{"text": "甲\n\n乙"}]}
    assert body["contents"] == [{"role": "user", "parts": [{"text": "你好"}]}]


def test_later_system_message_stays_in_place_as_a_user_turn(monkeypatch):
    body = body_for(
        monkeypatch,
        msgs(("system", "前"), ("user", "一"), ("assistant", "二"), ("system", "中间"), ("assistant", "三")),
    )
    assert body["systemInstruction"] == {"parts": [{"text": "前"}]}
    assert body["contents"] == [
        {"role": "user", "parts": [{"text": "一"}]},
        {"role": "model", "parts": [{"text": "二"}]},
        {"role": "user", "parts": [{"text": "中间"}]},
        {"role": "model", "parts": [{"text": "三"}]},
    ]


def test_roles_map_and_name_is_ignored(monkeypatch):
    body = body_for(
        monkeypatch,
        [
            ChatMessage(role="user", content="问", name="example_user"),
            ChatMessage(role="assistant", content="答", name="example_assistant"),
        ],
    )
    assert body["contents"] == [
        {"role": "user", "parts": [{"text": "问"}]},
        {"role": "model", "parts": [{"text": "答"}]},
    ]


def test_adjacent_same_role_turns_are_merged_with_blank_line(monkeypatch):
    body = body_for(
        monkeypatch,
        msgs(("user", "一"), ("system", "二"), ("user", "三"), ("assistant", "四"), ("assistant", "五")),
    )
    assert body["contents"] == [
        {"role": "user", "parts": [{"text": "一\n\n二\n\n三"}]},
        {"role": "model", "parts": [{"text": "四\n\n五"}]},
    ]


def test_only_system_messages_are_sent_as_one_user_turn(monkeypatch):
    body = body_for(monkeypatch, msgs(("system", "甲"), ("system", "乙")))
    assert "systemInstruction" not in body
    assert body["contents"] == [{"role": "user", "parts": [{"text": "甲\n\n乙"}]}]


# ---- 流式读回复 ----


def test_stream_splits_thoughts_and_text_and_skips_signature_only_parts(monkeypatch):
    def handler(request):
        return sse(
            [
                reply({"text": "想一想", "thought": True}, finish=None),
                reply({"text": "你", "thoughtSignature": "sig"}, finish=None),
                reply({"thoughtSignature": "sig2"}, finish=None),
                reply({"text": "好"}),
            ]
        )

    chunks = stream_with(monkeypatch, handler, msgs(("user", "你好")))
    assert [(c.text, c.reasoning) for c in chunks] == [("", "想一想"), ("你", ""), ("好", "")]


def test_stream_ignores_done_marker_and_bad_lines(monkeypatch):
    def handler(request):
        body = (
            ": comment\n\n"
            "data: not json\n\n"
            f"data: {json.dumps(reply({'text': '好'}))}\n\n"
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())

    chunks = stream_with(monkeypatch, handler, msgs(("user", "你好")))
    assert [c.text for c in chunks] == ["好"]


# ---- 流开始以后上游报错 ----


OVERLOADED = {"error": {"code": 503, "message": "The model is overloaded. Please try again later.", "status": "UNAVAILABLE"}}


def stream_until_error(monkeypatch, body: str) -> tuple[list[tuple[str, str]], LLMError | None]:
    """收下报错之前已经吐出来的块,再把报错交回来(没报错就是 None)"""
    client = install_transport(
        monkeypatch,
        lambda request: httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode()),
    )
    got: list[tuple[str, str]] = []

    async def scenario():
        try:
            async for c in GeminiProvider("key").stream(msgs(("user", "你好")), "m"):
                got.append((c.text, c.reasoning))
        except LLMError as e:
            return e
        finally:
            await client.aclose()
        return None

    return got, run(scenario())


def test_想了一会儿后流里来了data_error_报出上游原话(monkeypatch):
    body = (
        f"data: {json.dumps(reply({'text': '想一想', 'thought': True}, finish=None))}\r\n\r\n"
        f"data: {json.dumps(OVERLOADED)}\r\n\r\n"
    )

    got, err = stream_until_error(monkeypatch, body)

    assert got == [("", "想一想")]
    assert err is not None
    assert err.message == "503 Service Unavailable: The model is overloaded. Please try again later."


def test_正文写到一半流里来了data_error_前面的字照常给出_然后报错(monkeypatch):
    body = (
        f"data: {json.dumps(reply({'text': '前辈，'}, finish=None))}\r\n\r\n"
        f"data: {json.dumps(OVERLOADED)}\r\n\r\n"
    )

    got, err = stream_until_error(monkeypatch, body)

    assert got == [("前辈，", "")]
    assert err is not None
    assert err.message.startswith("503 Service Unavailable: The model is overloaded")


def test_官方那种不带data前缀的多行JSON报错也认得(monkeypatch):
    body = (
        f"data: {json.dumps(reply({'text': '前辈，'}, finish=None))}\r\n\r\n"
        + json.dumps(OVERLOADED, indent=2).replace("\n", "\r\n")
        + "\r\n"
    )

    got, err = stream_until_error(monkeypatch, body)

    assert got == [("前辈，", "")]
    assert err is not None
    assert err.message == "503 Service Unavailable: The model is overloaded. Please try again later."


def test_报错没带状态码时只写上游原话(monkeypatch):
    body = (
        f"data: {json.dumps(reply({'text': '好'}, finish=None))}\r\n\r\n"
        f"data: {json.dumps({'error': {'message': 'upstream reset'}})}\r\n\r\n"
    )

    _, err = stream_until_error(monkeypatch, body)

    assert err is not None
    assert err.message == "upstream reset"


def test_事件名_注释和认不出的行照旧不当报错(monkeypatch):
    body = (
        "event: message\r\n"
        "id: 1\r\n"
        "retry: 3000\r\n"
        ": keep-alive\r\n"
        "garbage that is not json\r\n"
        f"data: {json.dumps(reply({'text': '好'}))}\r\n\r\n"
    )

    got, err = stream_until_error(monkeypatch, body)

    assert got == [("好", "")]
    assert err is None


# ---- 非流式 ----


def test_complete_returns_only_non_thought_text(monkeypatch):
    def handler(request):
        return httpx.Response(
            200,
            json=reply(
                {"text": "思考", "thought": True},
                {"text": "第一段"},
                {"thoughtSignature": "s"},
                {"text": "第二段"},
            ),
        )

    assert complete_with(monkeypatch, handler, msgs(("user", "你好"))) == "第一段第二段"


# ---- 没有正文 ----


def test_blocked_prompt_raises_with_reason(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})

    with pytest.raises(LLMError, match="^Prompt blocked: SAFETY$"):
        complete_with(monkeypatch, handler, msgs(("user", "你好")))


def test_abnormal_finish_reason_without_text_raises(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"candidates": [{"finishReason": "SAFETY"}]})

    with pytest.raises(LLMError, match="^No text returned: finishReason SAFETY$"):
        complete_with(monkeypatch, handler, msgs(("user", "你好")))


def test_normal_empty_reply_is_not_an_error(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"candidates": [{"finishReason": "STOP"}]})

    assert complete_with(monkeypatch, handler, msgs(("user", "你好"))) == ""
    assert complete_with(monkeypatch, lambda r: httpx.Response(200, json={}), msgs(("user", "你好"))) == ""


def test_output_limit_used_up_before_any_text_raises(monkeypatch):
    # 思考也算在输出额度里:额度全被思考用光时一个字正文都没有,不能悄悄回空
    def handler(request):
        return httpx.Response(200, json={"candidates": [{"finishReason": "MAX_TOKENS"}]})

    with pytest.raises(LLMError, match="^No text returned: finishReason MAX_TOKENS$"):
        complete_with(monkeypatch, handler, msgs(("user", "你好")))


def test_text_wins_over_bad_finish_reason(monkeypatch):
    def handler(request):
        return httpx.Response(200, json=reply({"text": "半句"}, finish="SAFETY"))

    assert complete_with(monkeypatch, handler, msgs(("user", "你好"))) == "半句"


def test_stream_blocked_prompt_raises_after_stream_ends(monkeypatch):
    def handler(request):
        return sse([{"promptFeedback": {"blockReason": "OTHER"}}])

    with pytest.raises(LLMError, match="^Prompt blocked: OTHER$"):
        stream_with(monkeypatch, handler, msgs(("user", "你好")))


def test_stream_abnormal_finish_without_text_raises(monkeypatch):
    def handler(request):
        return sse([reply({"text": "想", "thought": True}, finish=None), reply({"thoughtSignature": "s"}, finish="RECITATION")])

    with pytest.raises(LLMError, match="^No text returned: finishReason RECITATION$"):
        stream_with(monkeypatch, handler, msgs(("user", "你好")))


def test_stream_with_text_ignores_bad_finish_reason(monkeypatch):
    def handler(request):
        return sse([reply({"text": "好"}, finish="SAFETY")])

    chunks = stream_with(monkeypatch, handler, msgs(("user", "你好")))
    assert [c.text for c in chunks] == ["好"]


# ---- 模型列表 ----


def list_with(monkeypatch, handler, base_url=None):
    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            return await GeminiProvider("key", base_url).list_models()
        finally:
            await client.aclose()

    return run(scenario())


def test_list_models_filters_strips_prefix_and_follows_pages(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        if "pageToken" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "models/a", "supportedGenerationMethods": ["generateContent", "countTokens"]},
                        {"name": "models/emb", "supportedGenerationMethods": ["embedContent"]},
                    ],
                    "nextPageToken": "p2",
                },
            )
        return httpx.Response(200, json={"models": [{"name": "models/b"}]})

    assert list_with(monkeypatch, handler) == ["a", "b"]
    assert seen[0].url.path == "/v1beta/models"
    assert seen[0].url.params["pageSize"] == "1000"
    assert seen[0].headers["x-goog-api-key"] == "key"
    assert seen[1].url.params["pageToken"] == "p2"


def test_list_models_stops_after_five_pages(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"models": [{"name": "models/x"}], "nextPageToken": "again"})

    assert list_with(monkeypatch, handler) == ["x"] * 5
    assert len(calls) == 5


def test_list_models_reads_openai_shaped_relay_reply(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "relay-a"}, {"id": "relay-b"}]})

    assert list_with(monkeypatch, handler, "https://relay.test/v1beta") == ["relay-a", "relay-b"]


# ---- 报错 ----


def test_non_200_carries_upstream_message(monkeypatch):
    def handler(request):
        return httpx.Response(
            400,
            json={"error": {"code": 400, "message": "Budget 0 is invalid. This model only works in thinking mode.", "status": "INVALID_ARGUMENT"}},
        )

    with pytest.raises(LLMError) as exc:
        complete_with(monkeypatch, handler, msgs(("user", "你好")))
    assert exc.value.message == "400 Bad Request: Budget 0 is invalid. This model only works in thinking mode."


def test_non_json_error_body_is_used_as_plain_text(monkeypatch):
    def handler(request):
        return httpx.Response(502, content=b"upstream broke", headers={"content-type": "text/plain"})

    with pytest.raises(LLMError) as exc:
        complete_with(monkeypatch, handler, msgs(("user", "你好")))
    assert exc.value.message == "502 Bad Gateway: upstream broke"


def test_web_page_reply_is_explained(monkeypatch):
    def handler(request):
        return httpx.Response(200, content=b"<html>hi</html>", headers={"content-type": "text/html"})

    with pytest.raises(LLMError) as exc:
        complete_with(monkeypatch, handler, msgs(("user", "你好")), base_url="https://relay.test/v1beta")
    assert exc.value.message == "Got a web page instead of an API response from https://relay.test/v1beta (HTTP 200)"
    assert exc.value.explained is True


def test_redirect_and_html_error_page_count_as_web_page(monkeypatch):
    def redirect(request):
        return httpx.Response(302, headers={"location": "https://x.test/"})

    with pytest.raises(LLMError, match="web page") as exc:
        complete_with(monkeypatch, redirect, msgs(("user", "你好")))
    assert "(HTTP 302)" in exc.value.message

    def html_404(request):
        return httpx.Response(404, content=b"<!doctype html><p>nope</p>")

    with pytest.raises(LLMError, match="web page") as exc:
        complete_with(monkeypatch, html_404, msgs(("user", "你好")))
    assert exc.value.explained is True


def test_timeout_is_explained(monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("", request=request)

    with pytest.raises(LLMError) as exc:
        complete_with(monkeypatch, handler, msgs(("user", "你好")), base_url="https://relay.test/v1beta")
    assert exc.value.message == "Request to https://relay.test/v1beta timed out"
    assert exc.value.explained is True


def test_connection_failure_is_explained(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(LLMError) as exc:
        complete_with(monkeypatch, handler, msgs(("user", "你好")))
    assert exc.value.message == f"Cannot connect to {OFFICIAL}: refused"
    assert exc.value.explained is True


def test_list_models_errors_are_mapped_too(monkeypatch):
    def handler(request):
        return httpx.Response(403, json={"error": {"message": "API key not valid"}})

    with pytest.raises(LLMError) as exc:
        list_with(monkeypatch, handler)
    assert exc.value.message == "403 Forbidden: API key not valid"


def test_stream_400_raises_on_first_fetch(monkeypatch):
    def handler(request):
        return httpx.Response(400, json={"error": {"message": "bad level"}})

    client = install_transport(monkeypatch, handler)

    async def scenario():
        try:
            gen = GeminiProvider("key").stream(msgs(("user", "你好")), "m")
            with pytest.raises(LLMError) as exc:
                await anext(gen)
            return exc.value.message
        finally:
            await client.aclose()

    assert run(scenario()) == "400 Bad Request: bad level"


# ---- 流开始以后读流时连接出问题 ----


def _stream_then_fail(monkeypatch, exc: Exception) -> tuple[list[str], LLMError]:
    """先正常吐一块,然后连接出问题(中转站卡住 / 断开)"""

    async def body():
        yield f"data: {json.dumps(reply({'text': 'Hello'}, finish=None))}\r\n\r\n".encode()
        raise exc

    def handler(_request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body())

    client = install_transport(monkeypatch, handler)
    got: list[str] = []

    async def scenario():
        try:
            async for c in GeminiProvider("key").stream(msgs(("user", "你好")), "m"):
                got.append(c.text)
        finally:
            await client.aclose()

    with pytest.raises(LLMError) as err:
        run(scenario())
    return got, err.value


def test_流写到一半读超时_报错说超时(monkeypatch):
    got, err = _stream_then_fail(monkeypatch, httpx.ReadTimeout(""))

    assert got == ["Hello"]
    assert err.message == f"Request to {OFFICIAL} timed out"
    assert err.explained


def test_流写到一半连接断了_报错说中断了_不是连不上_冒号后面也不是空的(monkeypatch):
    got, err = _stream_then_fail(monkeypatch, httpx.ReadError(""))

    assert got == ["Hello"]
    # 前端 genFail.ts 看到「Cannot connect」开头会归成「连不上模型」,这时明明已经连上、出过字了
    assert err.message == "Stream interrupted: ReadError"
    assert err.explained


def test_流写到一半对面关了连接_报错带上原话(monkeypatch):
    got, err = _stream_then_fail(
        monkeypatch, httpx.RemoteProtocolError("peer closed connection without sending complete message body")
    )

    assert got == ["Hello"]
    assert err.message == "Stream interrupted: peer closed connection without sending complete message body"
    assert err.explained


def test_流开始前就连不上_照旧说连不上(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(LLMError) as exc:
        stream_with(monkeypatch, handler, msgs(("user", "你好")))
    assert exc.value.message == f"Cannot connect to {OFFICIAL}: refused"
    assert exc.value.explained is True
