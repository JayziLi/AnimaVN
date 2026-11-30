"""照角色包 / 单包的清单在库里建新行(导入时用)。不提交:调用方在一个事务里提交,出错整体回滚。

    created = restore_bundle(db, folder, manifest, with_preset=True)
    created = restore_pack(db, folder, pack)

- 全部换新编号:包、包里的每一行、卡、角色位、状态组、配对表;包内包间的引用(默认曲、封面曲、差分的构图、认词记录的那一项、
  配对表的 target 和格子)按 key 换掉,指不到的写 null(配对表的格子、认词记录指不到就不建)。
- 重复导入一律另存一份:包、声音、预设重名时名字后面接「 2」「 3」;卡名原样保留(照酒馆,{{char}} 读它)。
- 卡里的小记号 extensions.animavn 不存进库。
- 绑定走 app/bindings.py(旧表照样写一份);状态组、按卡设置(只收 plugin.*)、认词记录、配对表、预设和它的绑定
  (app_settings 的 preset.bindings)都建上。内置名单(builtin)的认词记录只补库里还没有的词,不改你自己的。
- 声音(第 4 步):参考音频和模型原样放进文件仓库(按指纹,存成带扩展名的文件;wav 不转码)。挂到哪个语音服务:
  给了 connection_id 就用它(同引擎,或者 voice_fits 说挂得上:GSV 的声音挂到 Fish / IndexTTS 只用参考音频,模型留着以后能改挂),
  不然用第一个同引擎的;一个都没有就新建「本机 GPT-SoVITS」(127.0.0.1:9880;IndexTTS 是 9890)。路径一律空着、只记指纹(files_at = pending),念的时候 app/tts/delivery.py 再决定用仓库路径还是送到语音机:
  导入时不靠地址判断同机,SSH 隧道的 127.0.0.1 其实在别的电脑上。
  语音的配对表(名单是立绘包或内置名单、target 是声音、格子是情绪行)一起建。
- 返回 Created:建了什么(撤销用,app/importer/jobs.py)和一句一句的报告。
- 包可能被人手改过、或者是别的工具做的,清单里的东西不全信:立绘 / 背景 / 曲子 / CG 的类型按文件头重新认(认不出的
  文件不放进仓库,这一行当没有文件);素材行的字段按列的类型和上传接口的规矩洗一遍(洗完撞名的往后加编号);场景包里种类不认识的行不建。报告里写一句。
"""

from __future__ import annotations

import base64
import copy
import math
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import Boolean, Float, Integer, String, select
from sqlalchemy.orm import Session

from app import bindings
from app.api.scenes import sniff_audio_mime
from app.assets.common import sniff_image_mime, unique_pack_name
from app.bundle.collect import BUILTIN, IMAGEGEN_KEY, PACK_PREFIX, PLUGIN_PREFIX, PRESET_BINDINGS, PRESET_FIELDS, voice_detail
from app.bundle.read import BundleError, Manifest, check_refs, safe_path
from app.config import settings
from app.contracts import LABEL_FORBIDDEN, LABEL_MAX
from app.importer.cards import normalize
from app.models import (
    AppSetting,
    AssetBinding,
    CardPref,
    CardRole,
    CardState,
    CardStateGroup,
    CgAsset,
    CgPack,
    PackSprite,
    Pairing,
    PairingRow,
    PromptPreset,
    SceneAsset,
    ScenePack,
    SpritePack,
    SpritePackLayout,
    TavernCard,
    TtsConnection,
    VoiceEmotion,
    VoiceProfile,
    WordRecord,
)
from app.schemas import SpriteEffect
from app.storage import refs
from app.storage.blobs import mime_for_name, store
from app.tts.http import is_local  # noqa: F401  classify.py 从这里用

PACK_MODELS = {
    "sprite": (SpritePack, PackSprite, refs.SPRITE, "sprite_packs", "立绘包"),
    "scene": (ScenePack, SceneAsset, refs.SCENE_ASSET, "scene_packs", "场景包"),
    "cg": (CgPack, CgAsset, refs.CG_ASSET, "cg_packs", "CG 包"),
}
# 行里不从清单抄的列
_NEVER = {"id", "pack_id", "created_at", "updated_at"}
# 库里一个语音服务都没有时新建的那个(引擎 → 名字、地址;GSV api_v2 默认 9880,我们的 IndexTTS 小服务 9890)
DEFAULT_CONNECTIONS = {
    "gpt_sovits": ("本机 GPT-SoVITS", "http://127.0.0.1:9880"),
    "indextts": ("本机 IndexTTS", "http://127.0.0.1:9890"),
    "fish": ("Fish Audio", "https://api.fish.audio"),
    "minimax": ("MiniMax", "https://api.minimaxi.com"),
    "openai": ("中转站", ""),
}
# 场景包素材的种类(同 schemas.SceneKind)。别的种类建出来,场景包的素材列表一读就 500
SCENE_KINDS = ("bg", "bgm", "cg")
# 名字里不许有的字符(同 app/assets/common.py 的 clean_label:名字会塞进 <sprite:{表情}>、【{表情}】这类标签,
# 带括号解析器就分不清标签在哪结束);名字洗完是空的时候用的
_LABEL_BAD = re.compile("[" + re.escape(LABEL_FORBIDDEN) + "]")
_DEFAULT_LABEL = {"sprite": "表情", "bg": "背景", "bgm": "曲子", "cg": "CG"}
_INT_RANGE = range(-(2**63), 2**63)  # SQLite 整数列放得下的


def default_connection(db: Session, engine: str) -> TtsConnection | None:
    """这个引擎默认挂的语音服务:第一个同引擎的连接"""
    return db.scalars(select(TtsConnection).where(TtsConnection.api_type == engine).order_by(TtsConnection.created_at)).first()


