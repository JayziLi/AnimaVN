"""MiniMax 原生语音接口(/v1/t2a_v2、/v1/get_voice)引擎,以及连接、音色列表、情绪。全部 httpx.MockTransport"""

import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.tts import _clean_url
from app.tts import minimax as mm
from app.tts.base import TTSError, VoiceSpec
from app.tts.minimax import MiniMaxEngine, emotion_for
from app.tts.registry import reset_engines

BASE = "https://api.minimaxi.com"
KEY = "sk-minimax-secret-777"
MP3 = b"ID3\x04\x00\x00" + b"\x00" * 20
OK = {"status_code": 0, "status_msg": "success"}
VOICES = {
    "system_voice": [
        {"voice_id": "female-shaonv", "voice_name": "少女音色", "description": []},
        {"voice_id": "Japanese_DecisivePrincess", "voice_name": "Decisive Princess"},
    ],
    "voice_cloning": [{"voice_id": "my-clone-01", "description": []}],
    "voice_generation": None,
    "base_resp": OK,
}


def spec(voice="female-shaonv", speed=1.0, lang="zh", **params) -> VoiceSpec:
    return VoiceSpec(
        gpt_weights="", sovits_weights="", ref_path="", prompt_text="", text_lang=lang, speed=speed, params={"voice": voice, **params}
    )


class FakeMiniMax:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.tts: httpx.Response | Exception | None = None
        self.voices: httpx.Response | Exception | None = None

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        is_voices = req.url.path.endswith("/get_voice")
        reply = self.voices if is_voices else self.tts
        if isinstance(reply, Exception):
            raise reply
        if reply is not None:
            return reply
        if is_voices:
            return httpx.Response(200, json=VOICES)
        return httpx.Response(200, json={"data": {"audio": MP3.hex(), "status": 2}, "base_resp": OK})

    def body(self, i=-1) -> dict:
        return json.loads(self.requests[i].content)


@pytest.fixture
def fake(monkeypatch):
    f = FakeMiniMax()
    monkeypatch.setattr(mm, "make_tts_client", lambda base_url, timeout, **kw: httpx.AsyncClient(transport=httpx.MockTransport(f.handler)))
    reset_engines()
    yield f
    reset_engines()


def run(coro):
    return asyncio.run(coro)


def engine(base=BASE, model="speech-2.8-hd", key=KEY):
    return MiniMaxEngine(base, model, key)


# ── 引擎 ─────────────────────────────────────────────


def test_synthesize_posts_native_body_and_decodes_hex(fake):
    data, mime = run(engine().synthesize("你好呀", spec(speed=1.2)))
    assert (data, mime) == (MP3, "audio/mpeg")
    req = fake.requests[-1]
    assert str(req.url) == "https://api.minimaxi.com/v1/t2a_v2"
    assert req.headers["authorization"] == f"Bearer {KEY}"
    body = fake.body()
    assert body["model"] == "speech-2.8-hd"
    assert body["text"] == "你好呀"
    assert body["stream"] is False
    assert body["output_format"] == "hex"
    assert body["voice_setting"] == {"voice_id": "female-shaonv", "speed": 1.2, "vol": 1, "pitch": 0}
    assert body["language_boost"] == "Chinese"
    assert body["audio_setting"]["format"] == "mp3"


def test_default_model_when_empty(fake):
    run(MiniMaxEngine(BASE, "", KEY).synthesize("你好", spec()))
    assert fake.body()["model"] == mm.DEFAULT_MODEL


@pytest.mark.parametrize(("lang", "boost"), [("ja", "Japanese"), ("en", "English"), ("yue", "Chinese,Yue"), ("ko", "Korean"), ("xx", "auto")])
def test_language_boost_follows_voice_language(fake, lang, boost):
    assert engine().request_body("a", spec(lang=lang))["language_boost"] == boost


