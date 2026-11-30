"""MiniMax 语音适配器(官方原生接口,不是 OpenAI 格式)。云端服务,没有权重要切、没有锁。

- POST {base}/v1/t2a_v2,JSON 请求体;音色是 voice_setting.voice_id(声音的 params.voice),不带参考音频
- 情绪是 voice_setting.emotion 里的一个词(happy / sad / …):API 层把立绘表情名换好放进 params.emotion
- 回的是 JSON,音频在 data.audio 里(十六进制);HTTP 200 也可能是错,看 base_resp.status_code
- POST {base}/v1/get_voice 拉音色列表(系统音色 + 这个账号克隆的)
- 国内站 api.minimaxi.com 和国际站 api.minimax.io 的 key 不通用;报错显示服务回的原文
"""

from pathlib import Path
from typing import Any

import httpx

from app.tts.base import TTSError, VoiceSpec
from app.tts.emotion_presets import _BY_NAME
from app.tts.http import make_tts_client, transport_error
from app.tts.openai_speech import sniff_mime

SERVICE = "MiniMax"
OFFICIAL = "https://api.minimaxi.com"
DEFAULT_MODEL = "speech-2.8-hd"
TTS_TIMEOUT = 90.0
PING_TIMEOUT = 20.0
BAD_KEY = "key 不对(国内站 api.minimaxi.com 和国际站 api.minimax.io 的 key 不通用)"
# base_resp.status_code:1004 鉴权失败、2049 key 无效
_KEY_CODES = {1004, 2049}
_LANG_BOOST = {"zh": "Chinese", "ja": "Japanese", "en": "English", "yue": "Chinese,Yue", "ko": "Korean"}
# 内置表情的情绪向量里最重的那一维(app/contracts.py 的 EMO_DIMS)→ MiniMax 的情绪词;平静 = 不带,让它按文字自己念
_DIM_EMOTION = {"高兴": "happy", "愤怒": "angry", "悲伤": "sad", "害怕": "fearful", "厌恶": "disgusted", "忧郁": "sad", "惊讶": "surprised"}


def emotion_for(name: str | None) -> str | None:
    """立绘表情名(内置名字或别名)→ MiniMax 的情绪词;平静、不认识的、没传 = None(不带情绪)"""
    dims = _BY_NAME.get((name or "").strip().casefold())
    if not dims:
        return None
    top = max(dims, key=lambda k: dims[k])
    return _DIM_EMOTION.get(top)


def _fail(res: httpx.Response) -> TTSError | None:
    """这次回复算不算错:HTTP 不是 200,或者 200 但 base_resp.status_code 不是 0"""
    try:
        body = res.json()
    except ValueError:
        body = None
    base = body.get("base_resp") if isinstance(body, dict) else None
    code = base.get("status_code") if isinstance(base, dict) else None
    if code in _KEY_CODES or res.status_code == 401:
        return TTSError(400, BAD_KEY)
    if res.status_code == 200 and code in (0, None) and isinstance(body, dict):
        return None
    msg = str(base.get("status_msg") or "") if isinstance(base, dict) else ""
    raw = res.text.strip()
    return TTSError(502, msg or (raw[:500] if raw else f"HTTP {res.status_code}"))


class MiniMaxEngine:
    def __init__(self, base_url: str, model: str = "", api_key: str = ""):
        self.base_url = (base_url or OFFICIAL).rstrip("/")
        self.model = model or DEFAULT_MODEL
        self.api_key = api_key
        self.last_voice_count: int | None = None

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def request_body(self, text: str, voice: VoiceSpec) -> dict[str, Any]:
        setting: dict[str, Any] = {"voice_id": str(voice.params.get("voice") or ""), "speed": voice.speed, "vol": 1, "pitch": 0}
        if voice.params.get("emotion"):
            setting["emotion"] = voice.params["emotion"]
        return {
            "model": self.model,
            "text": text,
            "stream": False,
            "output_format": "hex",
            "language_boost": _LANG_BOOST.get((voice.text_lang or "").lower(), "auto"),
            "voice_setting": setting,
            "audio_setting": {"format": "mp3", "sample_rate": 32000, "bitrate": 128000, "channel": 1},
        }

    def cache_material(self, text: str, voice: VoiceSpec) -> dict[str, Any]:
        return {"engine": "minimax", "base": self.base_url, **self.request_body(text, voice)}

    async def _post(self, path: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        try:
            async with make_tts_client(self.base_url, timeout) as client:
                res = await client.post(f"{self.base_url}{path}", json=body, headers=self._auth())
        except httpx.HTTPError as e:
            raise TTSError(*transport_error(self.base_url, SERVICE, e)) from e
        err = _fail(res)
        if err is not None:
            raise err
        return res.json()

    async def synthesize(self, text: str, voice: VoiceSpec) -> tuple[bytes, str]:
        body = await self._post("/v1/t2a_v2", self.request_body(text, voice), TTS_TIMEOUT)
        data = body.get("data")
        raw = data.get("audio") if isinstance(data, dict) else None
        try:
            audio = bytes.fromhex(raw) if isinstance(raw, str) else b""
        except ValueError:
            audio = b""
        if not audio:
            raise TTSError(502, f"{SERVICE} 没回音频")
        return audio, sniff_mime(audio, "audio/mpeg")

    async def warmup(self, voice: VoiceSpec, force: bool) -> None:
        return None

    async def list_voices(self) -> list[dict[str, str]]:
        """这把 key 能用的音色:系统音色在前,再是账号里克隆的、文字生成的。{id, name, group}"""
        body = await self._post("/v1/get_voice", {"voice_type": "all"}, PING_TIMEOUT)
        out: list[dict[str, str]] = []
        for field, group in (("system_voice", "system"), ("voice_cloning", "cloned"), ("voice_generation", "cloned")):
            for v in body.get(field) or []:
                vid = v.get("voice_id") if isinstance(v, dict) else None
                if isinstance(vid, str) and vid:
                    out.append({"id": vid, "name": str(v.get("voice_name") or vid), "group": group})
        self.last_voice_count = len(out)
        return out

    async def ping(self) -> None:
        await self.list_voices()

    async def reference_audio(self, path: str) -> tuple[bytes, str]:
        raise TTSError(501, f"{SERVICE} 没有参考音频,音色是它那边现成的")

    async def download(self, path: str, dest: Path) -> int:
        raise TTSError(501, f"{SERVICE} 是云端服务,没有文件可拉")
