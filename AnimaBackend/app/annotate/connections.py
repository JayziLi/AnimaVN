"""决策模型的连接列表(设计 docs/superpowers/specs/2026-12-04-decision-models-design.md 第三节)。

存在 app_settings:
- decision.connections:[{id, name, format, url, model}](不含 key)。url / model 空着 = 这种格式的官方值
- secret.decision_key.<id>:各条的 key(secret. 开头:通用设置接口读不到,导出用户数据时跳过)
- decision.current:当前那条的 id
环境变量 JEV_API_KEY 设了:列表最前面多一条只读的「Jev(环境变量)」(id = env),固定为当前。

第一次读的时候把老设置搬进来(只搬一次,老的行不删,退回旧版后端还能用):
Jev 的 secret.jev_key + jev.endpoint → 「Jev」;PR #9 的 secret.google_decision_key + google_decision.endpoint →
「Google」(jev.provider 是 google 时它是当前);老的用量表记到「Jev」名下。
"""

import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.annotate import usage
from app.annotate.formats import DEFAULTS, FORMATS
from app.config import settings
from app.models import AppSetting

LIST_SETTING = "decision.connections"
CURRENT_SETTING = "decision.current"
KEY_PREFIX = "secret.decision_key."
ENV_ID = "env"
NAME_MAX = 60
URL_MAX = 500
MODEL_MAX = 100

OLD_JEV_KEY = "secret.jev_key"
OLD_JEV_ENDPOINT = "jev.endpoint"
OLD_GOOGLE_KEY = "secret.google_decision_key"
OLD_GOOGLE_ENDPOINT = "google_decision.endpoint"
OLD_PROVIDER = "jev.provider"


@dataclass(frozen=True)
class Connection:
    id: str
    name: str
    format: str
    url: str
    model: str
    has_key: bool
    env: bool = False

    @property
    def effective_url(self) -> str:
        return self.url or DEFAULTS[self.format][0]

    @property
    def effective_model(self) -> str:
        return self.model or DEFAULTS[self.format][1]


@dataclass(frozen=True)
class Resolved:
    conn: Connection
    key: str


# ---- app_settings 的小工具 ----


def _value(db: Session, key: str):
    row = db.get(AppSetting, key)
    return row.value if row is not None else None


def _set(db: Session, key: str, value) -> None:
    """value 为 None / 空串 = 删掉这一行。不提交"""
    row = db.get(AppSetting, key)
    if value is None or value == "":
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value


def _str(db: Session, key: str) -> str:
    v = _value(db, key)
    return v.strip() if isinstance(v, str) else ""


def _dict(db: Session, key: str) -> dict:
    v = _value(db, key)
    return v if isinstance(v, dict) else {}


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


# ---- 搬家 ----


def _ensure_moved(db: Session) -> None:
    if db.get(AppSetting, LIST_SETTING) is not None:
        return
    items: list[dict] = []
    current: str | None = None
    jev_key, jev_ep = _str(db, OLD_JEV_KEY), _dict(db, OLD_JEV_ENDPOINT)
    if jev_key or jev_ep or usage.has_legacy(db):
        cid = _new_id()
        items.append({"id": cid, "name": "Jev", "format": "systemone",
                      "url": str(jev_ep.get("url") or ""), "model": str(jev_ep.get("model") or "")})
        _set(db, KEY_PREFIX + cid, jev_key)
        usage.adopt_legacy(db, cid)
        current = cid
    g_key, g_ep = _str(db, OLD_GOOGLE_KEY), _dict(db, OLD_GOOGLE_ENDPOINT)
    if g_key or g_ep:
        gid = _new_id()
        items.append({"id": gid, "name": "Google", "format": "google",
                      "url": str(g_ep.get("url") or ""), "model": str(g_ep.get("model") or "")})
        _set(db, KEY_PREFIX + gid, g_key)
        if current is None or _str(db, OLD_PROVIDER) == "google":
            current = gid
    try:
        db.add(AppSetting(key=LIST_SETTING, value=items))
        # _set 里的查询会先把上面那行写下去,撞主键可能在这里就抛
        _set(db, CURRENT_SETTING, current)
        db.commit()
    except IntegrityError:
        # 页面一打开会同时发好几个请求:别的请求先搬完了,这次的整个丢掉(用量也不会重复记)
        db.rollback()


def _items(db: Session) -> list[dict]:
    _ensure_moved(db)
    v = _value(db, LIST_SETTING)
    return [x for x in v if isinstance(x, dict) and x.get("format") in FORMATS] if isinstance(v, list) else []


