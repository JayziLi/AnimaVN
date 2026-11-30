import asyncio
import json
from collections.abc import AsyncIterator

import httpx
from fastapi.testclient import TestClient

from app.llm.base import ChatMessage, LLMProvider, StreamChunk
from app.llm.errors import LLMError


def parse_sse(body: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for frame in body.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in frame.splitlines())
        events.append((fields["event"], json.loads(fields["data"])))
    return events


class ScriptedProvider(LLMProvider):
    async def complete(self, messages: list[ChatMessage], model: str) -> str:
        return "脚本化回复"

    async def stream(
        self, messages: list[ChatMessage], model: str
    ) -> AsyncIterator[StreamChunk]:
        yield StreamChunk(reasoning="先分析")
        yield StreamChunk(text="第一段\n")
        yield StreamChunk(text="第二段")


class EmptyProvider(LLMProvider):
    async def complete(self, messages: list[ChatMessage], model: str) -> str:
        return ""

    async def stream(
        self, messages: list[ChatMessage], model: str
    ) -> AsyncIterator[StreamChunk]:
        if False:
            yield StreamChunk()


class FailingBeforeFirstTokenProvider(LLMProvider):
    async def complete(self, messages: list[ChatMessage], model: str) -> str:
        raise LLMError("上游不可用")

    async def stream(
        self, messages: list[ChatMessage], model: str
    ) -> AsyncIterator[StreamChunk]:
        raise LLMError("上游不可用")
        yield StreamChunk()  # pragma: no cover - keeps this an async generator


class InlineThinkProvider(LLMProvider):
    async def complete(self, messages: list[ChatMessage], model: str) -> str:
        return ""

    async def stream(
        self, messages: list[ChatMessage], model: str
    ) -> AsyncIterator[StreamChunk]:
        yield StreamChunk(text="<thi")
        yield StreamChunk(text="nk>分析")
        yield StreamChunk(text="过程</think>")
        yield StreamChunk(text="最终回答")


class FailingMidStreamProvider(LLMProvider):
    async def complete(self, messages: list[ChatMessage], model: str) -> str:
        return ""

    async def stream(
        self, messages: list[ChatMessage], model: str
    ) -> AsyncIterator[StreamChunk]:
        yield StreamChunk(text="已经生成的部分")
        raise LLMError("流中途断开")