def test_emotion_goes_into_voice_setting_and_cache_key(fake):
    e = engine()
    with_emo, plain = spec(emotion="happy"), spec()
    assert e.request_body("嗨", with_emo)["voice_setting"]["emotion"] == "happy"
    assert "emotion" not in e.request_body("嗨", plain)["voice_setting"]
    assert e.cache_material("嗨", with_emo) != e.cache_material("嗨", plain)


def test_cache_material_has_no_key(fake):
    assert KEY not in json.dumps(engine().cache_material("嗨", spec()), ensure_ascii=False)


def test_business_error_shows_service_message(fake):
    fake.tts = httpx.Response(200, json={"base_resp": {"status_code": 1008, "status_msg": "insufficient balance"}})
    with pytest.raises(TTSError) as e:
        run(engine().synthesize("你好", spec()))
    assert e.value.status == 502
    assert "insufficient balance" in e.value.message


def test_bad_key_is_plain_words(fake):
    fake.tts = httpx.Response(200, json={"base_resp": {"status_code": 1004, "status_msg": "login fail"}})
    with pytest.raises(TTSError) as e:
        run(engine().synthesize("你好", spec()))
    assert e.value.status == 400
    assert "key 不对" in e.value.message


def test_http_error_shows_raw_text(fake):
    fake.tts = httpx.Response(500, text="upstream exploded")
    with pytest.raises(TTSError) as e:
        run(engine().synthesize("你好", spec()))
    assert "upstream exploded" in e.value.message


def test_success_without_audio_is_an_error(fake):
    fake.tts = httpx.Response(200, json={"data": {"audio": ""}, "base_resp": OK})
    with pytest.raises(TTSError):
        run(engine().synthesize("你好", spec()))


def test_list_voices_merges_system_and_cloned(fake):
    voices = run(engine().list_voices())
    assert voices == [
        {"id": "female-shaonv", "name": "少女音色", "group": "system"},
        {"id": "Japanese_DecisivePrincess", "name": "Decisive Princess", "group": "system"},
        {"id": "my-clone-01", "name": "my-clone-01", "group": "cloned"},
    ]
    assert fake.body() == {"voice_type": "all"}


def test_ping_lists_voices_and_counts(fake):
    e = engine()
    run(e.ping())
    assert e.last_voice_count == 3


def test_ping_with_bad_key(fake):
    fake.voices = httpx.Response(200, json={"base_resp": {"status_code": 2049, "status_msg": "invalid api key"}})
    with pytest.raises(TTSError) as e:
        run(engine().ping())
    assert "key 不对" in e.value.message


def test_cloud_service_has_no_remote_files(fake, tmp_path):
    with pytest.raises(TTSError):
        run(engine().reference_audio("x.wav"))
    with pytest.raises(TTSError):
        run(engine().download("x.wav", tmp_path / "x"))


# ── 情绪 ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("name", "emo"),
    [("开心", "happy"), ("难过", "sad"), ("哭", "sad"), ("生气", "angry"), ("害怕", "fearful"), ("厌恶", "disgusted"), ("惊讶", "surprised"), ("忧郁", "sad")],
)
def test_builtin_emotions_map_to_minimax(name, emo):
    assert emotion_for(name) == emo


def test_calm_unknown_and_empty_carry_no_emotion():
    assert emotion_for("平静") is None
    assert emotion_for("从没听过的表情") is None
    assert emotion_for(None) is None
    assert emotion_for("  ") is None


# ── 接口 ─────────────────────────────────────────────


def test_clean_url_default_and_tails():
    assert _clean_url("", "minimax") == "https://api.minimaxi.com"
    assert _clean_url("https://api.minimax.io/v1/", "minimax") == "https://api.minimax.io"
    assert _clean_url("https://api.minimax.io/v1/t2a_v2", "minimax") == "https://api.minimax.io"
    with pytest.raises(HTTPException):
        _clean_url("api.minimax.io", "minimax")


