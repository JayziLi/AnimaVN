"""决策模型的连接列表(app/annotate/connections.py)和按连接记的用量(app/annotate/usage.py)。"""

from collections.abc import Iterator
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.annotate import connections as conns
from app.annotate import usage
from app.config import settings
from app.db import Base
from app.models import AppSetting, JevUsage


@pytest.fixture
def db(monkeypatch) -> Iterator[Session]:
    monkeypatch.setattr(settings, "jev_api_key", None)
    monkeypatch.setattr(settings, "jev_base_url", None)
    monkeypatch.setattr(settings, "jev_model", None)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine)()
    try:
        yield s
    finally:
        s.close()
        engine.dispose()


def put(db: Session, key: str, value) -> None:
    db.add(AppSetting(key=key, value=value))
    db.commit()


def test_an_empty_database_has_no_connections(db):
    assert conns.list_connections(db) == []
    assert conns.current_id(db) is None
    assert conns.resolve_current(db) is None


def test_the_first_connection_becomes_current_and_keys_are_separate(db):
    a = conns.create(db, "Jev 官方", "systemone", "", "")
    b = conns.create(db, "Google", "google", "", "")
    assert conns.current_id(db) == a.id
    assert conns.resolve_current(db) is None  # 还没 key
    conns.set_key(db, a.id, " k-a ")
    conns.set_key(db, b.id, "k-b")
    r = conns.resolve_current(db)
    assert r is not None and (r.conn.id, r.key) == (a.id, "k-a")
    assert r.conn.effective_url == "https://api.typesafe.ai/v1/systemone"
    assert r.conn.effective_model == "jev-latest"
    conns.set_current(db, b.id)
    r = conns.resolve_current(db)
    assert r is not None and (r.conn.format, r.key, r.conn.effective_model) == ("google", "k-b", "gemini-decision-1")
    # key 存在 secret. 下面,列表里只有 has_key
    rows = {row.key for row in db.query(AppSetting).all()}
    assert f"secret.decision_key.{a.id}" in rows
    assert all(c.has_key for c in conns.list_connections(db))


def test_update_validates_and_keeps_the_key(db):
    a = conns.create(db, "中转", "systemone", "", "")
    conns.set_key(db, a.id, "k")
    got = conns.update(db, a.id, " 中转 2 ", "openai", " https://relay.example.com/v1/decisions ", " m ")
    assert (got.name, got.format, got.url, got.model, got.has_key) == (
        "中转 2", "openai", "https://relay.example.com/v1/decisions", "m", True)
    with pytest.raises(ValueError):
        conns.update(db, a.id, "x", "systemone", "relay.example.com", "")
    with pytest.raises(ValueError):
        conns.update(db, a.id, "  ", "systemone", "", "")
    with pytest.raises(ValueError):
        conns.create(db, "x", "nope", "", "")
    with pytest.raises(KeyError):
        conns.update(db, "missing", "x", "systemone", "", "")


def test_deleting_the_current_connection_leaves_none_current(db):
    a = conns.create(db, "A", "systemone", "", "")
    conns.set_key(db, a.id, "k")
    conns.delete(db, a.id)
    assert conns.list_connections(db) == []
    assert conns.current_id(db) is None
    assert db.get(AppSetting, f"secret.decision_key.{a.id}") is None


def test_the_environment_key_is_a_read_only_current_connection(db, monkeypatch):
    a = conns.create(db, "A", "systemone", "", "")
    monkeypatch.setattr(settings, "jev_api_key", "env-k")
    monkeypatch.setattr(settings, "jev_base_url", "https://env.example.com/v1/systemone")
    first = conns.list_connections(db)[0]
    assert (first.id, first.env, first.has_key, first.url) == (conns.ENV_ID, True, True, "https://env.example.com/v1/systemone")
    assert conns.current_id(db) == conns.ENV_ID
    r = conns.resolve_current(db)
    assert r is not None and r.key == "env-k"
    for change in (
        lambda: conns.update(db, conns.ENV_ID, "x", "systemone", "", ""),
        lambda: conns.delete(db, conns.ENV_ID),
        lambda: conns.set_key(db, conns.ENV_ID, "x"),
        lambda: conns.set_current(db, a.id),
    ):
        with pytest.raises(PermissionError):
            change()


