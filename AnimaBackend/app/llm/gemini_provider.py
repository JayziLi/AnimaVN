"""Google Gemini 原生协议(不是 OpenAI 兼容那套)。

直接用 httpx 发请求,不装 Google 的 SDK。思考深浅有专门的字段,思考内容是单独标记
的一段,所以能像 Anthropic 一样分开显示。设计见
docs/superpowers/specs/2026-11-10-gemini-api-type.md
"""

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.llm.base import ChatMessage, LLMProvider, StreamChunk
from app.llm.errors import LLMError, _upstream_text, status_message
from app.llm.http_client import make_http_client
from app.llm.thinking import gemini_params

logger = logging.getLogger(__name__)

DEFAULT_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta"

# 思考模型可能很久才出第一个字,读超时给足;连接超时短一点,连不上早点说
TIMEOUT = httpx.Timeout(600.0, connect=10.0)

MAX_MODEL_PAGES = 5


def _normalize_base(base_url: str | None) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return DEFAULT_ENDPOINT
    # 老的兼容地址(…/v1beta/openai)只改类型就能用
    if base.endswith("/openai"):
        base = base[: -len("/openai")].rstrip("/")
    return base or DEFAULT_ENDPOINT


def _model_path(model: str) -> str:
    return model[len("models/"):] if model.startswith("models/") else model


