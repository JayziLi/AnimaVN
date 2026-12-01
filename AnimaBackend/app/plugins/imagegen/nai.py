"""NovelAI 出图(2026-10-09 实测过的写法,原型在会话 e613e94d 的 scratchpad cg/nai_test.py)。

- 地址 https://image.novelai.net/ai/generate-image,回的是 zip,里面一张 PNG。
- Cloudflare 会拦没有浏览器 User-Agent 的请求(403 / error code 1010),所以要带浏览器的 UA 和 Origin / Referer。
- 同一个账号同时只能画一张(多发回 429 Concurrent generation is locked),这里用一把锁排队;偶发 5xx 重试。
- 账户:/user/subscription 的 tier(3 = Opus)、Anlas、usage.percent(Opus 画 V5 的免费额度还剩百分之几)。
- 免费范围(Opus):面积不超过 1024×1024、步数不超过 28、一次一张。超出的每张都扣 Anlas。
- 角色参考(director_reference_*):V4.5 图要补成 1024×1536 / 1536×1024 / 1472×1472。
  10-09 星绘:V4.5 + 立绘原图、提示词不写长相,一致性最好。
  V5 以前发了回 500,11-24 NovelAI 上线 V5 的 Precise Reference(11-30 实测 Full / Curated 都行,每张参考 5 Anlas):
  图照网页裁成一兆像素的桶、没有还原度;连画风参考用关掉「Prefer same outfit」的那种,衣服照指导模型写的画。
- 多人时默认不给坐标(网页上的「AI's Choice」):10-18 让指导模型定坐标,两个人常被挤在一起画糊、动作对调;
  不给坐标、站位写进英文构图句,同种子重画都好了(用户:「让模型自己根据上下文定,不要限定」)。
"""

from __future__ import annotations

import asyncio
import base64
import io
import math
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from app.llm.http_client import make_http_client
from app.plugins.imagegen.backends.base import CharPrompt

HOST = "https://image.novelai.net"
V5_FULL = "nai-diffusion-5-full"
V5_CURATED = "nai-diffusion-5-curated"
V45_FULL = "nai-diffusion-4-5-full"
V45_CURATED = "nai-diffusion-4-5-curated"
MODELS = (V5_CURATED, V5_FULL, V45_FULL, V45_CURATED)
# 只画全年龄时换成的那个
SFW_OF = {V5_FULL: V5_CURATED, V45_FULL: V45_CURATED}

FREE_PIXELS = 1024 * 1024
FREE_STEPS = 28
RETRY_CODES = (429, 502, 503, 504)

# ── 网页上的选项(10-12 从 novelai.net/image 的前端代码里抄的) ──
# 采样器:网页给 V4 / V5 列的那几个(推荐 Euler Ancestral)
SAMPLERS = (
    "k_euler_ancestral",
    "k_euler",
    "k_dpmpp_2s_ancestral",
    "k_dpmpp_2m_sde",
    "k_dpmpp_2m",
    "k_dpmpp_sde",
)
# 噪声调度:只有 V4.5 能选(V5 网页固定 karras);没选时按采样器的默认
NOISE_SCHEDULES = ("karras", "exponential", "polyexponential")
_NOISE_DEFAULT = {"k_dpmpp_2m": "exponential"}
# Variety+:网页发 skip_cfg_above_sigma = 58 × √(面积 / 832×1216),只有 V4.5 有
VARIETY_SIGMA = 58
_BASE_PIXELS = 832 * 1216