def voice_engine(pack: dict) -> str:
    engine = (pack.get("pack") or {}).get("engine")
    return engine if engine in DEFAULT_CONNECTIONS else "gpt_sovits"


def voice_counts(pack: dict) -> tuple[int, int, int]:
    """包里一个声音:(参考段数, 模型个数, 没带来的文件数),和导出面板的算法一样(同一个文件算一个)"""
    head = pack.get("pack") or {}
    items = [i for i in pack.get("items") or [] if isinstance(i, dict)]
    engine = voice_engine(pack)
    refs_seen: set[str] = set()
    # 没带来的参考:同一个原文件名算一个(老包没有 ref_name 时一行算一个)
    lost: set[str] = set()
    for i in items:
        if i.get("file"):
            refs_seen.add(i["file"])
        elif engine in ("gpt_sovits", "fish"):
            lost.add(str(i.get("ref_name") or f"row:{i.get('key')}"))
        refs_seen.update(a for a in i.get("aux") or [] if isinstance(a, str))
    missing = len(lost)
    if head.get("speaker_ref"):
        refs_seen.add(head["speaker_ref"])
    elif engine == "indextts":
        missing += 1
    models = head.get("models") or {}
    n_models = sum(1 for k in ("gpt", "sovits") if isinstance(models.get(k), dict))
    missing += sum(1 for k in ("gpt", "sovits") if isinstance(models.get(k), dict) and not models[k].get("file"))
    n_refs = len(refs_seen) + len(lost)
    return n_refs, n_models, missing


NO_MODEL = "没有模型"
RELAY_ONLY = "用不上:只认音色名"
# 只有音色名、没有参考音频的两种连接
NAME_ONLY = ("openai", "minimax")
# 有模型的声音挂到不用模型的连接 / 本来就只有参考音频时,给玩家看的灰字
CLONE_NOTES = {"fish": "只用参考音频克隆,没那么像", "indextts": "只用参考音频"}
REF_NOTES = {"fish": "用参考音频克隆", "indextts": "用参考音频"}


def voice_fits(pack: dict, target: str) -> tuple[bool, str]:
    """包里这个声音能不能挂到 target 类型的连接:(能不能, 说明)。能挂时说明是灰字,不能挂时是原因"""
    engine = voice_engine(pack)
    if target == engine:
        return True, ""
    if target in NAME_ONLY:
        return False, RELAY_ONLY
    if engine in NAME_ONLY:
        return False, f"{DEFAULT_CONNECTIONS[engine][0]}音色没有参考音频"
    head = pack.get("pack") or {}
    models = head.get("models") if isinstance(head.get("models"), dict) else {}
    if target == "gpt_sovits":
        ok = all(isinstance(models.get(k), dict) and models[k].get("file") for k in ("gpt", "sovits"))
        return ok, "" if ok else NO_MODEL
    items = [i for i in pack.get("items") or [] if isinstance(i, dict)]
    # Fish 每次都要参考和它的原文;IndexTTS 有一段音色参考就够
    has_ref = any(i.get("file") and (target == "indextts" or i.get("prompt_text")) for i in items)
    if not has_ref and not (target == "indextts" and head.get("speaker_ref")):
        return False, "没有参考音频"
    return True, CLONE_NOTES[target] if models else REF_NOTES[target]


def voice_pack_detail(pack: dict) -> str:
    n_refs, n_models, _ = voice_counts(pack)
    return voice_detail(n_refs, n_models)


@dataclass
class Created:
    cards: list[str] = field(default_factory=list)
    sprite_packs: list[str] = field(default_factory=list)
    scene_packs: list[str] = field(default_factory=list)
    cg_packs: list[str] = field(default_factory=list)
    voices: list[str] = field(default_factory=list)
    tts_connections: list[str] = field(default_factory=list)  # 库里没有语音服务时新建的那个
    presets: list[str] = field(default_factory=list)
    state_groups: list[str] = field(default_factory=list)
    word_records: list[int] = field(default_factory=list)  # 补进内置名单的(立绘包的跟着包删)
    settings: list[str] = field(default_factory=list)  # 这次新建的 app_settings 键(原来没有 preset.bindings 时)
    main_card: str | None = None
    lines: list[str] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)  # 绑上了哪几样:sprite / bg / bgm / cg

    def as_dict(self) -> dict:
        """记进 ImportJob.created 的那些"""
        return {
            "cards": list(self.cards),
            "sprite_packs": list(self.sprite_packs),
            "scene_packs": list(self.scene_packs),
            "cg_packs": list(self.cg_packs),
            "voices": list(self.voices),
            "tts_connections": list(self.tts_connections),
            "presets": list(self.presets),
            "state_groups": list(self.state_groups),
            "word_records": list(self.word_records),
            "settings": list(self.settings),
        }


def _new_id() -> str:
    return uuid.uuid4().hex


def _columns(model, data: dict, skip: set[str]) -> dict:
    """清单里这一行的值,只取模型有的列(以后的版本多写的字段不管)"""
    cols = {c.key for c in model.__table__.columns}
    return {k: copy.deepcopy(v) for k, v in data.items() if k in cols and k not in _NEVER and k not in skip}


def _typed(model, values: dict) -> dict:
    """_columns 抄来的值按列的类型筛一遍(手改的包、别的工具做的包会写歪):文字列要文字、整数列要整数、
    开关列要真假、小数列要数字。不对的去掉,用列的默认值 —— 不然有的建行时就报错(整个导入失败),
    有的存进去以后,列表接口一读就 500。JSON 列由 _clean_item 洗"""
    cols = model.__table__.columns
    out = {}
    for k, v in values.items():
        t = cols[k].type
        if v is None:
            ok = cols[k].nullable
        elif isinstance(t, Boolean):
            ok = isinstance(v, bool)
        elif isinstance(t, Integer):
            ok = isinstance(v, int) and not isinstance(v, bool) and v in _INT_RANGE
        elif isinstance(t, Float):
            v = _as_float(v)
            ok = v is not None
        elif isinstance(t, String):
            ok = isinstance(v, str)
        else:
            ok = True
        if ok:
            out[k] = v
    return out


