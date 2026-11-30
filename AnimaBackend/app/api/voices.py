"""语音插件:声音、情绪表、角色卡用哪些声音。

声音 = 一个语音服务 + 一套模型权重;情绪 = 一段参考音频 + 它的原文。权重和参考音频
都在语音服务那台机器上,这里只存路径(api_v2 只认服务端本地路径)。

名字规则和立绘一样:情绪名要和立绘表情名对上(这句生效的表情是「开心」就用「开心」
那段参考),声音名要和台词前的「名字：」对上。
"""

import re
import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app import bindings
from app.api.sprites import current_sprites
from app.assets.common import clean_aliases, clean_label
from app.contracts import REF_NAME_PATTERN
from app.db import get_db
from app.models import TavernCard, TtsConnection, VoiceEmotion, VoiceProfile
from app.schemas import (
    CardVoicesIn,
    CardVoicesOut,
    VoiceEmotionIn,
    VoiceEmotionOut,
    VoiceEmotionUpdate,
    VoiceFromSpritesIn,
    VoiceImportIn,
    VoiceProfileIn,
    VoiceProfileOut,
    VoiceProfileUpdate,
    VoiceReorder,
)
from app.tts import delivery
from app.tts import files as voice_files
from app.tts.emotion_presets import BUILTIN_EMOTIONS, clean_emo_vector, preset_vector

router = APIRouter(tags=["voices"])

PROFILES = "/api/voices"
CARD_VOICES = "/api/tavern/cards/{card_id}/voices"

# 语音服务那台机器上参考音频的命名:【情绪】原文.wav(格式前后端共用,在 app/contracts.py)
_REF_NAME = re.compile(REF_NAME_PATTERN)


def clean_path(raw: str) -> str:
    """资源管理器的「复制文件地址」会带上双引号,顺手去掉。"""
    return raw.strip().strip('"').strip()


# 辅助参考再多,音色也只是取平均,多了反而把主参考冲淡;GSV 每条都要现读、现算一遍
MAX_AUX_REFS = 8


def clean_aux_refs(raw: list[str], main: str) -> list[str]:
    """去引号、去空行、去重,和主参考一样的那条不算。"""
    out: list[str] = []
    for p in raw:
        path = clean_path(str(p))
        if path and path != main and path not in out:
            out.append(path)
    if len(out) > MAX_AUX_REFS:
        raise HTTPException(400, f"辅助参考最多 {MAX_AUX_REFS} 条")
    return out


def clean_vector(raw: list[float] | None) -> list[float] | None:
    try:
        return clean_emo_vector(raw)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def parse_ref_name(path: str) -> tuple[str, str] | None:
    """文件名是「【情绪】原文.wav」时取出 (情绪名, 原文)。"""
    m = _REF_NAME.match(re.split(r"[\\/]", path)[-1])
    return (m.group(1).strip(), m.group(2).strip()) if m else None


def list_emotions(profile_id: str, db: Session) -> list[VoiceEmotion]:
    """排第一的是默认情绪。"""
    return list(
        db.scalars(
            select(VoiceEmotion)
            .where(VoiceEmotion.profile_id == profile_id)
            .order_by(VoiceEmotion.sort, VoiceEmotion.created_at)
        )
    )


def _load_profile(profile_id: str, db: Session) -> VoiceProfile:
    profile = db.get(VoiceProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "声音不存在")
    return profile


def _load_emotion(profile_id: str, emotion_id: str, db: Session) -> VoiceEmotion:
    emotion = db.get(VoiceEmotion, emotion_id)
    if emotion is None or emotion.profile_id != profile_id:
        raise HTTPException(404, "情绪不存在")
    return emotion


def _check_connection(connection_id: str, db: Session) -> None:
    if db.get(TtsConnection, connection_id) is None:
        raise HTTPException(400, "语音服务不存在")


def _find_profile(name: str, db: Session, exclude_id: str | None = None) -> VoiceProfile | None:
    for row in db.scalars(select(VoiceProfile)):
        if row.id != exclude_id and row.name.casefold() == name.casefold():
            return row
    return None


def _free_name(name: str, db: Session) -> str:
    """「名字 2」「名字 3」……里第一个没人用的"""
    n = 2
    while _find_profile(f"{name} {n}", db):
        n += 1
    return f"{name} {n}"


