import logging
from collections.abc import AsyncIterator
from typing import Any

import anthropic
import httpx
from anthropic import AsyncAnthropic

from app.llm.base import ChatMessage, LLMProvider, StreamChunk
from app.llm.errors import LLMError, _upstream_text, status_message
from app.llm.http_client import make_http_client
from app.llm.thinking import anthropic_params

logger = logging.getLogger(__name__)

# 5-minute TTL: writes cost 1.25x input, reads 0.1x — pays off from the
# second request inside the window, which a live chat easily hits
EPHEMERAL = {"type": "ephemeral"}

DEFAULT_ENDPOINT = "https://api.anthropic.com"

# 思考也算在 max_tokens 里。Opus 5.5 关不掉思考、也不返回思考内容，1024 时
# 思考吃掉一半多，正文只剩一两段就被切断(2026-09-28 实测中转站)。回复多长由
# 提示词管，这里只防失控；16000 也是 SDK 非流式请求不报超时警告的上限
MAX_TOKENS = 16000

# 官方文档里错误类型和状态码一一对应。流已经开始(响应头是 200)以后上游再推 event: error,
# SDK 拿这次响应的 200 造报错,报出来就成了「200 OK: Overloaded」,看着像成功了;
# 照这张表换回这个错误本来的状态码
STREAM_ERROR_STATUS = {
    "invalid_request_error": 400,
    "authentication_error": 401,
    "billing_error": 402,
    "permission_error": 403,
    "not_found_error": 404,
    "request_too_large": 413,
    "rate_limit_error": 429,
    "api_error": 500,
    "timeout_error": 504,
    "overloaded_error": 529,
}


def _stream_error_message(e: anthropic.APIStatusError) -> str:
    inner = e.body.get("error") if isinstance(e.body, dict) else None
    kind = inner.get("type") if isinstance(inner, dict) else None
    status = STREAM_ERROR_STATUS.get(kind) if isinstance(kind, str) else None
    if status:
        return status_message(status, e.body)
    # 中转站自己起名的类型查不到状态码,就只说流断了 + 上游原话
    return f"Stream interrupted: {_upstream_text(e.body) or kind or e.message}"


def _log_usage(model: str, usage: Any) -> None:
    """One line per request, so a relay that silently drops cache_control
    shows up as a hit rate stuck at 0%."""
    if usage is None:
        return
    # relays that don't cache omit these fields entirely
    read = getattr(usage, "cache_read_input_tokens", None) or 0
    write = getattr(usage, "cache_creation_input_tokens", None) or 0
    fresh = usage.input_tokens or 0
    total = read + write + fresh
    hit = f"{read / total:.0%}" if total else "-"
    logger.info(
        "Anthropic %s 用量：缓存读 %d · 缓存写 %d · 未缓存 %d · 输出 %d · 命中 %s",
        model, read, write, fresh, usage.output_tokens or 0, hit,
    )


def _warn_if_truncated(model: str, stop_reason: str | None, limit: int) -> None:
    """The reply just stops mid-sentence on screen, so leave a trace here."""
    if stop_reason == "max_tokens":
        logger.warning(
            "Anthropic %s 回复被截断：输出到了 max_tokens 上限 %d（思考也算在内）",
            model, limit,
        )