def _save_items(db: Session, items: list[dict]) -> None:
    row = db.get(AppSetting, LIST_SETTING)
    assert row is not None
    row.value = items


# ---- 读 ----


def _env_connection() -> Connection | None:
    key = (settings.jev_api_key or "").strip()
    if not key:
        return None
    return Connection(ENV_ID, "Jev(环境变量)", "systemone", (settings.jev_base_url or "").strip(),
                      (settings.jev_model or "").strip(), True, env=True)


def list_connections(db: Session) -> list[Connection]:
    out = [c for c in [_env_connection()] if c is not None]
    for x in _items(db):
        out.append(Connection(x["id"], x["name"], x["format"], x.get("url", ""), x.get("model", ""),
                              bool(_str(db, KEY_PREFIX + x["id"]))))
    return out


def current_id(db: Session) -> str | None:
    if _env_connection() is not None:
        return ENV_ID
    # 先搬家:升级后第一次请求可能就是标注或状态,搬家会写 decision.current
    items = _items(db)
    cid = _value(db, CURRENT_SETTING)
    return cid if isinstance(cid, str) and any(x["id"] == cid for x in items) else None


def get(db: Session, cid: str) -> Connection:
    for c in list_connections(db):
        if c.id == cid:
            return c
    raise KeyError(cid)


def resolve(db: Session, cid: str) -> Resolved | None:
    """这条连接和它的 key;没 key 返回 None"""
    c = get(db, cid)
    key = (settings.jev_api_key or "").strip() if c.env else _str(db, KEY_PREFIX + cid)
    return Resolved(c, key) if key else None


def resolve_current(db: Session) -> Resolved | None:
    cid = current_id(db)
    return resolve(db, cid) if cid is not None else None


# ---- 写 ----


def check_url(url: str) -> str:
    """地址要是 http(s) 的完整地址;空串 = 官方的。不对就抛 ValueError(接口回 422)"""
    url = url.strip()
    if not url:
        return ""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("地址要以 http:// 或 https:// 开头,比如 https://api.typesafe.ai/v1/systemone")
    if len(url) > URL_MAX:
        raise ValueError(f"地址最多 {URL_MAX} 个字符")
    return url


def _clean(name: str, fmt: str, url: str, model: str) -> dict:
    name = name.strip()
    if not name or len(name) > NAME_MAX:
        raise ValueError(f"名字要 1–{NAME_MAX} 个字")
    if fmt not in FORMATS:
        raise ValueError(f"格式只能是 {' / '.join(FORMATS)}")
    model = model.strip()
    if len(model) > MODEL_MAX:
        raise ValueError(f"模型名最多 {MODEL_MAX} 个字符")
    return {"name": name, "format": fmt, "url": check_url(url), "model": model}


def _not_env(cid: str) -> None:
    if cid == ENV_ID:
        raise PermissionError("这条来自后端环境变量 JEV_API_KEY,这里改不了")


def create(db: Session, name: str, fmt: str, url: str, model: str) -> Connection:
    item = {"id": _new_id(), **_clean(name, fmt, url, model)}
    items = _items(db)
    _save_items(db, [*items, item])
    if _value(db, CURRENT_SETTING) is None:
        _set(db, CURRENT_SETTING, item["id"])
    db.commit()
    return get(db, item["id"])


def update(db: Session, cid: str, name: str, fmt: str, url: str, model: str) -> Connection:
    _not_env(cid)
    items = _items(db)
    if not any(x["id"] == cid for x in items):
        raise KeyError(cid)
    fields = _clean(name, fmt, url, model)
    _save_items(db, [{**x, **fields} if x["id"] == cid else x for x in items])
    db.commit()
    return get(db, cid)


def delete(db: Session, cid: str) -> None:
    _not_env(cid)
    items = _items(db)
    if not any(x["id"] == cid for x in items):
        raise KeyError(cid)
    _save_items(db, [x for x in items if x["id"] != cid])
    _set(db, KEY_PREFIX + cid, None)
    if _value(db, CURRENT_SETTING) == cid:
        _set(db, CURRENT_SETTING, None)
    db.commit()


def set_key(db: Session, cid: str, key: str) -> None:
    """只能写、不能读;空串 = 删掉"""
    _not_env(cid)
    get(db, cid)
    _set(db, KEY_PREFIX + cid, key.strip())
    db.commit()


def set_current(db: Session, cid: str) -> None:
    if _env_connection() is not None:
        raise PermissionError("后端设了环境变量 JEV_API_KEY,当前固定是它")
    get(db, cid)
    _set(db, CURRENT_SETTING, cid)
    db.commit()