def _json_or_text(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return response.text


def _is_web_page(response: httpx.Response, body_read: bool = True) -> bool:
    if 300 <= response.status_code < 400:
        return True
    if "text/html" in response.headers.get("content-type", "").lower():
        return True
    # a streamed reply's body isn't read yet; only headers can be judged then
    return body_read and response.content.lstrip()[:1] == b"<"


def _convert(messages: list[ChatMessage]) -> tuple[str | None, list[dict]]:
    """ChatMessage 列表 → (systemInstruction 文字, contents)。

    规则和酒馆的 convertGooglePrompt 一个思路:空消息丢掉;开头的 system 进
    systemInstruction;之后的 system 当 user 回合、位置不动(深度注入的块才不会跑到
    开头);相邻同角色并成一个回合(Gemini 要求 user / model 交替)。
    """
    live = [m for m in messages if m.content and m.content.strip()]
    lead = 0
    while lead < len(live) and live[lead].role == "system":
        lead += 1
    system_text = "\n\n".join(m.content for m in live[:lead])

    turns: list[dict] = []
    for m in live[lead:]:
        role = "model" if m.role == "assistant" else "user"
        if turns and turns[-1]["role"] == role:
            turns[-1]["parts"][0]["text"] += "\n\n" + m.content
        else:
            turns.append({"role": role, "parts": [{"text": m.content}]})

    if not turns and system_text:
        # 一个回合都没有时 Gemini 会拒绝,把 system 的文字当 user 发
        return None, [{"role": "user", "parts": [{"text": system_text}]}]
    return (system_text or None), turns


class _Outcome:
    """Tracks what came back so "no text" can be explained after the fact."""

    def __init__(self) -> None:
        self.has_text = False
        self.block_reason: str | None = None
        self.finish_reason: str | None = None

    def absorb(self, data: Any) -> tuple[str, str]:
        """Record one response object; return (reasoning, text) found in it."""
        if not isinstance(data, dict):
            return "", ""
        feedback = data.get("promptFeedback")
        if isinstance(feedback, dict) and feedback.get("blockReason"):
            self.block_reason = feedback["blockReason"]
        candidates = data.get("candidates")
        cand = candidates[0] if isinstance(candidates, list) and candidates else None
        if not isinstance(cand, dict):
            return "", ""
        if cand.get("finishReason"):
            self.finish_reason = cand["finishReason"]
        content = cand.get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        reasoning: list[str] = []
        text: list[str] = []
        for part in parts or []:
            piece = part.get("text") if isinstance(part, dict) else None
            if not isinstance(piece, str):
                continue  # 只有 thoughtSignature 的段
            (reasoning if part.get("thought") else text).append(piece)
        out_text = "".join(text)
        if out_text:
            self.has_text = True
        return "".join(reasoning), out_text

    def check(self) -> None:
        if self.has_text:
            return
        if self.block_reason:
            raise LLMError(f"Prompt blocked: {self.block_reason}")
        # MAX_TOKENS 也算:思考算在输出额度里,额度被思考用光时一个字正文都没有
        if self.finish_reason and self.finish_reason != "STOP":
            raise LLMError(f"No text returned: finishReason {self.finish_reason}")


# SSE 里这几种行本来就不是数据,不用收起来
_SSE_FIELDS = ("event:", "id:", "retry:", ":")


def _stream_error(data: Any) -> LLMError | None:
    """流已经开始(200)以后上游推来的报错,比如 {"error": {"code": 503, "message": "The model is
    overloaded."}}。没有这一步的话 absorb 只看 candidates,报错原话被吞掉,前面一个字都没出就成了
    「Empty response」,出过字就悄悄停在半截、当成完整回复存下来"""
    if isinstance(data, list):
        # 不带 alt=sse 的写法是整个一个数组
        for item in data:
            found = _stream_error(item)
            if found is not None:
                return found
        return None
    if not isinstance(data, dict):
        return None
    error = data.get("error")
    if not (isinstance(error, dict) and error) and not (isinstance(error, str) and error.strip()):
        return None
    code = error.get("code") if isinstance(error, dict) else None
    if isinstance(code, int) and not isinstance(code, bool):
        return LLMError(status_message(code, data))
    return LLMError(_upstream_text(data) or "Stream error")


class GeminiProvider(LLMProvider):
    def __init__(self, api_key: str, base_url: str | None = None, thinking: str | None = None):
        self._api_key = api_key
        self._base = _normalize_base(base_url)
        # 连接上的思考深浅,每次请求都带上(见 app/llm/thinking.py)
        self._thinking_config = gemini_params(thinking)
        self._client = make_http_client()
        # 认证头怎么带只看是不是 Google 自己的域名,和型号、能力无关
        self._google_host = (httpx.URL(self._base).host or "").endswith("googleapis.com")

    def _headers(self) -> dict[str, str]:
        headers = {"x-goog-api-key": self._api_key, "content-type": "application/json"}
        if not self._google_host:
            # 中转站:聊天接口认 x-goog-api-key,模型列表接口却只认 Bearer(teamorouter 实测 401)。
            # Google 自己不能带 —— 收到 Bearer <API key> 会当成 OAuth 令牌,回 401
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _body(self, messages: list[ChatMessage]) -> dict:
        system, contents = _convert(messages)
        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"thinkingConfig": self._thinking_config},
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        return body

    def _map_transport_error(self, e: Exception) -> LLMError:
        # 报错只写上游原话和事实,不写建议(界面上直接给用户看)。
        # explained=True:api/connections.py 否则会改用底层异常的文字,而 httpx 超时异常的文字常常是空的
        if isinstance(e, httpx.TimeoutException):
            return LLMError(f"Request to {self._base} timed out", explained=True)
        if isinstance(e, httpx.TransportError):
            return LLMError(f"Cannot connect to {self._base}: {e}", explained=True)
        return LLMError(f"Request failed: {e}")

    def _map_read_error(self, e: Exception) -> LLMError:
        """流已经开始、读流时出的错。这时已经连上了(往往还吐过字),所以别用「Cannot connect」开头:
        前端 genFail.ts 会把它归成「连不上模型」。httpx 的 ReadError 这类文字常常是空的,空就写异常名"""
        if isinstance(e, httpx.TimeoutException):
            return self._map_transport_error(e)
        if isinstance(e, httpx.TransportError):
            return LLMError(f"Stream interrupted: {str(e) or type(e).__name__}", explained=True)
        return LLMError(f"Request failed: {str(e) or type(e).__name__}")

    def _check_response(self, response: httpx.Response) -> None:
        """Raise for web pages and non-200 replies. response must be fully read."""
        if _is_web_page(response):
            raise LLMError(
                f"Got a web page instead of an API response from {self._base}"
                f" (HTTP {response.status_code})",
                explained=True,
            )
        if response.status_code != 200:
            raise LLMError(status_message(response.status_code, _json_or_text(response)))

    async def complete(self, messages: list[ChatMessage], model: str) -> str:
        url = f"{self._base}/models/{_model_path(model)}:generateContent"
        try:
            response = await self._client.post(
                url, headers=self._headers(), json=self._body(messages), timeout=TIMEOUT
            )
        except httpx.HTTPError as e:
            raise self._map_transport_error(e) from e
        self._check_response(response)
        try:
            data = response.json()
        except ValueError as e:
            raise LLMError(f"Request failed: reply is not JSON: {e}") from e
        outcome = _Outcome()
        _, text = outcome.absorb(data)
        outcome.check()
        return text

    async def stream(
        self, messages: list[ChatMessage], model: str
    ) -> AsyncIterator[StreamChunk]:
        url = f"{self._base}/models/{_model_path(model)}:streamGenerateContent"
        request = self._client.build_request(
            "POST", url, params={"alt": "sse"}, headers=self._headers(),
            json=self._body(messages), timeout=TIMEOUT,
        )
        outcome = _Outcome()
        # 不带 data: 的行先收着:官方接口中途报错时可能直接推一段多行 JSON,流结束后再拼起来认
        stray: list[str] = []
        # 状态码在读正文之前检查,所以上游的报错在第一次取数据时就抛出
        # (api/debug.py 靠这个回一个正常的 502)
        try:
            response = await self._client.send(request, stream=True)
        except httpx.HTTPError as e:
            raise self._map_transport_error(e) from e
        try:
            if _is_web_page(response, body_read=False) or response.status_code != 200:
                try:
                    await response.aread()
                except httpx.HTTPError as e:
                    raise self._map_transport_error(e) from e
                self._check_response(response)
            try:
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line.startswith("data:"):
                        if line and not line.startswith(_SSE_FIELDS):
                            stray.append(line)
                        continue
                    payload = line[len("data:"):].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    try:
                        data = json.loads(payload)
                    except ValueError:
                        continue
                    # 中转站多半是 data: {"error": ...} 这样一行
                    error = _stream_error(data)
                    if error is not None:
                        raise error
                    reasoning, text = outcome.absorb(data)
                    if reasoning:
                        yield StreamChunk(reasoning=reasoning)
                    if text:
                        yield StreamChunk(text=text)
            except httpx.HTTPError as e:
                raise self._map_read_error(e) from e
        finally:
            await response.aclose()
        if stray:
            try:
                error = _stream_error(json.loads("".join(stray)))
            except ValueError:
                error = None  # 认不出的行照旧不管
            if error is not None:
                raise error
        outcome.check()

    async def list_models(self) -> list[str]:
        names: list[str] = []
        token: str | None = None
        for _ in range(MAX_MODEL_PAGES):
            params: dict[str, Any] = {"pageSize": 1000}
            if token:
                params["pageToken"] = token
            try:
                response = await self._client.get(
                    f"{self._base}/models", params=params, headers=self._headers(),
                    timeout=TIMEOUT,
                )
            except httpx.HTTPError as e:
                raise self._map_transport_error(e) from e
            self._check_response(response)
            try:
                data = response.json()
            except ValueError as e:
                raise LLMError(f"Request failed: reply is not JSON: {e}") from e
            if not isinstance(data, dict):
                break
            for item in data.get("models") or []:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    continue
                methods = item.get("supportedGenerationMethods")
                if methods is not None and "generateContent" not in methods:
                    continue
                names.append(_model_path(item["name"]))
            # 中转站可能回 OpenAI 的样子
            for item in data.get("data") or []:
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    names.append(item["id"])
            token = data.get("nextPageToken")
            if not token:
                break
        return names
