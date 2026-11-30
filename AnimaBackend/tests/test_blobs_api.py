"""/api/blobs/<sha>:文件仓库里的文件按指纹出。"""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import images
from app.config import settings
from app.storage.blobs import sha_of, store

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + bytes(range(64))


def _sprite(client: TestClient, make_sprite_pack, data: bytes = PNG) -> dict:
    pack = make_sprite_pack()
    base = f"/api/sprite-packs/{pack['id']}/sprites"
    sprite = client.post(base, json={"label": "平静"}).json()
    return client.put(f"{base}/{sprite['id']}/image", files={"file": ("a.png", data, "image/png")}).json()


def _bgm(client: TestClient) -> dict:
    pack = client.post("/api/scene-packs", json={"name": "场景"}).json()
    base = f"/api/scene-packs/{pack['id']}/assets"
    bgm = client.post(base, json={"kind": "bgm", "label": "曲子"}).json()
    return client.put(f"{base}/{bgm['id']}/file", files={"file": ("a.mp3", MP3, "audio/mpeg")}).json()


def test_outputs_carry_the_sha_and_the_blob_url_serves_it(client: TestClient, make_sprite_pack):
    sprite = _sprite(client, make_sprite_pack)
    assert sprite["image_sha"] == sha_of(PNG)
    listed = client.get(f"/api/sprite-packs/{sprite['pack_id']}/sprites").json()
    assert listed[0]["image_sha"] == sha_of(PNG)

    got = client.get(f"/api/blobs/{sprite['image_sha']}")
    assert (got.status_code, got.content, got.headers["content-type"]) == (200, PNG, "image/png")
    assert got.headers["etag"] == f'"{sha_of(PNG)}"'
    assert "immutable" in got.headers["cache-control"]
    again = client.get(f"/api/blobs/{sprite['image_sha']}", headers={"If-None-Match": got.headers["etag"]})
    assert again.status_code == 304


def test_unknown_or_malformed_shas_are_404(client: TestClient):
    assert client.get(f"/api/blobs/{'0' * 64}").status_code == 404
    assert client.get("/api/blobs/..%2F..%2Fapp.db").status_code == 404
    assert client.get("/api/blobs/ABC").status_code == 404


def test_audio_supports_range_requests(client: TestClient):
    bgm = _bgm(client)
    assert bgm["data_sha"] == sha_of(MP3)
    part = client.get(f"/api/blobs/{bgm['data_sha']}", headers={"Range": "bytes=10-19"})
    assert part.status_code == 206
    assert part.content == MP3[10:20]
    assert part.headers["content-type"] == "audio/mpeg"
    # 曲子带 ?w= 不缩:照原样发
    assert client.get(f"/api/blobs/{bgm['data_sha']}?w=64").content == MP3


def test_a_missing_file_or_the_switch_off_reads_the_database(client: TestClient, make_sprite_pack, monkeypatch):
    # 开关关着时上传的(或者瘦身前的老行)库里才有原件;开着时上传的只在仓库里
    monkeypatch.setattr(settings, "storage_files", False)
    sha = _sprite(client, make_sprite_pack)["image_sha"]
    monkeypatch.setattr(settings, "storage_files", True)
    path = store().path(sha, "image/png")
    path.write_bytes(b"tampered")
    monkeypatch.setattr(settings, "storage_files", False)
    assert client.get(f"/api/blobs/{sha}").content == PNG
    monkeypatch.setattr(settings, "storage_files", True)
    path.unlink()
    assert client.get(f"/api/blobs/{sha}").content == PNG


@pytest.mark.skipif(images.cv2 is None, reason="没装 OpenCV")
def test_images_shrink_with_w(client: TestClient, make_sprite_pack):
    import cv2

    ok, buf = cv2.imencode(".png", np.full((60, 200, 3), 128, np.uint8) + np.arange(200, dtype=np.uint8)[None, :, None])
    assert ok
    sha = _sprite(client, make_sprite_pack, buf.tobytes())["image_sha"]
    small = client.get(f"/api/blobs/{sha}?w=50")
    assert small.headers["content-type"] == "image/webp"
    assert small.headers["etag"] == f'"{sha}.w50"'
    decoded = cv2.imdecode(np.frombuffer(small.content, np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded.shape[1] == 50


SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>fetch("/api/connections")</script></svg>'
HTML = b"<html><body><script>fetch('/api/connections')</script></body></html>"


@pytest.mark.parametrize("switch", [True, False])
def test_库里以前存进来的网页和SVG_只当下载文件发_不在本站地址下当网页打开(client: TestClient, monkeypatch, switch):
    """修之前从别人改过的角色包导进来的行:类型列是 text/html、image/svg+xml。四个出文件的接口都不能照它发"""
    from app.db import get_db
    from app.main import app
    from app.models import CgAsset, CgPack, PackSprite, SceneAsset, ScenePack, SpritePack
    from app.storage import refs

    monkeypatch.setattr(settings, "storage_files", switch)  # 文件在仓库里 / 只在库里,两条出文件的路都要兜住
    gen = app.dependency_overrides[get_db]()
    db = next(gen)
    sp, sc, cg = SpritePack(name="立绘"), ScenePack(name="场景"), CgPack(name="CG")
    db.add_all([sp, sc, cg])
    db.flush()
    sprite = PackSprite(pack_id=sp.id, label="平静", mime="image/svg+xml")
    bg = SceneAsset(pack_id=sc.id, kind="bg", label="港口", mime="text/html")
    pic = CgAsset(pack_id=cg.id, label="花火", mime="text/html")
    db.add_all([sprite, bg, pic])
    db.flush()
    refs.save(refs.SPRITE, sprite, SVG, "image/svg+xml", db)
    refs.save(refs.SCENE_ASSET, bg, HTML, "text/html", db)
    refs.save(refs.CG_ASSET, pic, HTML, "text/html", db)
    db.commit()
    urls = [
        f"/api/blobs/{sha_of(SVG)}",
        f"/api/blobs/{sha_of(SVG)}?w=64",
        f"/api/blobs/{sha_of(HTML)}",
        f"/api/sprite-packs/{sp.id}/sprites/{sprite.id}/image",
        f"/api/sprite-packs/{sp.id}/sprites/{sprite.id}/image?w=256",
        f"/api/scene-packs/{sc.id}/assets/{bg.id}/file",
        f"/api/scene-packs/{sc.id}/assets/{bg.id}/file?w=256",
        f"/api/cg-packs/{cg.id}/assets/{pic.id}/file",
    ]
    gen.close()
    for url in urls:
        got = client.get(url)
        assert got.status_code == 200, url
        assert got.headers["content-type"] == "application/octet-stream", url
        assert got.headers["content-disposition"] == "attachment", url
        assert got.headers["x-content-type-options"] == "nosniff", url


def test_正常的图和曲子照原来的类型发_不变成下载(client: TestClient, make_sprite_pack):
    sprite = _sprite(client, make_sprite_pack)
    for url in (f"/api/blobs/{sprite['image_sha']}", f"/api/sprite-packs/{sprite['pack_id']}/sprites/{sprite['id']}/image"):
        got = client.get(url)
        assert got.headers["content-type"] == "image/png" and "content-disposition" not in got.headers
    bgm = _bgm(client)
    got = client.get(f"/api/scene-packs/{bgm['pack_id']}/assets/{bgm['id']}/file")
    assert got.headers["content-type"] == "audio/mpeg" and "content-disposition" not in got.headers