_UC_V5 = {
    "heavy": "lowres, artistic error, film grain, scan artifacts, worst quality, bad quality, jpeg artifacts, very displeasing, "
    "chromatic aberration, dithering, halftone, screentone, multiple views, logo, too many watermarks, negative space, blank page",
    "light": "lowres, bad hands, bad anatomy, artistic error, sepia, white haze, worst quality, very displeasing, jpeg artifacts, "
    "0::ai-generated::",
    "human": "lowres, artistic error, film grain, scan artifacts, worst quality, bad quality, jpeg artifacts, very displeasing, "
    "chromatic aberration, dithering, halftone, screentone, multiple views, logo, too many watermarks, negative space, blank page, "
    "@_@, mismatched pupils, glowing eyes, bad anatomy",
}
_UC_V45_FULL = {
    "heavy": _UC_V5["heavy"],
    "light": "lowres, artistic error, scan artifacts, worst quality, bad quality, jpeg artifacts, multiple views, very displeasing, "
    "too many watermarks, negative space, blank page",
    "human": _UC_V5["human"],
}
_UC_V45_CURATED = {
    "heavy": "blurry, lowres, upscaled, artistic error, film grain, scan artifacts, worst quality, bad quality, jpeg artifacts, "
    "very displeasing, chromatic aberration, halftone, multiple views, logo, too many watermarks, negative space, blank page",
    "light": "blurry, lowres, upscaled, artistic error, scan artifacts, jpeg artifacts, logo, too many watermarks, negative space, "
    "blank page",
    "human": "blurry, lowres, upscaled, artistic error, film grain, scan artifacts, bad anatomy, bad hands, worst quality, bad quality, "
    "jpeg artifacts, very displeasing, chromatic aberration, halftone, multiple views, logo, too many watermarks, @_@, "
    "mismatched pupils, glowing eyes, negative space, blank page",
}
# 反向预设(UC Preset):网页在前端把它拼在反向最前面。Furry Focus 没抄(画不到)
UC_PRESETS: dict[str, dict[str, str]] = {
    V5_CURATED: _UC_V5,
    V5_FULL: _UC_V5,
    V45_FULL: _UC_V45_FULL,
    V45_CURATED: _UC_V45_CURATED,
}
_QUALITY = "very aesthetic, masterpiece, no text"
# 质量词(Quality Tags):网页拼在提示词最后。V4.5 只有 Standard
QUALITY_PRESETS: dict[str, dict[str, str]] = {
    V5_CURATED: {"standard": _QUALITY, "light": "very aesthetic, amazing quality, no text"},
    V5_FULL: {"standard": _QUALITY, "light": "very aesthetic, amazing quality, no text"},
    V45_FULL: {"standard": _QUALITY},
    V45_CURATED: {"standard": f"{_QUALITY}, -0.8::feet::, rating:general"},
}


def uc_preset(model: str, preset: str) -> str:
    """这个模型的反向预设原文;none / 不认识的是空串"""
    return UC_PRESETS.get(model, {}).get(preset, "")


def quality_tags(model: str, preset: str) -> str:
    """这个模型的质量词原文;none 是空串,这个模型没有的(V4.5 没有 Light)用 Standard"""
    if preset == "none":
        return ""
    table = QUALITY_PRESETS.get(model, {"standard": _QUALITY})
    return table.get(preset) or table["standard"]

_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36",
    "Origin": "https://novelai.net",
    "Referer": "https://novelai.net/",
}

# 同一个账号一次只能画一张:进程里排队
_lock = asyncio.Lock()


class NaiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class Reference:
    """角色参考:image 是已经补成规定尺寸的 PNG(reference_canvas);style = 连画风一起参考(网页上的 Style Aware);
    strength = 参考强度(网页上的 Strength,玩家按卡调 0.3–1.0;11-04 用户:低一点画风、衣服不会都被立绘拉过去)"""

    image: bytes
    style: bool = False
    strength: float = 1.0


@dataclass(frozen=True)
class Request:
    prompt: str
    negative: str
    width: int
    height: int
    seed: int
    model: str = V5_CURATED
    steps: int = 23
    scale: float = 7.0
    sampler: str = "k_euler_ancestral"
    chars: tuple[CharPrompt, ...] = field(default_factory=tuple)
    reference: Reference | None = None
    # 噪声调度(只 V4.5 能选);None = 按采样器的默认
    noise_schedule: str | None = None
    # 引导重缩放(Prompt Guidance Rescale,0–1)
    cfg_rescale: float = 0.0
    # Variety+(只 V4.5)
    variety: bool = False
    # 多人时按 CharPrompt 的 x / y 摆位置;False = 让 NovelAI 自己根据提示词摆(AI's Choice)
    use_coords: bool = False


def is_free(width: int, height: int, steps: int) -> bool:
    """Opus 不扣 Anlas 的范围(V5 走免费额度条,V4.5 等旧模型不限)"""
    return width * height <= FREE_PIXELS and steps <= FREE_STEPS


def is_v5(model: str) -> bool:
    return model.startswith("nai-diffusion-5")


def supports_reference(model: str) -> bool:
    """角色参考:V4.5,和 11-24 起的 V5 Full / Curated"""
    return model.startswith("nai-diffusion-4-5") or model in (V5_FULL, V5_CURATED)


REF_CANVASES = ((1024, 1536), (1536, 1024), (1472, 1472))


