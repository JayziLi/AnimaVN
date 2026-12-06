import importlib
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base

db_module = importlib.import_module("app.db")
main_module = importlib.import_module("app.main")


@pytest.fixture
def start_app(monkeypatch) -> Iterator[Callable[[], TestClient]]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    monkeypatch.setattr(main_module, "engine", engine)
    monkeypatch.setattr(main_module, "SessionLocal", testing_session)
    monkeypatch.setattr(db_module, "SessionLocal", testing_session)
    monkeypatch.setattr(main_module.settings, "anthropic_api_key", None)
    monkeypatch.setattr(main_module.settings, "openai_api_key", None)
    monkeypatch.setattr(main_module.settings, "openai_base_url", None)
    # 自带角色有立绘,预转 WebP 的后台线程会在测试拆掉内存库之后还在读它
    monkeypatch.setattr(main_module, "prewarm", lambda session_factory: None)
    monkeypatch.setattr(main_module, "start_blob_copy", lambda session_factory: None)
    main_module.app.dependency_overrides.clear()

    yield lambda: TestClient(main_module.app)

    main_module.app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def snapshot(client: TestClient) -> dict:
    return {
        "personas": client.get("/api/personas").json(),
        "connections": client.get("/api/connections").json(),
        "cards": client.get("/api/tavern/cards").json(),
        "presets": client.get("/api/tavern/presets").json(),
    }


def test_first_start_seeds_every_resource_needed_for_offline_use(start_app):
    with start_app() as client:
        data = snapshot(client)
        health = client.get("/api/health")

    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert [(item["name"], item["is_active"]) for item in data["personas"]] == [
        ("旅行者", True)
    ]
    assert [item["name"] for item in data["connections"]] == ["Mock（本地测试）"]
    assert data["connections"][0]["is_active"] is True
    assert data["connections"][0]["model"] == "mock"
    assert sorted(item["name"] for item in data["cards"]) == ["Claude娘", "DeepSeek娘", "GPT娘", "Gemini娘", "千问娘"]
    assert all(item["has_avatar"] for item in data["cards"])
    assert [item["name"] for item in data["presets"]] == ["默认预设"]


def test_bundled_card_comes_with_its_sprite_pack(start_app):
    with start_app() as client:
        card = next(c for c in client.get("/api/tavern/cards").json() if c["name"] == "DeepSeek娘")
        bound = client.get(f"/api/tavern/cards/{card['id']}/sprite-packs").json()
        packs = client.get("/api/sprite-packs").json()
        sprites = client.get(f"/api/tavern/cards/{card['id']}/sprites").json()
        image = client.get(f"/api/sprite-packs/{bound['current']}/sprites/{sprites[0]['id']}/image")
        preset = client.get("/api/tavern/presets").json()[0]

    assert sorted((p["name"], p["sprite_count"], p["card_count"]) for p in packs) == [
        ("Claude娘 · 礼裙", 10, 1),
        ("DeepSeek娘 · 女仆 v2", 10, 1),
        ("GPT娘 · 白龙长裙", 15, 1),
        ("Gemini娘 · 星空礼装", 15, 1),
        ("千问娘 · 青花汉服", 15, 1),
    ]
    mine = next(p for p in packs if p["name"] == "DeepSeek娘 · 女仆 v2")
    assert bound["pack_ids"] == [mine["id"]]
    assert bound["current"] == mine["id"]
    # 排第一的是默认表情;脸的位置随包带着,首启不用再找
    assert sprites[0]["label"] == "微笑"
    assert all(s["face_scan"] and s["face_scan"].get("face") for s in sprites)
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/webp"
    # 默认预设带着世界书和立绘指令,自带角色开箱就能换表情
    enabled = [o["identifier"] for o in preset["prompt_order"][0]["order"] if o["enabled"]]
    assert {"worldInfoBefore", "worldInfoAfter", "anima_sprite"} <= set(enabled)


def test_bundled_sprites_go_only_into_the_file_store(start_app):
    """自带角色的立绘和上传的一样,只进文件仓库,库里的原件列留空"""
    from sqlalchemy import text

    with start_app() as client:
        client.get("/api/health")
    with db_module.SessionLocal() as s:
        rows = s.execute(text("SELECT image IS NULL, image_sha FROM pack_sprites")).all()
    assert len(rows) == 65
    assert all(empty and sha for empty, sha in rows)


def test_restarting_app_is_idempotent_and_preserves_user_edits(start_app):
    with start_app() as client:
        first = snapshot(client)
        persona_id = first["personas"][0]["id"]
        response = client.patch(
            f"/api/personas/{persona_id}", json={"description": "用户修改后的描述"}
        )
        assert response.status_code == 200

    with start_app() as client:
        second = snapshot(client)

    assert {key: len(value) for key, value in second.items()} == {
        "personas": 1,
        "connections": 1,
        "cards": 5,
        "presets": 1,
    }
    assert second["personas"][0]["id"] == persona_id
    assert second["personas"][0]["description"] == "用户修改后的描述"