class AnthropicProvider(LLMProvider):
    def __init__(self, api_key: str, base_url: str | None = None, thinking: str | None = None):
        # 地址栏留空(界面写着「留空使用官方 API」)就是官方地址,自己写死:交给 SDK 一个 None
        # 它会改读环境变量 ANTHROPIC_BASE_URL(用中转跑 Claude Code 的人常设),key 就悄悄发去那里
        self._base_url = (base_url or "").strip() or DEFAULT_ENDPOINT
        # 连接上的思考深浅,每次请求都带上(见 app/llm/thinking.py)
        self._extra = anthropic_params(thinking)
        self._client = AsyncAnthropic(
            api_key=api_key,
            base_url=self._base_url,
            http_client=make_http_client(),
            # 不让 SDK 在后台自动重发(默认 5xx / 429 / 529 / 超时各再发两次):重不重发由玩家点重试 / 重来决定。
            # 中转站回 524 或超时的时候上游往往还在写、照样计费,悄悄重发就是多扣钱、多等几轮超时。
            # 每次请求都新建客户端,没有「复用的旧连接被对面断掉」要靠重试兜底的情况
            max_retries=0,
        )

    def _map_error(self, e: Exception) -> LLMError:
        endpoint = self._base_url
        # 报错只写上游原话和事实,不写建议(界面上直接给用户看)
        # APITimeoutError subclasses APIConnectionError, so it goes first
        if isinstance(e, anthropic.APIStatusError) and 200 <= e.status_code < 300:
            return LLMError(_stream_error_message(e))
        if isinstance(e, anthropic.APIStatusError):
            return LLMError(status_message(e.status_code, e.body if e.body is not None else e.message))
        if isinstance(e, anthropic.APITimeoutError):
            return LLMError(f"Request to {endpoint} timed out")
        if isinstance(e, anthropic.APIConnectionError):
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

    @staticmethod
    def _split(messages: list[ChatMessage]) -> tuple[str | list[dict], list[dict]]:
        """Anthropic takes the system prompt out of band, not as a message role.

        Unlike OpenAI, Anthropic only caches prompts that carry explicit
        breakpoints. One goes on the system prompt so it stays cached when old
        history is trimmed off the front; one goes on the newest turn so the next
        request (or a swipe) reuses the whole history up to it.
        """
        system: str | list[dict] = "\n\n".join(m.content for m in messages if m.role == "system")
        turns = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
        # the API rejects whitespace-only text blocks, so those stay plain strings
        if system.strip():
            system = [{"type": "text", "text": system, "cache_control": EPHEMERAL}]
        if turns and turns[-1]["content"].strip():
            text = turns[-1]["content"]
            turns[-1]["content"] = [{"type": "text", "text": text, "cache_control": EPHEMERAL}]
        return system, turns

    async def complete(self, messages: list[ChatMessage], model: str) -> str:
        system, turns = self._split(messages)
        try:
            response = await self._client.messages.create(
                model=model,
                system=system,
                messages=turns,
                max_tokens=MAX_TOKENS,
                **self._extra,
            )
        except Exception as e:
            raise self._map_error(e) from e
        _log_usage(model, response.usage)
        _warn_if_truncated(model, response.stop_reason, MAX_TOKENS)
        return "".join(block.text for block in response.content if block.type == "text")

    async def stream(
        self, messages: list[ChatMessage], model: str
    ) -> AsyncIterator[StreamChunk]:
        system, turns = self._split(messages)
        # split so auth/model errors surface from create() before any chunk is
        # yielded — the endpoint relies on that to still answer with a real 502
        try:
            events = await self._client.messages.create(
                model=model,
                system=system,
                messages=turns,
                max_tokens=MAX_TOKENS,
                stream=True,
                **self._extra,
            )
        except Exception as e:
            raise self._map_error(e) from e

        usage = None
        stop_reason = None
        try:
            async for event in events:
                # input/cache counts arrive up front; the final output count
                # and stop reason arrive in message_delta just before the end
                if event.type == "message_start":
                    usage = event.message.usage
                elif event.type == "message_delta":
                    stop_reason = event.delta.stop_reason
                    if usage is not None:
                        usage.output_tokens = event.usage.output_tokens
                if event.type != "content_block_delta":
                    continue
                delta = event.delta
                if delta.type == "text_delta":
                    yield StreamChunk(text=delta.text)
                elif delta.type == "thinking_delta":
                    yield StreamChunk(reasoning=delta.thinking)
                # signature_delta carries the thinking signature — nothing to show
        except Exception as e:
            raise self._map_error(e) from e
        _log_usage(model, usage)
        _warn_if_truncated(model, stop_reason, MAX_TOKENS)

    async def list_models(self) -> list[str]:
        try:
            page = await self._client.models.list()
        except Exception as e:
            raise self._map_error(e) from e
        return [m.id for m in page.data]