def _v5_buckets() -> tuple[tuple[int, int], ...]:
    """V5 参考图的 97 个桶(网页前端的表):高从 4096 到 1024 每 64 一档,宽取一兆像素以内最宽的 64 倍数,再横过来一遍"""
    portrait = [(1048576 // (h * 64) * 64, h) for h in range(4096, 1023, -64)]
    return (*portrait, *((h, w) for w, h in reversed(portrait[:-1])))


REF_BUCKETS_V5 = _v5_buckets()


def reference_canvas(data: bytes, model: str = V45_FULL) -> bytes:
    """参考图弄成 NovelAI 收的尺寸,透明的地方垫白(10-09 的做法,立绘多是透明底)。
    V4.5:按长宽比挑 REF_CANVASES 里最接近的,等比缩进去、四周补黑;
    V5:照网页挑长宽比最接近的桶(REF_BUCKETS_V5),等比缩放到盖满、居中裁掉多出来的。没装 OpenCV、图读不出来时抛 NaiError"""
    try:
        import cv2
        import numpy as np
    except ImportError as e:
        raise NaiError(500, "没装 OpenCV,用不了参考图") from e
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise NaiError(400, "参考图读不出来")
    if img.dtype != np.uint8:
        img = (img / 257).astype(np.uint8)
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif img.shape[2] == 4:
        alpha = img[:, :, 3:4].astype(np.float32) / 255
        img = (img[:, :, :3].astype(np.float32) * alpha + 255 * (1 - alpha)).astype(np.uint8)
    h, w = img.shape[:2]
    if is_v5(model):
        cw, ch = min(REF_BUCKETS_V5, key=lambda s: abs(math.log(s[0] / s[1] * h / w)))
        scale = max(cw / w, ch / h)
        nw, nh = max(cw, math.floor(w * scale + 0.5)), max(ch, math.floor(h * scale + 0.5))
        big = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LANCZOS4)
        y, x = (nh - ch) // 2, (nw - cw) // 2
        canvas = np.ascontiguousarray(big[y : y + ch, x : x + cw])
    else:
        cw, ch = min(REF_CANVASES, key=lambda s: abs(math.log(s[0] / s[1] * h / w)))
        scale = min(cw / w, ch / h)
        nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
        small = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
        canvas = np.zeros((ch, cw, 3), np.uint8)
        y, x = (ch - nh) // 2, (cw - nw) // 2
        canvas[y : y + nh, x : x + nw] = small
    ok, buf = cv2.imencode(".png", canvas)
    if not ok:
        raise NaiError(500, "参考图编码失败")
    return buf.tobytes()


def noise_schedule(model: str, sampler: str, chosen: str | None) -> str:
    """V5 固定 karras(网页也是);V4.5 用选的,没选按采样器的默认"""
    if model.startswith("nai-diffusion-5"):
        return "karras"
    return chosen if chosen in NOISE_SCHEDULES else _NOISE_DEFAULT.get(sampler, "karras")


def build_body(r: Request) -> dict:
    """请求体。字段照网页发的(10-09 从用户贴的图里读出来的参数,10-12 对过网页前端代码),V5 / V4.5 共用"""
    v5 = r.model.startswith("nai-diffusion-5")
    coords = r.use_coords and len(r.chars) > 1
    captions = [{"char_caption": c.prompt, "centers": [{"x": c.x, "y": c.y}]} for c in r.chars]
    neg_captions = [{"char_caption": c.negative, "centers": [{"x": c.x, "y": c.y}]} for c in r.chars]
    params = {
        "params_version": 4 if v5 else 3,
        "width": r.width,
        "height": r.height,
        "scale": r.scale,
        "sampler": r.sampler,
        "steps": r.steps,
        "seed": r.seed,
        "n_samples": 1,
        "ucPreset": 3,
        "qualityToggle": False,
        "dynamic_thresholding": False,
        "controlnet_strength": 1,
        "legacy": False,
        "add_original_image": False,
        "cfg_rescale": r.cfg_rescale,
        "noise_schedule": noise_schedule(r.model, r.sampler, r.noise_schedule),
        "legacy_v3_extend": False,
        "uncond_scale": 1,
        "negative_prompt": r.negative,
        "prompt": r.prompt,
        "reference_image_multiple": [],
        "reference_information_extracted_multiple": [],
        "reference_strength_multiple": [],
        "extra_noise_seed": r.seed,
        "use_coords": coords,
        "legacy_uc": False,
        "normalize_reference_strength_multiple": True,
        "prefer_brownian": True,
        "deliberate_euler_ancestral_bug": False,
        "v4_prompt": {"use_coords": coords, "use_order": True, "caption": {"base_caption": r.prompt, "char_captions": captions}},
        "v4_negative_prompt": {"legacy_uc": False, "caption": {"base_caption": r.negative, "char_captions": neg_captions}},
        "characterPrompts": [
            {"prompt": c.prompt, "uc": c.negative, "center": {"x": c.x, "y": c.y}, "enabled": True} for c in r.chars
        ],
    }
    if r.variety and not v5:
        params["skip_cfg_above_sigma"] = round(VARIETY_SIGMA * math.sqrt(r.width * r.height / _BASE_PIXELS), 4)
    if r.reference is not None and supports_reference(r.model):
        # 字段和数值照 10-09 实测的(信息量 1;强度默认 1,玩家可调);只参考人时 base_caption 写 character。
        # V5 的 character&style 默认连衣服一起照搬(网页的「Prefer same outfit」),换成 _anyoutfit 让衣服照提示词;
        # V5 没有还原度,secondary 照网页发 0
        style = ("character&style_anyoutfit" if v5 else "character&style") if r.reference.style else "character"
        params.update(
            director_reference_images=[base64.b64encode(r.reference.image).decode()],
            director_reference_descriptions=[
                {
                    "caption": {"base_caption": style, "char_captions": []},
                    "legacy_uc": False,
                }
            ],
            director_reference_information_extracted=[1.0],
            director_reference_strength_values=[r.reference.strength],
            director_reference_secondary_strength_values=[0.0],
        )
    return {"input": r.prompt, "model": r.model, "action": "generate", "parameters": params}


def _explain(status: int, text: str, host: str = HOST) -> str:
    low = text.lower()
    if host != HOST:
        # 中转站:官方那几句(Anlas、Cloudflare、一个号一次一张)不一定对,原样给原文
        if status in (401, 403):
            return f"中转站说 key 不对或没权限({status}):{text[:200]}"
        return f"中转站回了 {status}:{text[:200]}"
    if status == 401:
        return "NovelAI token 无效或过期了,到插件页重新填"
    if status == 402:
        return "NovelAI 的 Anlas 不够了(V5 免费额度用完、或者尺寸 / 步数超出免费范围时要扣 Anlas)"
    if status == 403 and "1010" in low:
        return "被 NovelAI 的 Cloudflare 拦了(403 / 1010)"
    if status == 429:
        return "NovelAI 同一个账号一次只能画一张,前一张还没画完"
    return f"NovelAI 回了 {status}:{text[:200]}"


IMAGE_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"RIFF")