class SilentProvider(LLMProvider):
    """Like a relay that only answers once the whole reply is written: nothing for a long time."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = False

    async def complete(self, messages: list[ChatMessage], model: str) -> str:
        return ""

    async def stream(
        self, messages: list[ChatMessage], model: str
    ) -> AsyncIterator[StreamChunk]:
        self.started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        yield StreamChunk(text="太晚了")  # pragma: no cover


def test_browser_leaving_before_first_chunk_cancels_the_upstream_request(
    client: TestClient, make_connection, monkeypatch
):
    connection = make_connection()
    provider = SilentProvider()
    monkeypatch.setattr("app.api.debug.provider_for", lambda _connection: provider)
    body = json.dumps(
        {"connection_id": connection["id"], "messages": [{"role": "user", "content": "开始"}]}
    ).encode()
    sent: list[dict] = []

    async def run() -> None:
        body_sent = False

        async def receive() -> dict:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await provider.started.wait()  # the user presses stop while it is still waiting
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/debug/stream",
            "raw_path": b"/api/debug/stream",
            "query_string": b"",
            "root_path": "",
            "headers": [(b"content-type", b"application/json")],
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8000),
        }
        await asyncio.wait_for(client.app(scope, receive, send), timeout=5)

    asyncio.run(run())

    assert provider.cancelled
    assert sent[0]["type"] == "http.response.start"
    assert sent[0]["status"] == 499


def test_debug_complete_forwards_assembled_messages_to_active_mock_connection(
    client: TestClient, make_connection
):
    make_connection(name="调试连接")

    response = client.post(
        "/api/debug/complete",
        json={"messages": [{"role": "user", "content": "测试内容"}]},
    )

    assert response.status_code == 200
    assert response.json()["connection_name"] == "调试连接"
    assert response.json()["model"] == "mock"
    assert "测试内容" in response.json()["raw"]


def test_debug_complete_rejects_empty_messages_and_unknown_connection(
    client: TestClient, make_connection
):
    make_connection()

    empty = client.post("/api/debug/complete", json={"messages": []})
    missing = client.post(
        "/api/debug/complete",
        json={
            "connection_id": "missing",
            "messages": [{"role": "user", "content": "你好"}],
        },
    )

    assert empty.status_code == 400
    assert empty.json()["detail"] == "messages must not be empty"
    assert missing.status_code == 400
    assert missing.json()["detail"] == "Connection not found"


def test_stream_emits_ordered_native_reasoning_and_text_frames(
    client: TestClient, make_connection, monkeypatch
):
    connection = make_connection(name="流式连接")
    monkeypatch.setattr("app.api.debug.provider_for", lambda _connection: ScriptedProvider())

    with client.stream(
        "POST",
        "/api/debug/stream",
        json={
            "connection_id": connection["id"],
            "messages": [{"role": "user", "content": "开始"}],
        },
    ) as response:
        body = response.read().decode()

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"
    events = parse_sse(body)
    assert [event for event, _ in events] == ["meta", "reasoning", "delta", "delta", "done"]
    assert events[0][1]["connection_name"] == "流式连接"
    assert events[1][1] == {"text": "先分析"}
    assert events[2][1] == {"text": "第一段\n"}
    assert events[-1][1]["reasoning_type"] == "model"
    assert isinstance(events[-1][1]["total_ms"], int)


def test_empty_stream_returns_error_frame_instead_of_silent_success(
    client: TestClient, make_connection, monkeypatch
):
    connection = make_connection()
    monkeypatch.setattr("app.api.debug.provider_for", lambda _connection: EmptyProvider())

    response = client.post(
        "/api/debug/stream",
        json={
            "connection_id": connection["id"],
            "messages": [{"role": "user", "content": "开始"}],
        },
    )

    assert response.status_code == 200
    events = parse_sse(response.text)
    assert [event for event, _ in events] == ["meta", "error"]
    assert events[-1][1]["message"].startswith("Empty response")


def test_stream_failure_before_first_token_is_normal_http_error(
    client: TestClient, make_connection, monkeypatch
):
    connection = make_connection()
    monkeypatch.setattr(
        "app.api.debug.provider_for", lambda _connection: FailingBeforeFirstTokenProvider()
    )

    response = client.post(
        "/api/debug/stream",
        json={
            "connection_id": connection["id"],
            "messages": [{"role": "user", "content": "开始"}],
        },
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "上游不可用"


def test_stream_parses_chunked_inline_think_tags_and_marks_reasoning_as_parsed(
    client: TestClient, make_connection, monkeypatch
):
    connection = make_connection()
    monkeypatch.setattr("app.api.debug.provider_for", lambda _connection: InlineThinkProvider())

    response = client.post(
        "/api/debug/stream",
        json={
            "connection_id": connection["id"],
            "messages": [{"role": "user", "content": "开始"}],
        },
    )

    assert response.status_code == 200
    events = parse_sse(response.text)
    assert "".join(data["text"] for event, data in events if event == "reasoning") == "分析过程"
    assert "".join(data["text"] for event, data in events if event == "delta") == "最终回答"
    assert events[-1][0] == "done"
    assert events[-1][1]["reasoning_type"] == "parsed"


def test_stream_failure_after_partial_text_becomes_error_frame_without_done(
    client: TestClient, make_connection, monkeypatch
):
    connection = make_connection()
    monkeypatch.setattr(
        "app.api.debug.provider_for", lambda _connection: FailingMidStreamProvider()
    )

    response = client.post(
        "/api/debug/stream",
        json={
            "connection_id": connection["id"],
            "messages": [{"role": "user", "content": "开始"}],
        },
    )

    assert response.status_code == 200
    events = parse_sse(response.text)
    assert [event for event, _ in events] == ["meta", "delta", "error"]
    assert events[1][1] == {"text": "已经生成的部分"}
    assert events[2][1] == {"message": "流中途断开"}


# ---- 关了「流式」的连接走 /complete ----


class SilentCompleteProvider(LLMProvider):
    """关了流式的慢中转:整段写完才回,在那之前什么都不来"""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = False

    async def complete(self, messages: list[ChatMessage], model: str) -> str:
        self.started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return "太晚了"  # pragma: no cover


def hang_up_once_started(client: TestClient, path: str, body: bytes, started: asyncio.Event) -> list[dict]:
    """直接调 ASGI app:请求体发完、上游开始等以后,浏览器那头断开(玩家点了停止 / 重来)"""
    sent: list[dict] = []

    async def run() -> None:
        body_sent = False

        async def receive() -> dict:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await started.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [(b"content-type", b"application/json")],
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8000),
        }
        await asyncio.wait_for(client.app(scope, receive, send), timeout=5)

    asyncio.run(run())
    return sent


def test_关了流式时玩家点停止_后端也马上断掉上游请求(client: TestClient, make_connection, monkeypatch):
    connection = make_connection(stream=False)
    provider = SilentCompleteProvider()
    monkeypatch.setattr("app.api.debug.provider_for", lambda _connection: provider)
    body = json.dumps(
        {"connection_id": connection["id"], "messages": [{"role": "user", "content": "开始"}]}
    ).encode()

    sent = hang_up_once_started(client, "/api/debug/complete", body, provider.started)

    assert provider.cancelled
    assert sent[0]["type"] == "http.response.start"
    assert sent[0]["status"] == 499


class FixedReplyProvider(LLMProvider):
    def __init__(self, reply: str) -> None:
        self.reply = reply

    async def complete(self, messages: list[ChatMessage], model: str) -> str:
        return self.reply


def complete_once(client: TestClient, make_connection, monkeypatch, reply: str) -> dict:
    connection = make_connection(stream=False)
    monkeypatch.setattr("app.api.debug.provider_for", lambda _connection: FixedReplyProvider(reply))
    response = client.post(
        "/api/debug/complete",
        json={"connection_id": connection["id"], "messages": [{"role": "user", "content": "开始"}]},
    )
    assert response.status_code == 200
    return response.json()


def test_关了流式时写在正文里的think思考被分出来_不当台词(client: TestClient, make_connection, monkeypatch):
    out = complete_once(
        client, make_connection, monkeypatch, "<think>用户在打招呼，我要回应。</think>\n\n前辈，早。"
    )

    assert out["raw"] == "前辈，早。"
    assert out["reasoning"] == "用户在打招呼，我要回应。"
    assert out["reasoning_type"] == "parsed"


def test_关了流式时普通回复照原样返回_没有思考字段(client: TestClient, make_connection, monkeypatch):
    out = complete_once(client, make_connection, monkeypatch, "\n前辈，早。\n今天也很冷呢。")

    # 开头的空白和流式那边一样去掉,其余一个字不动
    assert out["raw"] == "前辈，早。\n今天也很冷呢。"
    assert out["reasoning"] is None
    assert out["reasoning_type"] is None


def test_关了流式时正文后面才出现的think字样不动(client: TestClient, make_connection, monkeypatch):
    out = complete_once(client, make_connection, monkeypatch, "她在纸上写了 <think> 两个字</think>。")

    assert out["raw"] == "她在纸上写了 <think> 两个字</think>。"
    assert out["reasoning"] is None
    assert out["reasoning_type"] is None


# ---- Gemini 流开始以后上游报错 ----


def test_Gemini流写到一半上游报过载_玩家看到原话而不是悄悄断在半截(
    client: TestClient, make_connection, monkeypatch
):
    body = (
        'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"前辈，"}]}}]}\r\n\r\n'
        'data: {"error":{"code":503,"message":"The model is overloaded. Please try again later.","status":"UNAVAILABLE"}}\r\n\r\n'
    )
    transport_client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                200, headers={"content-type": "text/event-stream"}, content=body.encode()
            )
        )
    )
    monkeypatch.setattr("app.llm.gemini_provider.make_http_client", lambda: transport_client)
    connection = make_connection(
        api_type="gemini", api_key="key", model="m", base_url="https://relay.test/v1beta"
    )

    response = client.post(
        "/api/debug/stream",
        json={"connection_id": connection["id"], "messages": [{"role": "user", "content": "开始"}]},
    )

    assert response.status_code == 200
    events = parse_sse(response.text)
    assert [event for event, _ in events] == ["meta", "delta", "error"]
    assert events[1][1] == {"text": "前辈，"}
    assert events[2][1]["message"].startswith("503 Service Unavailable: The model is overloaded")