def _as_float(v) -> float | None:
    """小数列的值换成小数。不是数字、无穷大 / NaN 是 None;JSON 里能写几百位的整数,换成小数会 OverflowError
    (没人接住,整个导入接口就 500),也当 None。整数也换成小数存:太大的整数 SQLite 的整数放不下"""
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _label(raw, fallback: str) -> str:
    """AI 要点名的名字:去掉不许有的括号、去空白,截到 LABEL_MAX(同上传接口 clean_label 的规矩,只是不报错)"""
    name = _LABEL_BAD.sub("", raw).strip()[:LABEL_MAX].strip() if isinstance(raw, str) else ""
    return name or fallback


def _effect(raw) -> dict | None:
    """立绘特效:每一样都得是 SpriteEffect 收的(前端清单里的 id,有长度上限),不收的那一样当没设;
    被去掉以后一样都没剩就是 null(同改立绘接口:全空存 null)。原样合格的不动"""
    if not isinstance(raw, dict):
        return None
    out = dict(raw)
    for name in SpriteEffect.model_fields:
        try:
            SpriteEffect.model_validate({name: raw.get(name)})
        except ValidationError:
            out[name] = None
    if out != raw and not any(out.get(n) for n in SpriteEffect.model_fields):
        return None
    return out


def _clean_item(kind: str, values: dict) -> dict:
    """素材行的名字和几个 JSON 列照上传接口的规矩洗一遍(类型 _typed 已经筛过)。kind:sprite 或场景素材 / CG 的种类。
    出接口时 SpriteOut / SceneAssetOut 要 aliases、forms 是文字列表,face_scan 是对象,effect 合 SpriteEffect,
    不合的存进去,这个包的列表就一直 500"""
    out = dict(values)
    out["label"] = _label(values.get("label"), _DEFAULT_LABEL.get(kind, "素材"))
    if "aliases" in values:
        seen, aliases = {out["label"].casefold()}, []
        for a in values["aliases"] if isinstance(values["aliases"], list) else []:
            name = _label(a, "")
            if name and name.casefold() not in seen:
                seen.add(name.casefold())
                aliases.append(name)
        out["aliases"] = aliases
    if "forms" in values:
        out["forms"] = [f for f in values["forms"] if isinstance(f, str)] if isinstance(values["forms"], list) else []
    if "face_scan" in values and not isinstance(values["face_scan"], dict):
        out["face_scan"] = None
    if "effect" in values:
        out["effect"] = _effect(values["effect"])
    return out


def _free_label(name: str, taken: set[str]) -> str:
    """X、X 2、X 3…(不分大小写,同 _unique_name);加了编号也截在 LABEL_MAX 以内,不然这一行在改立绘接口里一保存就说名字太长"""
    cand, n = name, 2
    while cand.casefold() in taken:
        suffix = f" {n}"
        cand, n = name[: LABEL_MAX - len(suffix)].rstrip() + suffix, n + 1
    return cand


def _claim_names(values: dict, taken: set[str]) -> dict:
    """同一组素材里名字 / 别名不能撞(同上传接口的 _check_unique:撞了 AI 点名就不知道该换哪张图)。
    _clean_item 洗完会洗出撞名的(几行名字都不是文字、都成了默认名;去掉括号、截到 40 个字以后一样)。
    名字撞了往后加「 2」「 3」,别名撞了丢掉;这一行用掉的记进 taken(casefold)"""
    out = dict(values)
    out["label"] = _free_label(values["label"], taken)
    taken.add(out["label"].casefold())
    if "aliases" in values:
        out["aliases"] = [a for a in values["aliases"] if a.casefold() not in taken]
        taken.update(a.casefold() for a in out["aliases"])
    return out


def _usable(pack_kind: str, item: dict) -> bool:
    """这一行建不建:场景包里种类不认识的不建(见 SCENE_KINDS)"""
    return pack_kind != "scene" or item.get("kind") in SCENE_KINDS


def pack_detail(kind: str, pack: dict) -> str:
    """「14 张」「16 张背景、7 首 BGM」「6 张 CG、12 张差分」(同 collect.py 给导出面板的)"""
    items = [i for i in pack.get("items") or [] if isinstance(i, dict)]
    if kind == "voice":
        return voice_pack_detail(pack)
    if kind == "sprite":
        return f"{len(items)} 张"
    if kind == "scene":
        bg = sum(1 for i in items if i.get("kind") == "bg")
        bgm = sum(1 for i in items if i.get("kind") == "bgm")
        cg = sum(1 for i in items if i.get("kind") == "cg" and not i.get("parent_id"))
        parts = (f"{bg} 张背景" if bg else "", f"{bgm} 首 BGM" if bgm else "", f"{cg} 张 CG" if cg else "")
        return "、".join(x for x in parts if x) or "空的"
    comps = sum(1 for i in items if not i.get("parent_id"))
    return f"{comps} 张 CG" + (f"、{len(items) - comps} 张差分" if len(items) > comps else "")


def follows(data: dict, packs: list[dict]) -> list[str]:
    """跟着走的东西(导入确认里那一行;同 collect.summary 的 follows)"""
    out = []
    if data.get("word_records"):
        out.append(f"认词记录 {len(data['word_records'])} 条")
    if data.get("pairings"):
        out.append(f"配对表 {len(data['pairings'])} 张")
    sprites = [p for p in packs if p.get("kind") == "sprite"]
    if any(p.get("layouts") or any(isinstance(i, dict) and i.get("effect") for i in p.get("items") or []) for p in sprites):
        out.append("立绘位置和特效")
    if data.get("card_prefs"):
        out.append(f"按卡的插件设置 {len(data['card_prefs'])} 项")
    return out