def _refs_lang(data: dict, refs: list) -> str | None:
    """refs.json 写了这个声音念哪种语言:顶层的 text_lang(或 lang);没写就看每段参考的 lang
    (语音机上的清单每条都带),几段都一样就用它。哪儿都没写、或者几段不一样是 None —— 不动原来的"""
    for key in ("text_lang", "lang"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    langs = {r["lang"].strip() for r in refs if isinstance(r, dict) and isinstance(r.get("lang"), str)}
    langs.discard("")
    return langs.pop() if len(langs) == 1 else None


def _check_emotion_names(
    profile_id: str, names: list[str], db: Session, exclude_id: str | None = None
) -> None:
    """同一个声音里,情绪名 / 别名不能撞 —— 撞了就不知道该用哪段参考。"""
    taken: dict[str, str] = {}
    for row in list_emotions(profile_id, db):
        if row.id == exclude_id:
            continue
        for n in [row.label, *(row.aliases or [])]:
            taken[n.casefold()] = row.label
    for n in names:
        owner = taken.get(n.casefold())
        if owner is not None:
            raise HTTPException(409, f"情绪名「{n}」已经被「{owner}」占用了")


def _aux_view(e: VoiceEmotion) -> list[str]:
    """给界面看的辅助参考:路径空、有指纹的写 blob:<指纹>(导进来的声音),界面就当它有文件"""
    paths, shas = list(e.aux_refs or []), list(e.aux_shas or [])
    out = [
        delivery.path_or_blob(paths[i] if i < len(paths) else "", shas[i] if i < len(shas) else None)
        for i in range(max(len(paths), len(shas)))
    ]
    return [p for p in out if p]


def _emotion_out(e: VoiceEmotion) -> VoiceEmotionOut:
    return VoiceEmotionOut(
        id=e.id,
        profile_id=e.profile_id,
        label=e.label,
        aliases=list(e.aliases or []),
        ref_path=delivery.path_or_blob(e.ref_path, e.ref_sha),
        prompt_text=e.prompt_text,
        aux_refs=_aux_view(e),
        emo_vector=list(e.emo_vector) if e.emo_vector else None,
        speed=e.speed,
        sort=e.sort,
    )


def _profile_out(p: VoiceProfile, db: Session) -> VoiceProfileOut:
    return VoiceProfileOut(
        id=p.id,
        name=p.name,
        aliases=list(p.aliases or []),
        connection_id=p.connection_id,
        gpt_weights=delivery.path_or_blob(p.gpt_weights, p.gpt_sha),
        sovits_weights=delivery.path_or_blob(p.sovits_weights, p.sovits_sha),
        ref_path=delivery.path_or_blob(p.ref_path, p.speaker_sha),
        text_lang=p.text_lang,
        speed=p.speed,
        params=dict(p.params or {}),
        emotions=[_emotion_out(e) for e in list_emotions(p.id, db)],
        card_count=bindings.count_cards(db, bindings.VOICE, p.id),
        files_at=p.files_at or "manual",
        source=p.source or "",
        license=p.license or "",
        files_missing=files_missing(p, db),
        gpt_name=p.gpt_name or "",
        sovits_name=p.sovits_name or "",
    )


# ── 文件指纹(声音包,第 4 步)──
# 指纹对的是「现在这个路径上的文件」:路径改了就清掉(files_at 不跟着变:只有「已放好」改它)


def files_missing(p: VoiceProfile, db: Session) -> int:
    """导入的声音(local / pending)有几个文件包里没带来:模型有名字没指纹、GSV 的情绪行没参考的指纹"""
    if (p.files_at or "manual") == "manual":
        return 0
    n = sum(1 for name, sha in ((p.gpt_name, p.gpt_sha), (p.sovits_name, p.sovits_sha)) if name and not sha)
    conn = db.get(TtsConnection, p.connection_id)
    if conn is not None and conn.api_type == "indextts":
        return n + (0 if p.speaker_sha else 1)
    return n + sum(1 for e in list_emotions(p.id, db) if not e.ref_sha)


def set_profile_path(p: VoiceProfile, key: str, value: str) -> None:
    """改声音上的一个路径(gpt_weights / sovits_weights / ref_path);和原来不一样时清掉那个文件的指纹。
    界面把 blob:<指纹> 原样存回来时不算改"""
    sha = {"gpt_weights": p.gpt_sha, "sovits_weights": p.sovits_sha, "ref_path": p.speaker_sha}[key]
    if getattr(p, key) == value or (sha and value == delivery.blob_ref(sha)):
        return
    setattr(p, key, value)
    if key == "gpt_weights":
        p.gpt_sha, p.gpt_size, p.gpt_name = None, None, ""
    elif key == "sovits_weights":
        p.sovits_sha, p.sovits_size, p.sovits_name = None, None, ""
    elif key == "ref_path":
        p.speaker_sha = None


def set_emotion_ref(e: VoiceEmotion, path: str) -> None:
    """改一行情绪的参考路径;变了就清掉它的指纹(blob:<指纹> 原样存回来不算变)"""
    if e.ref_path != path and not (e.ref_sha and path == delivery.blob_ref(e.ref_sha)):
        e.ref_path = path
        e.ref_sha = None


def set_emotion_aux(e: VoiceEmotion, paths: list[str]) -> None:
    """改辅助参考:没变的那几条留着指纹"""
    old = list(e.aux_refs or [])
    if old == paths or _aux_view(e) == paths:
        return
    shas = list(e.aux_shas or [])
    known = {p: (shas[i] if i < len(shas) else None) for i, p in enumerate(old) if p}
    known.update({delivery.blob_ref(s): s for s in shas if s})
    e.aux_shas = [known.get(p) for p in paths]
    e.aux_refs = ["" if p.startswith(delivery.BLOB) else p for p in paths]


# ── 声音 ──────────────────────────────────────────────


@router.post(PROFILES + "/import", response_model=VoiceProfileOut)
def import_refs(req: VoiceImportIn, db: Session = Depends(get_db)):
    """导入一份 refs.json:更新权重路径、语言(写了的话,见 _refs_lang)和同名情绪,新情绪加在最后,不会重复添加。
    清单带着 id(这里的声音编号)就合到那个声音里;没带、又已经有同名的声音时不再悄悄覆盖,
    回 409 问一句,按 on_conflict 更新那个或者另建一个(P21)。"""
    conn = db.get(TtsConnection, req.connection_id)
    if conn is None:
        raise HTTPException(400, "语音服务不存在")
    # IndexTTS 不需要参考音频的原文;音色参考单独给(没给就用第一条)
    is_index = conn.api_type == "indextts"
    data = req.refs
    raw_name = data.get("character")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise HTTPException(400, "refs.json 里没有 character(角色名)")
    name = clean_label(raw_name, "声音名")
    refs = data.get("refs")
    if not isinstance(refs, list) or not refs:
        raise HTTPException(400, "refs.json 里没有 refs(参考音频列表)")

    rows: list[tuple[str, str, str, bool, list[float] | None, list[str] | None]] = []
    for i, r in enumerate(refs, start=1):
        if not isinstance(r, dict):
            raise HTTPException(400, f"refs 第 {i} 条格式不对")
        path = clean_path(str(r.get("file") or ""))
        if not path:
            raise HTTPException(400, f"refs 第 {i} 条没有 file(参考音频路径)")
        parsed = parse_ref_name(path)
        label = str(r.get("emotion") or (parsed[0] if parsed else "")).strip()
        text = str(r.get("text") or (parsed[1] if parsed else "")).strip()
        if not label:
            raise HTTPException(400, f"refs 第 {i} 条没有 emotion(情绪名)")
        if not text and not is_index:
            raise HTTPException(400, f"refs 第 {i} 条没有 text(参考音频的原文)")
        raw_vec = r.get("emo_vector")
        if raw_vec is not None and not isinstance(raw_vec, list):
            raise HTTPException(400, f"refs 第 {i} 条的 emo_vector 要是 8 个数的列表")
        try:
            vector = clean_emo_vector(raw_vec)
        except (TypeError, ValueError) as e:
            raise HTTPException(400, f"refs 第 {i} 条:{e}") from e
        # 辅助参考:路径列表,或者带 file 的对象列表(和 refs 同一种写法);没写 aux 就不动原来的
        raw_aux = r.get("aux")
        aux: list[str] | None = None
        if raw_aux is not None:
            if not isinstance(raw_aux, list):
                raise HTTPException(400, f"refs 第 {i} 条的 aux 要是路径列表")
            items = [a.get("file") if isinstance(a, dict) else a for a in raw_aux]
            aux = clean_aux_refs([str(a) for a in items if a], path)
        rows.append((clean_label(label, "情绪名"), path, text, "emo_vector" in r, vector, aux))
    lang = _refs_lang(data, refs)
    if lang is not None and len(lang) > 12:
        raise HTTPException(400, f"refs.json 的语言「{lang}」不对:写语言代码,比如 ja、zh")

    raw_id = data.get("id")
    profile = db.get(VoiceProfile, raw_id) if isinstance(raw_id, str) and raw_id else None
    if profile is None and (same := _find_profile(name, db)) is not None:
        if req.on_conflict is None:
            raise HTTPException(409, f"已经有叫「{name}」的声音了:更新它,还是另建一个?")
        if req.on_conflict == "update":
            profile = same
        else:
            name = _free_name(name, db)
    if profile is None:
        profile = VoiceProfile(name=name, aliases=[], connection_id=req.connection_id)
        db.add(profile)
        db.flush()
    profile.connection_id = req.connection_id
    # 念哪种语言:清单里写了就用(外语插件看主声音是不是日语);没写不动,新建的是默认的中文
    if lang is not None:
        profile.text_lang = lang
    for key in ("gpt_weights", "sovits_weights"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            set_profile_path(profile, key, clean_path(value))
    speaker = data.get("speaker_ref")
    if isinstance(speaker, str) and speaker.strip():
        set_profile_path(profile, "ref_path", clean_path(speaker))
    elif is_index and not profile.ref_path:
        set_profile_path(profile, "ref_path", rows[0][1])

    existing = list_emotions(profile.id, db)
    by_name = {n.casefold(): e for e in existing for n in [e.label, *(e.aliases or [])]}
    next_sort = max((e.sort for e in existing), default=-1) + 1
    for label, path, text, has_vector, vector, aux in rows:
        row = by_name.get(label.casefold())
        if row is None:
            row = VoiceEmotion(profile_id=profile.id, label=label, aliases=[], sort=next_sort)
            next_sort += 1
            db.add(row)
            by_name[label.casefold()] = row
        set_emotion_ref(row, path)
        row.prompt_text = text
        if has_vector:
            row.emo_vector = vector
        if aux is not None:
            set_emotion_aux(row, aux)
        elif path in (row.aux_refs or []):
            set_emotion_aux(row, [p for p in row.aux_refs if p != path])
    db.commit()
    db.refresh(profile)
    return _profile_out(profile, db)


@router.get(PROFILES, response_model=list[VoiceProfileOut])
def list_profiles(db: Session = Depends(get_db)):
    rows = db.scalars(select(VoiceProfile).order_by(VoiceProfile.created_at)).all()
    return [_profile_out(p, db) for p in rows]


@router.post(PROFILES, response_model=VoiceProfileOut)
def create_profile(req: VoiceProfileIn, db: Session = Depends(get_db)):
    name = clean_label(req.name, "声音名")
    if _find_profile(name, db):
        raise HTTPException(409, f"已经有叫「{name}」的声音了")
    _check_connection(req.connection_id, db)
    profile = VoiceProfile(
        name=name,
        aliases=clean_aliases(req.aliases, name, "声音名"),
        connection_id=req.connection_id,
        gpt_weights=clean_path(req.gpt_weights),
        sovits_weights=clean_path(req.sovits_weights),
        ref_path=clean_path(req.ref_path),
        text_lang=req.text_lang.strip() or "zh",
        speed=req.speed,
        params=req.params.model_dump(exclude_none=True),
    )
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return _profile_out(profile, db)


@router.put(PROFILES + "/{profile_id}", response_model=VoiceProfileOut)
def update_profile(profile_id: str, req: VoiceProfileUpdate, db: Session = Depends(get_db)):
    profile = _load_profile(profile_id, db)
    u = req.model_dump(exclude_unset=True)
    if u.get("name") is not None:
        name = clean_label(u["name"], "声音名")
        if _find_profile(name, db, exclude_id=profile_id):
            raise HTTPException(409, f"已经有叫「{name}」的声音了")
        profile.name = name
    if u.get("aliases") is not None:
        profile.aliases = clean_aliases(u["aliases"], profile.name, "声音名")
    if u.get("connection_id") is not None:
        _check_connection(u["connection_id"], db)
        profile.connection_id = u["connection_id"]
    for key in ("gpt_weights", "sovits_weights", "ref_path"):
        if u.get(key) is not None:
            set_profile_path(profile, key, clean_path(u[key]))
    if u.get("text_lang") is not None:
        profile.text_lang = u["text_lang"].strip() or "zh"
    if u.get("speed") is not None:
        profile.speed = u["speed"]
    if req.params is not None:
        profile.params = req.params.model_dump(exclude_none=True)
    db.commit()
    db.refresh(profile)
    return _profile_out(profile, db)


# 删声音时卡带要一起删的东西(卡带自己的表里挂在这个声音上的行);卡带加载时登记
_profile_cleanups: list[Callable[[str, Session], None]] = []


def register_profile_cleanup(fn: Callable[[str, Session], None]) -> None:
    """卡带加载时调;同一个函数登记几次也只跑一次"""
    if fn not in _profile_cleanups:
        _profile_cleanups.append(fn)


def delete_profile_cascade(db: Session, profile_id: str) -> None:
    """删一个声音,连同情绪行、卡的绑定、卡带挂在它上面的东西;不提交(导入撤销也用)"""
    profile = db.get(VoiceProfile, profile_id)
    if profile is None:
        return
    # SQLite 默认不开外键约束,不会自动级联,手动删情绪行和卡的绑定(卡带的由它们登记的清理函数删)
    db.execute(delete(VoiceEmotion).where(VoiceEmotion.profile_id == profile_id))
    bindings.remove_target(db, bindings.VOICE, profile_id)
    for cleanup in _profile_cleanups:
        cleanup(profile_id, db)
    db.delete(profile)
    db.flush()


@router.delete(PROFILES + "/{profile_id}", status_code=204)
def delete_profile(profile_id: str, db: Session = Depends(get_db)):
    _load_profile(profile_id, db)
    delete_profile_cascade(db, profile_id)
    db.commit()


# ── 语音服务在另一台电脑:导出这些文件、已放好(声音包,第 4 步)──


class VoicePlacedIn(BaseModel):
    # 语音机上放这些文件的目录,比如 D:/AnimaVoice/imports/刻晴_ja(里面是 refs/、models/)
    folder: str


@router.get(PROFILES + "/{profile_id}/files.zip")
def voice_files_zip(profile_id: str, db: Session = Depends(get_db)):
    """这个声音在文件仓库里的文件打成一个 zip:refs/、models/ 放好,文件名用原名(模型)/「【情绪】原文」(参考)。
    解压到语音机上的一个目录,再调 placed 告诉这边目录在哪"""
    from app.api.export import _disposition
    from app.bundle.write import tmp_dir

    profile = _load_profile(profile_id, db)
    folder = tmp_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}.zip"
    seen: set[str] = set()
    try:
        with zipfile.ZipFile(path, "w", allowZip64=True) as zf:
            for _, name, disk in voice_files.placement(db, profile):
                if name not in seen:
                    seen.add(name)
                    zf.write(disk, name, compress_type=zipfile.ZIP_STORED)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return FileResponse(
        path,
        media_type="application/zip",
        headers={"Content-Disposition": _disposition(f"{profile.name}.zip")},
        background=BackgroundTask(Path.unlink, path, missing_ok=True),
    )


@router.post(PROFILES + "/{profile_id}/placed", response_model=VoiceProfileOut)
def voice_files_placed(profile_id: str, req: VoicePlacedIn, db: Session = Depends(get_db)):
    """files.zip 已经解压到语音机上的 folder 里:路径改成 <folder>/refs/<名字>、<folder>/models/<原名>,声音算手填的"""
    profile = _load_profile(profile_id, db)
    folder = clean_path(req.folder).replace("\\", "/").rstrip("/")
    if not folder:
        raise HTTPException(400, "填语音机上放这些文件的目录")
    voice_files.place(db, profile, folder)
    db.commit()
    db.refresh(profile)
    return _profile_out(profile, db)


@router.post(PROFILES + "/{profile_id}/deliver", response_model=VoiceProfileOut)
async def voice_deliver(profile_id: str, db: Session = Depends(get_db)):
    """现在就把这个声音的文件送到语音机(导入后、保存后调;不调的话第一句念的时候也会送)"""
    from app.tts.base import TTSError, VoiceSpec

    profile = _load_profile(profile_id, db)
    conn = db.get(TtsConnection, profile.connection_id)
    if conn is None:
        raise HTTPException(400, f"声音「{profile.name}」没有选语音服务")
    slots = voice_files.slots_of(db, profile)
    refs = tuple(delivery.blob_ref(s.sha) for s in slots if not s.path and s.sha)
    spec = VoiceSpec(gpt_weights="", sovits_weights="", ref_path="", prompt_text="", text_lang="zh", speed=1.0, aux_ref_paths=refs)
    try:
        await delivery.localize(db, conn, spec)
    except TTSError as e:
        raise HTTPException(e.status, e.message) from e
    if profile.files_at == "pending":
        profile.files_at = "sent"
        db.commit()
    db.refresh(profile)
    return _profile_out(profile, db)


# ── 情绪 ──────────────────────────────────────────────


@router.post(PROFILES + "/{profile_id}/emotions", response_model=VoiceEmotionOut)
def create_emotion(profile_id: str, req: VoiceEmotionIn, db: Session = Depends(get_db)):
    _load_profile(profile_id, db)
    label = clean_label(req.label, "情绪名")
    aliases = clean_aliases(req.aliases, label, "情绪名")
    _check_emotion_names(profile_id, [label, *aliases], db)
    ref_path = clean_path(req.ref_path)
    prompt_text = req.prompt_text.strip()
    parsed = parse_ref_name(ref_path)
    if not prompt_text and parsed:
        prompt_text = parsed[1]
    last = db.scalar(
        select(func.max(VoiceEmotion.sort)).where(VoiceEmotion.profile_id == profile_id)
    )
    emotion = VoiceEmotion(
        profile_id=profile_id,
        label=label,
        aliases=aliases,
        ref_path=ref_path,
        prompt_text=prompt_text,
        aux_refs=clean_aux_refs(req.aux_refs, ref_path),
        emo_vector=clean_vector(req.emo_vector),
        speed=req.speed,
        sort=(last + 1) if last is not None else 0,
    )
    db.add(emotion)
    db.commit()
    db.refresh(emotion)
    return _emotion_out(emotion)


@router.put(PROFILES + "/{profile_id}/emotions/{emotion_id}", response_model=VoiceEmotionOut)
def update_emotion(
    profile_id: str, emotion_id: str, req: VoiceEmotionUpdate, db: Session = Depends(get_db)
):
    emotion = _load_emotion(profile_id, emotion_id, db)
    u = req.model_dump(exclude_unset=True)
    label = clean_label(u["label"], "情绪名") if u.get("label") is not None else emotion.label
    raw_aliases = u.get("aliases")
    aliases = clean_aliases(
        raw_aliases if raw_aliases is not None else emotion.aliases or [], label, "情绪名"
    )
    _check_emotion_names(profile_id, [label, *aliases], db, exclude_id=emotion_id)
    emotion.label = label
    emotion.aliases = aliases
    if u.get("ref_path") is not None:
        set_emotion_ref(emotion, clean_path(u["ref_path"]))
    if u.get("prompt_text") is not None:
        emotion.prompt_text = u["prompt_text"].strip()
    if u.get("aux_refs") is not None:
        set_emotion_aux(emotion, clean_aux_refs(u["aux_refs"], emotion.ref_path))
    elif u.get("ref_path") is not None and emotion.ref_path in (emotion.aux_refs or []):
        # 主参考换成了原来的某条辅助参考:辅助里就不再留它
        set_emotion_aux(emotion, [p for p in emotion.aux_refs if p != emotion.ref_path])
    if "emo_vector" in u:
        emotion.emo_vector = clean_vector(u["emo_vector"])
    if "speed" in u:
        emotion.speed = u["speed"]
    db.commit()
    db.refresh(emotion)
    return _emotion_out(emotion)


@router.delete(PROFILES + "/{profile_id}/emotions/{emotion_id}", status_code=204)
def delete_emotion(profile_id: str, emotion_id: str, db: Session = Depends(get_db)):
    db.delete(_load_emotion(profile_id, emotion_id, db))
    db.commit()


@router.post(PROFILES + "/{profile_id}/emotions/reorder", response_model=list[VoiceEmotionOut])
def reorder_emotions(profile_id: str, req: VoiceReorder, db: Session = Depends(get_db)):
    _load_profile(profile_id, db)
    rows = {e.id: e for e in list_emotions(profile_id, db)}
    if sorted(req.ids) != sorted(rows):
        raise HTTPException(400, "排序列表必须正好包含这个声音的全部情绪")
    for i, eid in enumerate(req.ids):
        rows[eid].sort = i
    db.commit()
    return [_emotion_out(rows[eid]) for eid in req.ids]


@router.post(
    PROFILES + "/{profile_id}/emotions/from-sprites", response_model=list[VoiceEmotionOut]
)
def emotions_from_sprites(profile_id: str, req: VoiceFromSpritesIn, db: Session = Depends(get_db)):
    """这张卡当前立绘包的每个表情一行,向量按常见表情名预填;已有的行(名字或别名对上)不动,只加缺的。
    禁用的立绘不算;当前包一张启用的立绘都没有时,按内置基础表情补(带上别名),和 {{sprites}} 的兜底是同一份"""
    profile = _load_profile(profile_id, db)
    conn = db.get(TtsConnection, profile.connection_id)
    if conn is None or conn.api_type != "indextts":
        raise HTTPException(400, "GSV 的情绪行要配参考音频,不能自动生成")
    _load_card(req.card_id, db)
    sprites = [s for s in current_sprites(req.card_id, db) if s.enabled]
    existing = list_emotions(profile_id, db)
    taken = {n.casefold() for e in existing for n in [e.label, *(e.aliases or [])]}
    next_sort = max((e.sort for e in existing), default=-1) + 1
    if sprites:
        sources = [(s.label, [s.label, *(s.aliases or [])], []) for s in sprites]
    else:
        sources = [(label, [label, *aliases], list(aliases)) for label, aliases in BUILTIN_EMOTIONS]
    for label, names, aliases in sources:
        if any(n.casefold() in taken for n in names):
            continue
        db.add(
            VoiceEmotion(
                profile_id=profile_id,
                label=label,
                aliases=aliases,
                emo_vector=preset_vector(names),
                sort=next_sort,
            )
        )
        next_sort += 1
        taken.update(n.casefold() for n in [label, *aliases])
    db.commit()
    return [_emotion_out(e) for e in list_emotions(profile_id, db)]


# ── 卡的绑定 ──────────────────────────────────────────────


def _card_voices(card_id: str, db: Session) -> CardVoicesOut:
    rows = bindings.bound(db, card_id, bindings.VOICE)
    return CardVoicesOut(
        card_id=card_id,
        main=next((pid for pid, main in rows if main), None),
        extras=[pid for pid, main in rows if not main],
    )


def _load_card(card_id: str, db: Session) -> None:
    if db.get(TavernCard, card_id) is None:
        raise HTTPException(404, "角色卡不存在")


@router.get(CARD_VOICES, response_model=CardVoicesOut)
def get_card_voices(card_id: str, db: Session = Depends(get_db)):
    _load_card(card_id, db)
    return _card_voices(card_id, db)


@router.put(CARD_VOICES, response_model=CardVoicesOut)
def set_card_voices(card_id: str, req: CardVoicesIn, db: Session = Depends(get_db)):
    _load_card(card_id, db)
    extras = [pid for pid in dict.fromkeys(req.extras) if pid != req.main]
    ids = ([req.main] if req.main else []) + extras
    for pid in ids:
        _load_profile(pid, db)
    bindings.replace(db, card_id, bindings.VOICE, ids, req.main)
    db.commit()
    return _card_voices(card_id, db)