def make_conn(client: TestClient, **over) -> dict:
    r = client.post("/api/tts/connections", json={"name": "MiniMax", "api_type": "minimax", "api_key": KEY, **over})
    assert r.status_code == 200, r.text
    return r.json()


def make_voice(client: TestClient, conn_id: str, voice="female-shaonv", lang="zh") -> dict:
    r = client.post("/api/voices", json={"name": "少女音色", "connection_id": conn_id, "text_lang": lang, "params": {"voice": voice}})
    assert r.status_code == 200, r.text
    return r.json()


def test_connection_keeps_key_secret_and_defaults_url(client, fake):
    conn = make_conn(client)
    assert conn["base_url"] == "https://api.minimaxi.com"
    assert conn["has_api_key"] is True
    assert KEY not in client.get("/api/tts/connections").text


def test_connection_test_reports_voice_count(client, fake):
    conn = make_conn(client)
    r = client.post(f"/api/tts/connections/{conn['id']}/test")
    assert r.status_code == 200, r.text
    assert r.json()["route"] == "same"
    assert r.json()["voice_count"] == 3


def test_voices_endpoint_lists_for_minimax_only(client, fake):
    conn = make_conn(client)
    r = client.post(f"/api/tts/connections/{conn['id']}/voices")
    assert r.status_code == 200, r.text
    assert [v["id"] for v in r.json()["voices"]] == ["female-shaonv", "Japanese_DecisivePrincess", "my-clone-01"]
    gsv = client.post("/api/tts/connections", json={"name": "gsv", "base_url": "http://127.0.0.1:9880"}).json()
    assert client.post(f"/api/tts/connections/{gsv['id']}/voices").status_code == 400


def test_speak_sends_voice_and_mapped_emotion(client, fake):
    conn = make_conn(client)
    v = make_voice(client, conn["id"])
    r = client.post("/api/tts/speak", json={"profile_id": v["id"], "emotion": "开心", "text": "今天真好!"})
    assert r.status_code == 200, r.text
    assert r.content == MP3
    assert r.headers["content-type"] == "audio/mpeg"
    assert r.headers["x-tts-emo-mode"] == "style"
    assert fake.body()["voice_setting"] == {"voice_id": "female-shaonv", "speed": 1.0, "vol": 1, "pitch": 0, "emotion": "happy"}


def test_speak_without_known_emotion_sends_none(client, fake):
    conn = make_conn(client)
    v = make_voice(client, conn["id"], lang="ja")
    r = client.post("/api/tts/speak", json={"profile_id": v["id"], "emotion": "平静", "text": "こんにちは"})
    assert r.status_code == 200, r.text
    assert r.headers["x-tts-emo-mode"] == "none"
    assert "emotion" not in fake.body()["voice_setting"]
    assert fake.body()["language_boost"] == "Japanese"


def test_same_line_with_another_emotion_is_not_a_cache_hit(client, fake):
    conn = make_conn(client)
    v = make_voice(client, conn["id"])
    for emo, cache in (("开心", "miss"), ("开心", "hit"), ("难过", "miss")):
        r = client.post("/api/tts/speak", json={"profile_id": v["id"], "emotion": emo, "text": "同一句话"})
        assert r.headers["x-tts-cache"] == cache


def test_speak_needs_a_voice_name(client, fake):
    conn = make_conn(client)
    r = client.post("/api/voices", json={"name": "空的", "connection_id": conn["id"]})
    assert r.status_code == 200, r.text
    r = client.post("/api/tts/speak", json={"profile_id": r.json()["id"], "text": "你好"})
    assert r.status_code == 400
    assert "音色" in r.json()["detail"]


def test_voice_folder_cannot_hang_on_minimax():
    from app.importer.classify import voice_folder_targets

    out = voice_folder_targets(False, [{"id": "a", "name": "MiniMax", "api_type": "minimax"}])
    assert out[0]["usable"] is False