class _Files:
    """把包里的文件放进文件仓库;同一个文件只读一次(开关 storage_files 开着时库里只记指纹)"""

    def __init__(self, db: Session, folder: Path) -> None:
        self.db, self.folder = db, Path(folder)
        self._sha: dict[str, str] = {}
        self._mime: dict[str, str] = {}
        self._sniffed: dict[tuple, str | None] = {}  # (文件, 认类型的函数) → 认出来的类型

    def read(self, rel: str) -> bytes:
        return safe_path(self.folder, rel).read_bytes()

    def put(self, ref: refs.BlobRef, row, rel: str | None, declared, sniff) -> bool:
        """放这一行的文件。类型按文件头重新认(sniff),清单里写的(declared)只用来看有没有文件:
        别人改过的包能把带脚本的 SVG / 网页写成「图片」,照它记类型,出文件的接口就会当网页发给浏览器,
        在本站地址下跑脚本(上传、文件夹导入都认文件头,这里一样)。认不出的不放进仓库,这一行当没有文件
        (类型置空,接口回「还没有图」),返回 False"""
        if not rel or not declared:
            return True
        key = (rel, sniff)
        cached = settings.storage_files and key in self._sniffed
        data = None if cached else self.read(rel)
        mime = self._sniffed[key] if cached else sniff(data)
        self._sniffed[key] = mime
        # 这一行的类型列是 _columns 从清单抄来的,一定要盖掉
        setattr(row, ref.mime, mime)
        if mime is None:
            return False
        if cached:
            setattr(row, ref.sha, self._sha[rel])
            setattr(row, ref.data, None)
        else:
            refs.save(ref, row, data, mime, self.db)
            self._sha[rel] = getattr(row, ref.sha)
        return True

    def put_file(self, rel: str | None) -> tuple[str, str] | None:
        """声音的文件(参考音频、模型):原样放进仓库(大文件按块拷;wav 不转码),返回 (指纹, 类型)"""
        if not rel:
            return None
        if rel not in self._sha:
            mime = mime_for_name(rel)
            self._sha[rel] = store().put_path(safe_path(self.folder, rel), mime, self.db)
            self._mime[rel] = mime
        return self._sha[rel], self._mime[rel]


def sha_in_name(ref) -> str | None:
    """包里文件名 assets/<指纹>.<扩展名> 的指纹(预览时不拷文件,靠它比)"""
    return Path(ref).stem if isinstance(ref, str) and ref else None


def find_twin(db: Session, engine: str, pack: dict, sha) -> VoiceProfile | None:
    """库里有没有文件完全一样的声音:模型、音色参考、每行主参考和辅助参考都对得上。缺文件的包不算。
    sha(包内路径) → 指纹"""
    head = pack["pack"]
    models = head.get("models") if isinstance(head.get("models"), dict) else {}
    gpt = sha((models.get("gpt") or {}).get("file"))
    sovits = sha((models.get("sovits") or {}).get("file"))
    speaker = sha(head.get("speaker_ref"))
    items = [i for i in pack.get("items") or [] if isinstance(i, dict)]
    rows = []
    for i in items:
        aux = [sha(a) for a in i.get("aux") or [] if isinstance(a, str)]
        if any(a is None for a in aux):
            return None
        rows.append((sha(i.get("file")), tuple(sorted(aux))))
    if not items or any(r[0] is None for r in rows):
        return None
    if engine == "gpt_sovits" and not (gpt and sovits):
        return None
    want = sorted(rows)
    for p in db.scalars(
        select(VoiceProfile).where(VoiceProfile.gpt_sha == gpt, VoiceProfile.sovits_sha == sovits, VoiceProfile.speaker_sha == speaker)
    ):
        conn = db.get(TtsConnection, p.connection_id)
        if conn is None or conn.api_type != engine:
            continue
        mine = db.scalars(select(VoiceEmotion).where(VoiceEmotion.profile_id == p.id)).all()
        have = sorted((e.ref_sha or "", tuple(sorted(x for x in e.aux_shas or [] if x))) for e in mine)
        if have == want:
            return p
    return None


def _unique_name(name: str, taken: set[str]) -> str:
    """X、X 2、X 3…(不分大小写);不往 taken 里记"""
    base = name.strip()
    cand, n = base, 2
    while cand.casefold() in taken:
        cand, n = f"{base} {n}", n + 1
    return cand