def test_old_jev_settings_move_into_a_connection(db):
    put(db, "secret.jev_key", "old-k")
    put(db, "jev.endpoint", {"url": "https://relay.example.com/v1/systemone", "model": "typesafe/jev"})
    (c,) = conns.list_connections(db)
    assert (c.name, c.format, c.url, c.model, c.has_key) == (
        "Jev", "systemone", "https://relay.example.com/v1/systemone", "typesafe/jev", True)
    assert conns.current_id(db) == c.id
    # 老的行留着
    assert db.get(AppSetting, "secret.jev_key") is not None


def test_moving_also_happens_when_the_first_read_is_the_current_connection(db):
    """升级后第一次请求可能是标注(resolve_current)或状态页(current_id),不是列表"""
    put(db, "secret.jev_key", "old-k")
    r = conns.resolve_current(db)
    assert r is not None and (r.conn.name, r.key) == ("Jev", "old-k")


def test_two_requests_moving_at_once_keep_the_first(tmp_path, monkeypatch):
    """页面一打开同时来两个请求:后搬完的那个撞了主键就整个丢掉,不报错、不多出一条"""
    monkeypatch.setattr(settings, "jev_api_key", None)
    engine = create_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    Base.metadata.create_all(bind=engine)
    make = sessionmaker(bind=engine)
    with make() as s:
        s.add(AppSetting(key="secret.jev_key", value="k"))
        s.commit()
    real_adopt = usage.adopt_legacy

    def other_request_moves_first(db, cid):
        with make() as other:
            other.add(AppSetting(key=conns.LIST_SETTING, value=[{"id": "first", "name": "Jev", "format": "systemone", "url": "", "model": ""}]))
            other.add(AppSetting(key=conns.CURRENT_SETTING, value="first"))
            other.commit()
        real_adopt(db, cid)

    monkeypatch.setattr(usage, "adopt_legacy", other_request_moves_first)
    with make() as s:
        assert [c.id for c in conns.list_connections(s)] == ["first"]
        assert conns.current_id(s) == "first"
    engine.dispose()


def test_old_google_settings_from_pr9_move_too_and_stay_current(db):
    put(db, "secret.jev_key", "jk")
    put(db, "secret.google_decision_key", "gk")
    put(db, "google_decision.endpoint", {"url": "https://relay.example.com/v1beta/decisions"})
    put(db, "jev.provider", "google")
    jev_c, g = conns.list_connections(db)
    assert (jev_c.name, g.name, g.format, g.url) == ("Jev", "Google", "google", "https://relay.example.com/v1beta/decisions")
    assert conns.current_id(db) == g.id
    r = conns.resolve_current(db)
    assert r is not None and r.key == "gk"


def test_moving_happens_once(db):
    put(db, "secret.jev_key", "k")
    (c,) = conns.list_connections(db)
    conns.delete(db, c.id)
    assert conns.list_connections(db) == []  # 删了就是删了,不会又从老设置搬回来


@pytest.fixture
def day(monkeypatch):
    now = {"d": date(2026, 12, 4)}
    monkeypatch.setattr(usage, "today", lambda: now["d"])
    return now


def test_usage_is_counted_per_connection(db, day):
    usage.record(db, "a", 1, 100)
    usage.record(db, "a", 2, 200)
    usage.record(db, "b", 1, 50)
    assert usage.summary(db, "a")["today"] == usage.Total(3, 300)
    assert usage.summary(db, "b")["all"] == usage.Total(1, 50)
    assert usage.summary(db, None)["today"] == usage.Total(4, 350)
    day["d"] = date(2026, 12, 20)
    usage.record(db, "a", 1, 10)
    s = usage.summary(db, "a")
    assert (s["today"], s["week"], s["month"], s["all"]) == (
        usage.Total(1, 10), usage.Total(1, 10), usage.Total(4, 310), usage.Total(4, 310))


def test_old_usage_goes_to_the_moved_jev_connection(db, day):
    db.add(JevUsage(day="2026-11-30", requests=10, input_tokens=1000))
    db.commit()
    put(db, "secret.jev_key", "k")
    (c,) = conns.list_connections(db)
    assert usage.summary(db, c.id)["all"] == usage.Total(10, 1000)
    assert usage.summary(db, None)["all"] == usage.Total(10, 1000)


def test_old_usage_without_a_key_still_gets_a_jev_connection(db, day):
    db.add(JevUsage(day="2026-11-30", requests=1, input_tokens=5))
    db.commit()
    (c,) = conns.list_connections(db)
    assert (c.name, c.has_key) == ("Jev", False)
    assert usage.summary(db, c.id)["all"] == usage.Total(1, 5)
