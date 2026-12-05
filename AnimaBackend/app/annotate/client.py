"""和决策模型说话:进程里一个常驻的 httpx 客户端,连接复用。

每次新建连接都要重新握手:实测一句的判断新连接要 0.54 秒(p50),复用连接 0.16 秒。
所以客户端只建一次;玩家发消息时前端先叫一声 warmup,LLM 还在想的时候把连接连好。

连哪儿、用哪种格式、用哪个 key 由连接列表决定(app/annotate/connections.py);
三种格式(System One / Google / OpenAI)的换算在 app/annotate/formats.py。
"""

import asyncio
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from app.annotate import formats
from app.annotate.connections import Resolved
from app.tts.http import _ssl_context

# 一句的判断通常 0.2 秒;过了这么久还没回,这句就不标了(前端照没标处理)
TIMEOUT = 8.0
# 过了这么久还没回就再发一份(见 ask)
HEDGE_AFTER = 1.0


class JevError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT,
        verify=_ssl_context(),
        limits=httpx.Limits(max_connections=16, max_keepalive_connections=8, keepalive_expiry=300),
    )


_client: httpx.AsyncClient | None = None


def _shared() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = make_client()
    return _client


def reset() -> None:
    """测试用:下次按当前的 make_client 重新建"""
    global _client
    _client = None


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/"


def _error(name: str, e: BaseException | None, r: httpx.Response | None, url: str) -> JevError:
    if isinstance(e, httpx.TimeoutException):
        return JevError(504, f"{name} 判断超时({TIMEOUT:.0f} 秒没回)")
    if e is not None:
        return JevError(502, f"连不上 {name}({urlsplit(url).netloc}):{e}")
    assert r is not None
    return JevError(502, f"{name}: {formats.http_error(r.status_code, r.text)}")


@dataclass(frozen=True)
class Answer:
    answers: dict
    # 输入 token:先回来的那份报的
    tokens: int
    ms: int
    # 发出去了几份(0 = 全在本地判完,1,或者重发以后 2):记用量时都算
    sent: int


async def ask(target: Resolved, state, questions: dict) -> Answer:
    """用这条连接问一次。失败抛 JevError。

    过了 HEDGE_AFTER 秒还没回就再发一份一样的,先回来的算数:实测 2464 次里有 1.5% 超过
    1.5 秒、最慢 28 秒,重发的那份通常 0.2 秒就回来。只有慢的那些多花一次钱
    """
    c = target.conn
    url = c.effective_url
    prep = formats.prepare(c.format, c.effective_model, target.key, url, state, questions)
    if prep.body is None:
        return Answer(prep.local, 0, 0, 0)
    started = time.perf_counter()

    def post() -> asyncio.Task:
        return asyncio.create_task(_shared().post(url, json=prep.body, headers=prep.headers))

    pending: set[asyncio.Task] = {post()}
    done, _ = await asyncio.wait(pending, timeout=HEDGE_AFTER)
    if not done:
        pending.add(post())
    sent = len(pending)
    failure: tuple[BaseException | None, httpx.Response | None] = (None, None)
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                e = task.exception()
                r = None if e is not None else task.result()
                if r is not None and r.status_code == 200:
                    ms = round((time.perf_counter() - started) * 1000)
                    try:
                        data = r.json()
                    except ValueError:
                        data = None
                    if not isinstance(data, dict):
                        # 回了 200 但不是 JSON 对象(网关的错误页之类):当成服务出错,别 500
                        raise JevError(502, f"{c.name} 返回的不是 JSON")
                    try:
                        answers, tokens = formats.parse(c.format, data, prep.local)
                    except formats.FormatError as err:
                        raise JevError(502, f"{c.name}: {err}") from err
                    return Answer(answers, tokens, ms, sent)
                failure = (e, r)
    finally:
        for task in pending:
            task.cancel()
    raise _error(c.name, *failure, url)


async def warmup(url: str) -> None:
    """先把连接连上(GET 那台主机的首页,回 404 也算连上了)。连不上不报错"""
    try:
        await _shared().get(_origin(url))
    except httpx.HTTPError:
        pass