class _Restorer:
    def __init__(self, db: Session, folder: Path, connection_id: str | None = None) -> None:
        self.db = db
        self.connection_id = connection_id
        self._conns: dict[str, TtsConnection] = {}
        self.files = _Files(db, folder)
        self.created = Created()
        self.items: dict[str, str] = {}  # 素材 key → 新编号(所有包一起)
        self.packs: dict[str, str] = {}  # 包 key → 新编号
        self.pack_kind: dict[str, str] = {}
        self.cards: dict[str, str] = {}  # 卡 key → 新编号

    # ── 包 ──

    def plan_items(self, packs: list[dict]) -> None:
        """先给所有包的所有行分好新编号:背景的默认曲可以指着另一个包里的曲子"""
        for pack in packs:
            self.packs[pack["key"]] = _new_id()
            self.pack_kind[pack["key"]] = pack["kind"]
            for item in pack.get("items") or []:
                if _usable(pack["kind"], item):  # 不建的行不分编号:指着它的引用照「指不到」写 null
                    self.items[item["key"]] = _new_id()

    def _ref(self, key) -> str | None:
        return self.items.get(key) if isinstance(key, str) else None

    # ── 声音 ──

    def connection(self, engine: str) -> TtsConnection:
        """这个引擎的声音挂到哪个语音服务(见文件头)"""
        if engine in self._conns:
            return self._conns[engine]
        db = self.db
        conn = None
        if self.connection_id:
            chosen = db.get(TtsConnection, self.connection_id)
            if chosen is None:
                raise BundleError("选的语音服务不在了")
            if chosen.api_type == engine:
                conn = chosen
        conn = conn or default_connection(db, engine)
        if conn is None:
            name, url = DEFAULT_CONNECTIONS[engine]
            conn = TtsConnection(id=_new_id(), name=name, api_type=engine, base_url=url)
            if engine == "indextts":
                conn.options = {"emo_alpha": 1.0}
            db.add(conn)
            db.flush()
            self.created.tts_connections.append(conn.id)
            self.created.lines.append(f"新建语音服务「{name}」({url})")
        self._conns[engine] = conn
        return conn

    def chosen_other_engine(self, pack: dict, engine: str) -> TtsConnection | None:
        """玩家选了别的类型的连接、这个声音也挂得上:返回那条;其余情况 None(走 connection)"""
        if not self.connection_id:
            return None
        chosen = self.db.get(TtsConnection, self.connection_id)
        if chosen is None or chosen.api_type == engine or not voice_fits(pack, chosen.api_type)[0]:
            return None
        return chosen

    def same_voice(self, engine: str, pack: dict) -> VoiceProfile | None:
        def sha(ref) -> str | None:
            got = self.files.put_file(ref if isinstance(ref, str) else None)
            return got[0] if got else None

        return find_twin(self.db, engine, pack, sha)

    def voice(self, pack: dict) -> str:
        db = self.db
        head = pack["pack"]
        engine = voice_engine(pack)
        other = self.chosen_other_engine(pack, engine)
        target = other.api_type if other is not None else engine
        twin = self.same_voice(target, pack)
        if twin is not None:
            # 绑定和配对表靠 packs / items 换编号:都指到已有那条
            self.packs[pack["key"]] = twin.id
            by_ref = {e.ref_sha: e.id for e in db.scalars(select(VoiceEmotion).where(VoiceEmotion.profile_id == twin.id))}
            for item in pack.get("items") or []:
                got = self.files.put_file(item.get("file"))
                if got and got[0] in by_ref:
                    self.items[item["key"]] = by_ref[got[0]]
            self.created.lines.append(f"声音「{twin.name}」已经有了,用现有的那条")
            return twin.id
        conn = other if other is not None else self.connection(engine)
        blobs = store()
        vid = self.packs[pack["key"]]
        taken = {n.casefold() for n in db.scalars(select(VoiceProfile.name)).all()}
        profile = VoiceProfile(
            id=vid,
            name=_unique_name(str(head.get("name") or "声音")[:80] or "声音", taken),
            aliases=[a for a in head.get("aliases") or [] if isinstance(a, str)],
            connection_id=conn.id,
            text_lang=str(head.get("text_lang") or "zh")[:12],
            speed=float(head["speed"]) if isinstance(head.get("speed"), (int, float)) else 1.0,
            params=copy.deepcopy(head["params"]) if isinstance(head.get("params"), dict) else {},
            source=str(head.get("source") or ""),
            license=str(head.get("license") or ""),
            files_at="pending",
        )
        models = head.get("models") if isinstance(head.get("models"), dict) else {}
        for kind in ("gpt", "sovits"):
            m = models.get(kind)
            if not isinstance(m, dict):
                continue
            got = self.files.put_file(m.get("file"))
            setattr(profile, f"{kind}_name", str(m.get("name") or "")[:255])
            size = m.get("size") if isinstance(m.get("size"), int) else None
            if got:
                setattr(profile, f"{kind}_sha", got[0])
                size = blobs.path(*got).stat().st_size
            setattr(profile, f"{kind}_size", size)
        speaker = self.files.put_file(head.get("speaker_ref"))
        if speaker is None and target == "indextts":
            # 别的引擎的声音挂到 IndexTTS:拿第一段参考当音色
            first = next((i for i in sorted(pack.get("items") or [], key=lambda i: i.get("sort") or 0) if i.get("file")), None)
            speaker = self.files.put_file(first.get("file")) if first else None
        if speaker:
            profile.speaker_sha = speaker[0]
        db.add(profile)
        db.flush()
        for item in pack.get("items") or []:
            got = self.files.put_file(item.get("file"))
            aux = [g for a in item.get("aux") or [] if isinstance(a, str) and (g := self.files.put_file(a))]
            vector = item.get("emo_vector")
            db.add(
                VoiceEmotion(
                    id=self.items[item["key"]],
                    profile_id=vid,
                    label=str(item.get("label") or "默认")[:80],
                    aliases=[a for a in item.get("aliases") or [] if isinstance(a, str)],
                    prompt_text=str(item.get("prompt_text") or ""),
                    sort=int(item["sort"]) if isinstance(item.get("sort"), int) else 0,
                    emo_vector=list(vector) if isinstance(vector, list) else None,
                    ref_sha=got[0] if got else None,
                    aux_shas=[g[0] for g in aux],
                )
            )
        db.flush()
        self.created.voices.append(vid)
        _, _, missing = voice_counts(pack)
        line = f"新建声音「{profile.name}」({voice_pack_detail(pack)})→ 语音服务「{conn.name}」"
        if missing:
            line += f";{missing} 个文件包里没带(导出时语音机连不上),这个声音缺文件"
        self.created.lines.append(line)
        return vid

    def pack(self, pack: dict) -> str:
        db = self.db
        kind = pack["kind"]
        if kind == "voice":
            return self.voice(pack)
        pack_model, row_model, ref, created_key, noun = PACK_MODELS[kind]
        pid = self.packs[pack["key"]]
        own = {i["key"] for i in pack.get("items") or []}
        head = pack["pack"]
        row = pack_model(id=pid, **_typed(pack_model, _columns(pack_model, head, {"name", "title_bgm_id", "source_scene_pack_id"})))
        row.name = unique_pack_name(db, pack_model, str(head.get("name") or noun))
        if kind == "scene":
            title = head.get("title_bgm_id")
            row.title_bgm_id = self._ref(title) if title in own else None
        db.add(row)
        db.flush()
        unknown = unreadable = fixed = 0
        # (种类, 挂在哪张 CG 下) → 这一组已经用掉的名字和别名。分组同上传接口的 _check_unique:
        # 立绘整包一组;场景包按种类分(背景、曲子可以同名),差分只和同一张 CG 的差分比
        taken: dict[tuple, set[str]] = {}
        for item in pack.get("items") or []:
            if not _usable(kind, item):
                unknown += 1
                continue
            raw = _columns(row_model, item, {ref.data, ref.sha, "bgm_id", "parent_id", "file"})
            # 先看是不是文字再查 own:手改的包能把它写成列表,直接 in 一个集合会抛 TypeError
            parent = item.get("parent_id") if hasattr(row_model, "parent_id") else None
            parent_id = self._ref(parent) if isinstance(parent, str) and parent in own else None
            values = _clean_item(item["kind"] if kind == "scene" else kind, _typed(row_model, raw))
            values = _claim_names(values, taken.setdefault((values.get("kind"), parent_id), set()))
            fixed += values != raw
            new = row_model(id=self.items[item["key"]], pack_id=pid, **values)
            if hasattr(row_model, "bgm_id"):
                new.bgm_id = self._ref(item.get("bgm_id"))
            if hasattr(row_model, "parent_id"):
                new.parent_id = parent_id
            sniff = sniff_audio_mime if kind == "scene" and new.kind == "bgm" else sniff_image_mime
            unreadable += not self.files.put(ref, new, item.get("file"), item.get("mime"), sniff)
            db.add(new)
        if kind == "sprite":
            for layout in (pack.get("layouts") or [])[:1]:
                db.add(SpritePackLayout(pack_id=pid, **_typed(SpritePackLayout, _columns(SpritePackLayout, layout, {"pack_id"}))))
        db.flush()
        getattr(self.created, created_key).append(pid)
        line = f"新建{noun}「{row.name}」({pack_detail(kind, pack)})"
        if unreadable:
            line += f";{unreadable} 个文件认不出格式(只收 PNG / JPEG / WebP / GIF 图片和常见音频),没导进来"
        if unknown:
            line += f";{unknown} 条素材的种类不认识(只认背景 / BGM / CG),没导进来"
        if fixed:
            line += f";{fixed} 条素材有字段不对(名字带括号或重名、特效写歪这类),已经改正"
        self.created.lines.append(line)
        return pid

    # ── 认词记录、配对表 ──

    def word_records(self, records: list) -> int:
        db = self.db
        n = 0
        seen: set[tuple[str, str]] = set()
        for rec in records or []:
            if not isinstance(rec, dict) or not isinstance(rec.get("word"), str) or not isinstance(rec.get("item"), str):
                continue
            src = rec.get("list")
            if src == BUILTIN:
                list_ref, item = BUILTIN, rec["item"]
                exists = db.scalar(select(WordRecord.id).where(WordRecord.list_ref == BUILTIN, WordRecord.word == rec["word"]))
                if exists is not None:
                    continue
            elif isinstance(src, str) and src.startswith(PACK_PREFIX) and self.pack_kind.get(src[len(PACK_PREFIX) :]) == "sprite":
                list_ref, item = PACK_PREFIX + self.packs[src[len(PACK_PREFIX) :]], self.items.get(rec["item"])
                if item is None:
                    continue
            else:
                continue
            if (list_ref, rec["word"]) in seen:
                continue
            seen.add((list_ref, rec["word"]))
            row = WordRecord(
                list_ref=list_ref,
                word=rec["word"],
                item=item,
                source=str(rec.get("source") or "migrated"),
                guessed=bool(rec.get("guessed")),
                unstable=bool(rec.get("unstable")),
                score=rec.get("score") if isinstance(rec.get("score"), (int, float)) else None,
            )
            db.add(row)
            if list_ref == BUILTIN:
                db.flush()
                self.created.word_records.append(row.id)
            n += 1
        db.flush()
        return n

    def voice_pairing(self, p: dict, seen: set[tuple]) -> bool:
        """语音的配对表:名单是立绘包(换新编号)或内置名单(照旧),target 是声音,格子的值是这个声音的情绪行"""
        db = self.db
        target_key = p.get("target")
        if self.pack_kind.get(target_key) != "voice":
            return False
        src = p.get("list")
        if src == BUILTIN:
            list_ref = BUILTIN
        elif isinstance(src, str) and src.startswith(PACK_PREFIX) and self.pack_kind.get(src[len(PACK_PREFIX) :]) == "sprite":
            list_ref = PACK_PREFIX + self.packs[src[len(PACK_PREFIX) :]]
        else:
            return False
        card = self.cards.get(p["card"]) if p.get("card") else ""
        if card is None:
            return False
        target = self.packs[target_key]
        scope = ("voice", list_ref, target, card)
        if scope in seen:
            return False
        seen.add(scope)
        row = Pairing(id=_new_id(), follower="voice", list_ref=list_ref, target=target, card_id=card)
        db.add(row)
        cells: set[str] = set()
        for r in p.get("rows") or []:
            if not isinstance(r, dict) or not isinstance(r.get("item"), str):
                continue
            item = r["item"] if list_ref == BUILTIN else self._ref(r["item"])
            if item is None or item in cells:
                continue
            cells.add(item)
            db.add(
                PairingRow(
                    pairing_id=row.id,
                    item=item,
                    value=self._ref(r.get("value")),
                    source=str(r.get("source") or "migrated"),
                    guessed=bool(r.get("guessed")),
                    pending=bool(r.get("pending")),
                    unstable=bool(r.get("unstable")),
                )
            )
        return True

    def pairings(self, pairings: list) -> int:
        db = self.db
        n = 0
        seen: set[tuple] = set()
        for p in pairings or []:
            if isinstance(p, dict) and p.get("follower") == "voice":
                n += self.voice_pairing(p, seen)
                continue
            if not isinstance(p, dict) or p.get("follower") != "cg":
                continue
            src = p.get("list")
            if not isinstance(src, str) or not src.startswith(PACK_PREFIX):
                continue
            pack = self.packs.get(src[len(PACK_PREFIX) :])
            target = self._ref(p.get("target"))
            card = self.cards.get(p["card"]) if p.get("card") else ""
            if pack is None or target is None or card is None:
                continue
            scope = ("cg", PACK_PREFIX + pack, target, card)
            if scope in seen:
                continue
            seen.add(scope)
            row = Pairing(id=_new_id(), follower="cg", list_ref=PACK_PREFIX + pack, target=target, card_id=card)
            db.add(row)
            cells: set[str] = set()
            for r in p.get("rows") or []:
                item = self._ref(r.get("item")) if isinstance(r, dict) else None
                if item is None or item in cells:
                    continue
                cells.add(item)
                db.add(
                    PairingRow(
                        pairing_id=row.id,
                        item=item,
                        value=self._ref(r.get("value")),
                        source=str(r.get("source") or "migrated"),
                        guessed=bool(r.get("guessed")),
                        pending=bool(r.get("pending")),
                        unstable=bool(r.get("unstable")),
                    )
                )
            n += 1
        db.flush()
        return n

    # ── 卡 ──

    def card(self, key: str, body: dict, avatar_rel: str | None) -> str:
        db = self.db
        avatar = None
        if avatar_rel:
            data = self.files.read(avatar_rel)
            mime = sniff_image_mime(data) or "image/png"
            avatar = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
        payload = normalize(body, avatar)
        ext = dict(payload.get("extensions") or {})
        ext.pop("animavn", None)
        payload["extensions"] = ext
        payload["name"] = payload["name"] or "角色"  # 卡名原样保留,照酒馆;{{char}} 读它
        card = TavernCard(id=_new_id(), **payload)
        db.add(card)
        db.flush()
        self.cards[key] = card.id
        self.created.cards.append(card.id)
        return card.id