def unzip_png(raw: bytes) -> bytes:
    """官方回的是压缩包,里面一张 PNG;有的中转站直接回图片(PNG / JPEG / WebP),原样用"""
    if raw.startswith(IMAGE_MAGIC) and not (raw.startswith(b"RIFF") and raw[8:12] != b"WEBP"):
        return raw
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".png") and not n.startswith("__MACOSX"))
            return z.read(name)
    except (zipfile.BadZipFile, StopIteration) as e:
        raise NaiError(502, "回的不是图片,也不是图片压缩包") from e


async def _send(
    method: str, path: str, token: str, body: dict | None = None, timeout: float = 120.0, host: str = HOST
) -> httpx.Response:
    async with make_http_client() as client:
        try:
            return await client.request(
                method, host + path, json=body, headers={**_HEADERS, "Authorization": f"Bearer {token}"}, timeout=timeout
            )
        except httpx.TimeoutException as e:
            raise NaiError(504, "NovelAI 超时没回" if host == HOST else f"{host} 超时没回") from e
        except httpx.HTTPError as e:
            raise NaiError(503, f"连不上 NovelAI:{e}" if host == HOST else f"连不上 {host}:{e}") from e


async def generate(
    token: str,
    body: dict,
    tries: int = 3,
    wait: float = 2.0,
    host: str = HOST,
    on_start: Callable[[], None] | None = None,
) -> bytes:
    """画一张,返回 PNG。排队:同一时间只发一个;轮到这一张时调 on_start(算排队用时)"""
    async with _lock:
        if on_start is not None:
            on_start()
        for i in range(tries):
            r = await _send("POST", "/ai/generate-image", token, body, host=host)
            if r.status_code == 200:
                return unzip_png(r.content)
            if r.status_code in RETRY_CODES and i < tries - 1:
                await asyncio.sleep(wait)
                continue
            raise NaiError(r.status_code, _explain(r.status_code, r.text, host))
    raise NaiError(502, "NovelAI 没画出来")  # 走不到这里


async def account(token: str, host: str = HOST) -> dict:
    """账户:等级(3 = Opus)、Anlas、V5 免费额度还剩百分之几、下一个百分点还要几秒"""
    r = await _send("GET", "/user/subscription", token, timeout=20.0, host=host)
    if r.status_code != 200:
        raise NaiError(r.status_code, _explain(r.status_code, r.text, host))
    s = r.json()
    steps = s.get("trainingStepsLeft") or {}
    usage = s.get("usage") or {}
    return {
        "tier": s.get("tier"),
        "active": bool(s.get("active")),
        "anlas": int(steps.get("fixedTrainingStepsLeft") or 0) + int(steps.get("purchasedTrainingSteps") or 0),
        "v5_percent": usage.get("percent"),
        "v5_next_percent_s": usage.get("timeUntilNextPercent"),
    }
