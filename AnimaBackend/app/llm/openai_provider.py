from collections.abc import AsyncIterator
from typing import Any

import httpx
import openai
from openai import AsyncOpenAI

from app.llm.base import ChatMessage, LLMProvider, StreamChunk
from app.llm.errors import LLMError, status_message
from app.llm.http_client import make_http_client
from app.llm.thinking import openai_params

# no standard exists for streamed chain-of-thought: DeepSeek uses
# reasoning_content, OpenRouter uses reasoning, and relays copy whichever they
# fronted first — so read both rather than betting on one
REASONING_FIELDS = ("reasoning_content", "reasoning")

DEFAULT_ENDPOINT = "https://api.openai.com/v1"


def _reasoning_of(delta: Any) -> str:
    """Best-effort chain-of-thought from a delta, whatever the vendor named it."""
    for field in REASONING_FIELDS:
        value = getattr(delta, field, None)
        if value is None and getattr(delta, "model_extra", None):
            value = delta.model_extra.get(field)
        if isinstance(value, str) and value:
            return value
    return ""


def _wire(m: ChatMessage) -> dict[str, str]:
    # name 只在有的时候带上 —— 有些中转站见到 "name": null 会报错
    out = {"role": m.role, "content": m.content}
    if m.name:
        out["name"] = m.name
    return out


def _is_web_page(e: openai.APIStatusError) -> bool:
    """A redirect or an HTML body means the request landed on a website (the
    relay's homepage, an nginx default page), not on an API route — almost
    always a base URL missing its /v1."""
    if 300 <= e.status_code < 400:
        return True
    content_type = e.response.headers.get("content-type", "")
    return "text/html" in content_type or e.response.text.lstrip()[:1] == "<"


class OpenAICompatibleProvider(LLMProvider):
    """OpenAI official API plus anything speaking its chat-completions dialect:
    relay/proxy services, OpenRouter, DeepSeek, Ollama, LM Studio, vLLM, ...
    """

    def __init__(self, api_key: str | None, base_url: str | None = None, thinking: str | None = None):
        # 地址栏留空就是官方地址,自己写死:交给 SDK 一个 None 它会改读环境变量 OPENAI_BASE_URL,
        # 用户环境里设过中转站的话官方 key 就悄悄发去那里;Docker 里这个变量是空字符串,
        # SDK 拿空字符串当地址,请求直接坏掉
        self._base_url = (base_url or "").strip() or DEFAULT_ENDPOINT
        # 连接上的思考深浅,每次请求都带上(见 app/llm/thinking.py)
        self._extra = openai_params(thinking)
        # local services (Ollama, LM Studio) need no key, but the SDK requires one
        self._client = AsyncOpenAI(
            api_key=api_key or "sk-no-key",
            base_url=self._base_url,
            http_client=make_http_client(),
            # 不让 SDK 在后台自动重发(默认 5xx / 429 / 超时各再发两次):重不重发由玩家点重试 / 重来决定。
            # 中转站回 524 或超时的时候上游往往还在写、照样计费,悄悄重发就是多扣钱、多等几轮超时。
            # 每次请求都新建客户端,没有「复用的旧连接被对面断掉」要靠重试兜底的情况
            max_retries=0,
        )

    def _web_page_message(self, status: int) -> str:
        base = self._base_url.rstrip("/")
        return f"Got a web page instead of an API response from {base or DEFAULT_ENDPOINT} (HTTP {status})"

    def _map_error(self, e: Exception) -> LLMError:
        endpoint = self._base_url
        # 报错只写上游原话和事实,不写建议(界面上直接给用户看)
        # order matters: specific status errors subclass APIStatusError,
        # and APITimeoutError subclasses APIConnectionError
        if isinstance(e, openai.APIStatusError) and _is_web_page(e):
            return LLMError(self._web_page_message(e.status_code), explained=True)
        if isinstance(e, openai.APIStatusError):
            return LLMError(status_message(e.status_code, e.body if e.body is not None else e.message))
        if isinstance(e, openai.APITimeoutError):
            return LLMError(f"Request to {endpoint} timed out")
        if isinstance(e, openai.APIConnectionError):
            cause = f": {e.__cause__}" if e.__cause__ else ""
            return LLMError(f"Cannot connect to {endpoint}{cause}")
        # 流开始以后 SDK 不再包一层,读流时的 httpx 异常原样冒上来,而超时异常的文字常常是空的。
        # 这时已经连上了,所以别用「Cannot connect」开头(前端会认成连不上)。
        # explained=True:api/connections.py 否则会改用底层异常那句空文字
        if isinstance(e, httpx.TimeoutException):
            return LLMError(f"Request to {endpoint} timed out", explained=True)
        if isinstance(e, httpx.TransportError):
            return LLMError(f"Stream interrupted: {str(e) or type(e).__name__}", explained=True)
        return LLMError(f"Request failed: {str(e) or type(e).__name__}")

    async def complete(self, messages: list[ChatMessage], model: str) -> str:
        try:
            response = await self._client.chat.completions.create(
                model=model,
                messages=[_wire(m) for m in messages],
                **self._extra,
            )
        except Exception as e:
            raise self._map_error(e) from e
        if not response.choices:
            raise LLMError("Empty response: no choices")
        return response.choices[0].message.content or ""

    async def stream(
        self, messages: list[ChatMessage], model: str
    ) -> AsyncIterator[StreamChunk]:
        # split so auth/model errors surface from create() before any chunk is
        # yielded — the endpoint relies on that to still answer with a real 502
        try:
            events = await self._client.chat.completions.create(
                model=model,
                messages=[_wire(m) for m in messages],
                stream=True,
                **self._extra,
            )
        except Exception as e:
            raise self._map_error(e) from e

        try:
            async for event in events:
                if not event.choices:
                    continue  # usage-only frames, sent by some relays at the end
                delta = event.choices[0].delta
                if delta is None:
                    continue
                text = delta.content or ""
                reasoning = _reasoning_of(delta)
                if text or reasoning:
                    yield StreamChunk(text=text, reasoning=reasoning)
        except Exception as e:
            raise self._map_error(e) from e

    async def list_models(self) -> list[str]:
        try:
            page = await self._client.models.list()
        except Exception as e:
            raise self._map_error(e) from e
        return [m.id for m in page.data]