def _kinds_of(binding_rows: list[dict]) -> list[str]:
    out = []
    for b in binding_rows:
        if b["kind"] == "sprite":
            out.append("sprite")
        elif b["kind"] == "scene":
            out += {"": ["bg", "bgm"], "bg": ["bg"], "bgm": ["bgm"]}.get(b.get("parts") or "", [])
        elif b["kind"] == "cg":
            out.append("cg")
    return [k for k in ("sprite", "bg", "bgm", "cg") if k in out]


def _bind(db: Session, r: _Restorer, data: dict) -> None:
    rows = [b for b in data.get("bindings") or [] if b.get("pack") in r.packs and b.get("card") in r.cards]
    for key, card_id in r.cards.items():
        mine = sorted((b for b in rows if b["card"] == key), key=lambda b: (b["kind"], b.get("sort") or 0))
        sprites = [b for b in mine if b["kind"] == "sprite"]
        if sprites:
            primary = next((r.packs[b["pack"]] for b in sprites if b.get("is_primary")), None)
            bindings.replace(db, card_id, bindings.SPRITE, [r.packs[b["pack"]] for b in sprites], primary)
        scenes = [b for b in mine if b["kind"] == "scene"]
        if scenes:
            # 不用 replace_scene:它按「先背景后曲子」重排,背景、BGM 两栏原来的先后会变
            bindings.replace(db, card_id, bindings.SCENE, [r.packs[b["pack"]] for b in scenes])
            parts = {r.packs[b["pack"]]: (b.get("parts") or "") for b in scenes}
            for row in db.scalars(
                select(AssetBinding).where(AssetBinding.card_id == card_id, AssetBinding.kind == bindings.SCENE)
            ).all():
                part = parts.get(row.target_id, "")
                row.parts = part if part in ("", bindings.PART_BG, bindings.PART_BGM) else ""
            db.flush()
        cgs = [b for b in mine if b["kind"] == "cg"]
        if cgs:
            bindings.replace(db, card_id, bindings.CG, [r.packs[b["pack"]] for b in cgs])
        voices = [b for b in mine if b["kind"] == "voice"]
        if voices:
            primary = next((r.packs[b["pack"]] for b in voices if b.get("is_primary")), None)
            bindings.replace(db, card_id, bindings.VOICE, [r.packs[b["pack"]] for b in voices], primary)
    r.created.kinds = _kinds_of(rows)


