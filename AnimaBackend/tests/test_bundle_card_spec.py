"""角色包里的卡照卡原来的规格写:V2 的卡打包再导回来还是 V2,V3 的还是 V3(以前一律写成 chara_card_v3)。

spec_version 跟着 spec:V3 配 3.0,其余配 2.0(包里的卡都是「字段放在 data 里」的 V2 样子)。
库是 tests/bundle_seed.py 那份,主卡和状态卡默认是 chara_card_v2。
"""

import json
import zipfile
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.bundle import collect, read, restore, write
from app.db import Base
from app.models import TavernCard
from tests.bundle_seed import seed


@pytest.fixture
def db() -> Iterator[Session]:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture(autouse=True)
def export_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(write, "TMP_DIR", tmp_path / "export-tmp")


def _unzip(bundle, tmp_path):
    path = tmp_path / "out.zip"
    write.write_zip(bundle, path)
    folder = tmp_path / "out"
    with zipfile.ZipFile(path) as zf:
        zf.extractall(folder)
    return folder


@pytest.mark.parametrize(
    ("spec", "version"),
    [("chara_card_v2", "2.0"), ("chara_card_v3", "3.0"), ("chara_card_v1", "2.0")],
)
def test_包里的卡照原来的规格写_导回来规格不变(db, tmp_path, spec, version):
    ids = seed(db)
    for key in ("main", "state"):
        db.get(TavernCard, ids[key]).spec = spec
    db.commit()

    folder = _unzip(collect.collect_card(db, ids["main"], exclude=[], with_preset=False), tmp_path)
    manifest = read.read_manifest(folder)
    m = json.loads((folder / "animavn.json").read_text("utf-8"))
    for c in m["cards"]:
        body = json.loads((folder / c["file"]).read_text("utf-8"))
        assert (body["spec"], body["spec_version"]) == (spec, version)

    created = restore.restore_bundle(db, folder, manifest, with_preset=False)
    db.commit()
    assert [db.get(TavernCard, cid).spec for cid in created.cards] == [spec, spec]


def test_spec_是空的按V2写(db, tmp_path):
    ids = seed(db)
    db.get(TavernCard, ids["main"]).spec = ""
    db.commit()
    folder = _unzip(collect.collect_card(db, ids["main"], exclude=[], with_preset=False), tmp_path)
    m = json.loads((folder / "animavn.json").read_text("utf-8"))
    body = json.loads((folder / m["cards"][0]["file"]).read_text("utf-8"))
    assert (body["spec"], body["spec_version"]) == ("chara_card_v2", "2.0")