def test_environment_connections_are_seeded_once_and_real_connection_is_preferred(
    start_app, monkeypatch
):
    monkeypatch.setattr(main_module.settings, "anthropic_api_key", "anthropic-test-key")
    monkeypatch.setattr(main_module.settings, "openai_api_key", "openai-test-key")
    monkeypatch.setattr(main_module.settings, "openai_base_url", "https://relay.test/v1")

    with start_app() as client:
        first = client.get("/api/connections").json()
    with start_app() as client:
        second = client.get("/api/connections").json()

    assert [item["name"] for item in first] == [
        "Mock（本地测试）",
        "Anthropic（来自 .env）",
        "OpenAI（来自 .env）",
    ]
    assert [item["id"] for item in second] == [item["id"] for item in first]
    assert [item["name"] for item in first if item["is_active"]] == ["OpenAI（来自 .env）"]
    assert first[-1]["base_url"] == "https://relay.test/v1"
    assert all(item["has_api_key"] for item in first[1:])
    assert "anthropic-test-key" not in str(first)
    assert "openai-test-key" not in str(first)


def test_deleted_bundled_cards_are_recreated_without_overwriting_existing_preset(start_app):
    """库里一张卡都不剩才重新种(删掉一张、另一张还在,不补)"""
    with start_app() as client:
        cards = client.get("/api/tavern/cards").json()
        preset = client.get("/api/tavern/presets").json()[0]
        for card in cards:
            assert client.delete(f"/api/tavern/cards/{card['id']}").status_code == 204

    with start_app() as client:
        again = client.get("/api/tavern/cards").json()
        presets = client.get("/api/tavern/presets").json()

    assert sorted(c["name"] for c in again) == ["Claude娘", "DeepSeek娘", "GPT娘", "Gemini娘", "千问娘"]
    assert not {c["id"] for c in again} & {c["id"] for c in cards}
    assert len(presets) == 1
    assert presets[0]["id"] == preset["id"]


def test_one_deleted_bundled_card_is_not_brought_back(start_app):
    with start_app() as client:
        card = next(c for c in client.get("/api/tavern/cards").json() if c["name"] == "DeepSeek娘")
        assert client.delete(f"/api/tavern/cards/{card['id']}").status_code == 204

    with start_app() as client:
        cards = client.get("/api/tavern/cards").json()

    assert sorted(c["name"] for c in cards) == ["Claude娘", "GPT娘", "Gemini娘", "千问娘"]


def test_recreated_bundled_cards_reuse_the_existing_sprite_packs(start_app):
    with start_app() as client:
        cards = client.get("/api/tavern/cards").json()
        packs = {p["name"]: p["id"] for p in client.get("/api/sprite-packs").json()}
        for card in cards:
            assert client.delete(f"/api/tavern/cards/{card['id']}").status_code == 204

    with start_app() as client:
        new_cards = client.get("/api/tavern/cards").json()
        packs_after = {p["name"]: p["id"] for p in client.get("/api/sprite-packs").json()}
        bound = {c["name"]: client.get(f"/api/tavern/cards/{c['id']}/sprite-packs").json()["current"] for c in new_cards}

    assert packs_after == packs
    assert bound == {
        "Claude娘": packs["Claude娘 · 礼裙"],
        "DeepSeek娘": packs["DeepSeek娘 · 女仆 v2"],
        "Gemini娘": packs["Gemini娘 · 星空礼装"],
        "GPT娘": packs["GPT娘 · 白龙长裙"],
        "千问娘": packs["千问娘 · 青花汉服"],
    }


def test_bundled_backgrounds_and_music_are_ready_on_first_start(start_app):
    """自带的背景(现代日常、校园)和三个默认音乐包首启就在场景包里,自带角色各挂一个音乐包,文件都能取"""
    with start_app() as client:
        packs = {p["name"]: p for p in client.get("/api/scene-packs").json()}
        cards = {c["name"]: c["id"] for c in client.get("/api/tavern/cards").json()}
        bound = {name: client.get(f"/api/tavern/cards/{cid}/scene-packs").json() for name, cid in cards.items()}
        daily = packs["现代日常"]["id"]
        assets = client.get(f"/api/scene-packs/{daily}/assets").json()
        image = client.get(f"/api/scene-packs/{daily}/assets/{assets[0]['id']}/file")
        music = packs["AnimaVN-默认音乐包A · 钢琴流行"]["id"]
        track = next(a for a in client.get(f"/api/scene-packs/{music}/assets").json() if a["kind"] == "bgm")
        audio = client.get(f"/api/scene-packs/{music}/assets/{track['id']}/file")

    assert {
        "现代日常",
        "校园",
        "AnimaVN-默认音乐包A · 钢琴流行",
        "AnimaVN-默认音乐包B · 八音盒治愈",
        "AnimaVN-默认音乐包C · 爵士都市",
    } <= set(packs)
    assert len(assets) == 22
    assert image.status_code == 200 and image.headers["content-type"].startswith("image/")
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/mpeg"
    music_of = {"DeepSeek娘": "A · 钢琴流行", "Claude娘": "B · 八音盒治愈", "Gemini娘": "C · 爵士都市", "GPT娘": "B · 八音盒治愈", "千问娘": "C · 爵士都市"}
    for name, scenes in bound.items():
        assert scenes["bg"] == [daily], name
        assert scenes["bgm"] == [packs[f"AnimaVN-默认音乐包{music_of[name]}"]["id"]], name