def _roles(db: Session, r: _Restorer, data: dict) -> None:
    by_card: dict[str, list[dict]] = {}
    for role in data.get("roles") or []:
        by_card.setdefault(role["card"], []).append(role)
    for key, card_id in r.cards.items():
        main = bindings.ensure_main_role(db, card_id)
        for role in by_card.get(key, []):
            fields = _columns(CardRole, role, {"card_id", "is_main", "key", "card"})
            if role.get("is_main"):
                for name, value in fields.items():
                    setattr(main, name, value)
            else:
                db.add(CardRole(id=_new_id(), card_id=card_id, is_main=False, **fields))
    db.flush()


def _state_group(db: Session, r: _Restorer, data: dict) -> None:
    group = data.get("state_group")
    if not group:
        return
    main = r.cards.get(group["row"].get("main_card_id"))
    states = group.get("states") or []
    if main is None or any(s.get("card") not in r.cards for s in states):
        raise BundleError("状态组里有不在角色包里的卡")
    row = CardStateGroup(id=_new_id(), main_card_id=main)
    db.add(row)
    db.flush()
    for s in states:
        db.add(
            CardState(
                card_id=r.cards[s["card"]],
                group_id=row.id,
                name=str(s.get("name") or "")[:40] or "状态",
                sort=int(s.get("sort") or 0),
                show_in_pick=bool(s.get("show_in_pick")),
            )
        )
    db.flush()
    r.created.state_groups.append(row.id)


def _card_prefs(db: Session, r: _Restorer, data: dict) -> int:
    from app.api.app_settings import _KEY_RE  # 同一套键名规则

    n = 0
    for p in data.get("card_prefs") or []:
        key, value = p.get("key"), p.get("value")
        card = r.cards.get(p.get("card"))
        if card is None or not isinstance(key, str) or not key.startswith(PLUGIN_PREFIX) or not _KEY_RE.match(key):
            continue
        if not isinstance(value, dict):
            continue
        value = copy.deepcopy(value)
        if key == IMAGEGEN_KEY and isinstance(value.get("ref"), dict) and value["ref"].get("id") is not None:
            new = r.items.get(value["ref"]["id"])
            if new is None:
                value.pop("ref")
            else:
                value["ref"]["id"] = new
        if db.get(CardPref, (card, key)) is None:
            db.add(CardPref(card_id=card, key=key, value=value))
            n += 1
    db.flush()
    return n


def _preset(db: Session, r: _Restorer, m: Manifest) -> None:
    entry, body = m.data.get("preset"), m.preset
    if not entry or not isinstance(body, dict):
        return
    taken = {n.casefold() for n in db.scalars(select(PromptPreset.name)).all()}
    values = {f: copy.deepcopy(body[f]) for f in PRESET_FIELDS if f in body and f != "name"}
    name = _unique_name(str(body.get("name") or entry.get("name") or "预设")[:200], taken)
    preset = PromptPreset(id=_new_id(), name=name, **values)
    db.add(preset)
    db.flush()
    r.created.presets.append(preset.id)
    cards = [r.cards[c] for c in entry.get("cards") or [] if c in r.cards]
    if cards:
        row = db.get(AppSetting, PRESET_BINDINGS)
        if row is None:
            row = AppSetting(key=PRESET_BINDINGS, value={"cards": {}, "default": None})
            db.add(row)
            r.created.settings.append(PRESET_BINDINGS)
        value = copy.deepcopy(row.value) if isinstance(row.value, dict) else {"cards": {}, "default": None}
        if not isinstance(value.get("cards"), dict):
            value["cards"] = {}
        for c in cards:
            value["cards"][c] = preset.id
        row.value = value
        db.flush()
    names = "、".join(f"「{db.get(TavernCard, c).name}」" for c in cards[:1])
    r.created.lines.append(f"新建预设「{name}」" + (f",绑到了{names}" if names else ""))


def restore_bundle(
    db: Session, folder: Path, manifest: Manifest, *, with_preset: bool, connection_id: str | None = None
) -> Created:
    """照角色包的清单建卡、包、绑定和跟着走的东西;不提交。connection_id:声音挂到哪个语音服务(不给用默认,见文件头)"""
    check_refs(manifest)
    data = manifest.data
    r = _Restorer(db, folder, connection_id)
    packs = [manifest.packs[p["key"]] for p in data.get("packs") or [] if p.get("key") in manifest.packs]
    r.plan_items(packs)
    for pack in packs:
        r.pack(pack)

    entries = {e["key"]: e for e in data.get("cards") or []}
    order = [data["main_card"], *[k for k in entries if k != data["main_card"]]]
    for key in order:
        r.card(key, manifest.cards[key], entries[key].get("avatar"))
    # 主卡排第一(撤销时先删主卡,状态卡跟着删);报告里卡写在包前面
    r.created.main_card = r.cards[data["main_card"]]
    states = {s["card"]: s.get("name") for s in (data.get("state_group") or {}).get("states") or []}
    card_lines = []
    for key in order:
        card = db.get(TavernCard, r.cards[key])
        state = f"(状态:{states[key]})" if states.get(key) else ""
        card_lines.append(f"新建角色卡「{card.name}」{state}")
    r.created.lines = card_lines + r.created.lines

    _roles(db, r, data)
    _bind(db, r, data)
    _state_group(db, r, data)
    prefs = _card_prefs(db, r, data)
    words = r.word_records(data.get("word_records") or [])
    pairs = r.pairings(data.get("pairings") or [])
    follows = [f"认词记录 {words} 条" if words else "", f"配对表 {pairs} 张" if pairs else "", f"按卡设置 {prefs} 项" if prefs else ""]
    if any(follows):
        r.created.lines.append("带上了" + "、".join(x for x in follows if x))
    if with_preset:
        _preset(db, r, manifest)
    db.flush()
    return r.created


def restore_pack(db: Session, folder: Path, pack: dict, connection_id: str | None = None) -> Created:
    """照单包的 pack.json 建一个新包(不绑到任何卡);立绘包带认词记录。不提交"""
    r = _Restorer(db, folder, connection_id)
    r.plan_items([pack])
    r.pack(pack)
    if pack["kind"] == "sprite":
        own = PACK_PREFIX + pack["key"]
        words = r.word_records([w for w in pack.get("word_records") or [] if isinstance(w, dict) and w.get("list") == own])
        if words:
            r.created.lines.append(f"带上了认词记录 {words} 条")
    db.flush()
    return r.created
