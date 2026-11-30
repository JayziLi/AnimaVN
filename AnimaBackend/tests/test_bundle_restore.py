"""角色包恢复(第 3 步 A2):读清单、校验(app/bundle/read.py),照清单建新行、全部换新编号(restore.py)。

A1 那个库导出 → 解开 → 恢复进同一个库 → 用「去掉编号和名字后缀的规范形」(app/bundle/canon.py)比较原卡组和新卡组。
"""

import json
import zipfile
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import bindings
from app.bundle import canon, collect, read, restore, write
from app.db import Base
from app.models import (
    AppSetting,
    CardState,
    CgPack,
    PackSprite,
    PromptPreset,
    ScenePack,
    SpritePack,
    TavernCard,
    VoiceProfile,
    WordRecord,
)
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


def _unzip(archive, tmp_path, name="out"):
    path = tmp_path / f"{name}.zip"
    write.write_zip(archive, path)
    folder = tmp_path / name
    with zipfile.ZipFile(path) as zf:
        zf.extractall(folder)
    return folder


def test_round_trip_into_the_same_library_is_identical_up_to_ids_and_name_suffixes(db, tmp_path, no_voice_dedupe):
    ids = seed(db)
    before = canon.canonical(db, ids["main"])
    folder = _unzip(collect.collect_card(db, ids["main"], exclude=[], with_preset=True), tmp_path)
    manifest = read.read_manifest(folder)
    created = restore.restore_bundle(db, folder, manifest, with_preset=True)
    db.commit()

    assert len(created.cards) == 2 and len(created.sprite_packs) == 1 and len(created.scene_packs) == 1
    assert len(created.cg_packs) == 1 and len(created.presets) == 1 and len(created.state_groups) == 1
    assert set(created.cards).isdisjoint({ids["main"], ids["state"]})
    new_main = created.main_card
    after = canon.canonical(db, new_main)
    assert after == before

    # 卡名撞了也原样保留(照酒馆);包和预设的名字照旧接「 2」
    assert [db.get(TavernCard, c).name for c in created.cards] == ["刻晴", "刻晴"]
    assert db.get(SpritePack, created.sprite_packs[0]).name == "刻晴 · 玉衡星 2"
    assert db.get(PromptPreset, created.presets[0]).name == "刻晴 DeepSeek 2"
    # 小记号不留在库里
    assert "animavn" not in db.get(TavernCard, new_main).extensions
    # 预设绑到新卡,原来的绑定不动
    cards = db.get(AppSetting, "preset.bindings").value["cards"]
    assert cards[new_main] == created.presets[0] and cards[created.cards[1]] == created.presets[0]
    assert cards[ids["main"]] == ids["preset"]
    # 旧绑定表也写了一份
    assert bindings.primary(db, new_main, bindings.SPRITE) == created.sprite_packs[0]
    # 声音也另建了一个,绑成新卡的主声音(第 4 步);语音服务在另一台电脑:路径空着、等放过去
    assert len(created.voices) == 1 and created.voices[0] != ids["voice"]
    assert bindings.primary(db, new_main, bindings.VOICE) == created.voices[0]
    voice = db.get(VoiceProfile, created.voices[0])
    assert voice.name == "刻晴声音 2" and voice.connection_id == ids["tts"] and voice.files_at == "pending"
    assert voice.gpt_weights == "" and voice.gpt_sha == db.get(VoiceProfile, ids["voice"]).gpt_sha


def test_round_trip_twice_counts_names_up(db, tmp_path):
    ids = seed(db)
    for i in range(2):
        folder = _unzip(collect.collect_card(db, ids["main"], exclude=[], with_preset=False), tmp_path, f"b{i}")
        created = restore.restore_bundle(db, folder, read.read_manifest(folder), with_preset=False)
        db.commit()
        assert created.presets == []
    names = sorted(db.scalars(select(SpritePack.name)).all())
    assert names == ["刻晴 · 玉衡星", "刻晴 · 玉衡星 2", "刻晴 · 玉衡星 3"]
    assert db.scalar(select(func.count()).select_from(PromptPreset)) == 2


def test_exported_without_some_packs_restores_without_them(db, tmp_path):
    ids = seed(db)
    before = canon.canonical(db, ids["main"], exclude={f"cg:{ids['cg_pack']}"})
    folder = _unzip(collect.collect_card(db, ids["main"], exclude=[f"cg:{ids['cg_pack']}"], with_preset=True), tmp_path)
    created = restore.restore_bundle(db, folder, read.read_manifest(folder), with_preset=True)
    db.commit()
    assert created.cg_packs == []
    assert canon.canonical(db, created.main_card) == before


def test_restore_single_pack_with_word_records(db, tmp_path):
    ids = seed(db)
    before = canon.pack_canonical(db, "scene", ids["scene_pack"])
    folder = _unzip(collect.collect_pack(db, "scene", ids["scene_pack"]), tmp_path)
    created = restore.restore_pack(db, folder, read.read_pack(folder))
    db.commit()
    assert len(created.scene_packs) == 1
    assert canon.pack_canonical(db, "scene", created.scene_packs[0]) == before

    folder = _unzip(collect.collect_pack(db, "sprite", ids["sprite_pack"]), tmp_path, "sp")
    created = restore.restore_pack(db, folder, read.read_pack(folder))
    db.commit()
    new = created.sprite_packs[0]
    assert canon.pack_canonical(db, "sprite", new) == canon.pack_canonical(db, "sprite", ids["sprite_pack"])
    rec = db.scalar(select(WordRecord).where(WordRecord.list_ref == f"pack:{new}"))
    assert rec.word == "开心" and db.get(PackSprite, rec.item).label == "微笑" and rec.item != ids["s1"]


def test_builtin_word_records_only_fill_gaps(db, tmp_path):
    ids = seed(db)
    db.add(WordRecord(list_ref="builtin", word="笑嘻嘻", item="开心", source="model"))
    db.commit()
    folder = _unzip(collect.collect_card(db, ids["lonely"], exclude=[], with_preset=True), tmp_path)
    m = json.loads((folder / "animavn.json").read_text("utf-8"))
    m["word_records"].append({"list": "builtin", "word": "哼", "item": "生气", "source": "model", "guessed": False,
                              "unstable": False, "score": None})
    (folder / "animavn.json").write_text(json.dumps(m, ensure_ascii=False), "utf-8")
    created = restore.restore_bundle(db, folder, read.read_manifest(folder), with_preset=True)
    db.commit()
    assert db.scalar(select(func.count()).select_from(WordRecord).where(WordRecord.list_ref == "builtin")) == 2
    assert len(created.word_records) == 1
    assert db.get(TavernCard, created.main_card).name == "路人"
    assert db.get(CardState, created.main_card) is None


# ── 校验 ──


def _bundle_folder(db, tmp_path):
    ids = seed(db)
    return _unzip(collect.collect_card(db, ids["main"], exclude=[], with_preset=True), tmp_path), ids


def _edit(folder, fn):
    m = json.loads((folder / "animavn.json").read_text("utf-8"))
    fn(m)
    (folder / "animavn.json").write_text(json.dumps(m, ensure_ascii=False), "utf-8")


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda m: m.update(format="other"), "不是 AnimaVN 角色包"),
        (lambda m: m.update(version=2), "新版"),
        (lambda m: m["cards"][0].update(file="../../evil.json"), "路径不安全"),
        (lambda m: m["cards"][0].update(file="C:/evil.json"), "路径不安全"),
        (lambda m: m["cards"][0].update(avatar="assets/missing.png"), "缺文件"),
        (lambda m: m.update(main_card="nope"), "主卡"),
        (lambda m: m["packs"][0].update(kind="music"), "不认识"),
    ],
)
def test_bad_manifests_are_refused(db, tmp_path, change, message):
    folder, _ = _bundle_folder(db, tmp_path)
    _edit(folder, change)
    with pytest.raises(read.BundleError, match=message):
        read.read_manifest(folder)


def test_a_pack_item_pointing_at_a_missing_file_is_refused(db, tmp_path):
    folder, ids = _bundle_folder(db, tmp_path)
    pack = folder / "packs" / ids["sprite_pack"] / "pack.json"
    data = json.loads(pack.read_text("utf-8"))
    data["items"][0]["file"] = "assets/" + "0" * 64 + ".png"
    pack.write_text(json.dumps(data), "utf-8")
    with pytest.raises(read.BundleError, match="缺文件"):
        read.read_manifest(folder)


def test_nothing_is_written_when_restore_fails_halfway(db, tmp_path):
    folder, ids = _bundle_folder(db, tmp_path)
    counts = {m: db.scalar(select(func.count()).select_from(m)) for m in (TavernCard, SpritePack, ScenePack, CgPack)}
    manifest = read.read_manifest(folder)
    manifest.data["state_group"]["states"][0]["card"] = "missing-card"
    with pytest.raises(read.BundleError):
        restore.restore_bundle(db, folder, manifest, with_preset=True)
    db.rollback()
    assert counts == {m: db.scalar(select(func.count()).select_from(m)) for m in (TavernCard, SpritePack, ScenePack, CgPack)}


@pytest.mark.parametrize("what", ["effect", "parts", "pairing", "pref", "avatar"])
def test_the_canonical_form_notices_a_difference(db, tmp_path, what):
    """规范形别比得太松:导回来以后改一处,就对不上"""
    from app.models import AssetBinding, CardPref, PairingRow

    ids = seed(db)
    before = canon.canonical(db, ids["main"])
    folder = _unzip(collect.collect_card(db, ids["main"], exclude=[], with_preset=True), tmp_path)
    created = restore.restore_bundle(db, folder, read.read_manifest(folder), with_preset=True)
    db.commit()
    new = created.main_card
    if what == "effect":
        row = db.scalar(select(PackSprite).where(PackSprite.pack_id == created.sprite_packs[0], PackSprite.label == "微笑"))
        row.effect = {"motion": "shake", "bubble": None, "sound": None}
    elif what == "parts":
        db.scalar(select(AssetBinding).where(AssetBinding.card_id == new, AssetBinding.kind == "scene")).parts = "bg"
    elif what == "pairing":
        cell = db.scalar(select(PairingRow).where(PairingRow.value.is_not(None), PairingRow.item.not_in([ids["s1"], ids["s2"]])))
        cell.value = None
    elif what == "pref":
        db.get(CardPref, (new, "plugin.imagegen")).value = {"look": "blue hair"}
    elif what == "avatar":
        from tests.bundle_seed import data_url, png

        db.get(TavernCard, new).avatar = data_url(png("别的"))
    db.commit()
    assert canon.canonical(db, new) != before


# ── 别人改过的包(手改的、别的工具做的):文件类型按文件头认,写歪的字段洗掉 ──

SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>fetch("/api/connections")</script></svg>'
HTML = b"<html><body><script>fetch('/api/connections')</script></body></html>"


def _edit_pack(folder, key, fn):
    path = folder / "packs" / key / "pack.json"
    data = json.loads(path.read_text("utf-8"))
    fn(data)
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")


def _asset(folder, name, data) -> str:
    (folder / "assets" / name).write_bytes(data)
    return f"assets/{name}"


def _labels(db, model, pack_id) -> dict:
    return {r.label: r for r in db.scalars(select(model).where(model.pack_id == pack_id))}


def test_包里写的文件类型不算数_按文件头重新认_带脚本的SVG和网页不进仓库(db, tmp_path):
    from app.models import Blob, CgAsset, SceneAsset
    from app.storage.blobs import sha_of, store

    folder, ids = _bundle_folder(db, tmp_path)
    svg = _asset(folder, "evil.png", SVG)
    html = _asset(folder, "evil.jpg", HTML)

    def sprites(p):
        smile, angry = p["items"]
        smile.update(mime="image/svg+xml", file=svg)
        angry.update(mime="image/webp")  # 文件其实是 PNG

    def scenes(p):
        by = {i["label"]: i for i in p["items"]}
        by["港口"].update(mime="text/html", file=html)
        by["日常"].update(mime="text/html")  # 文件其实是 MP3(ID3 开头)

    def cgs(p):
        comp = next(i for i in p["items"] if not i.get("parent_id"))
        variant = next(i for i in p["items"] if i.get("parent_id"))
        # 两行指着同一个文件、清单里写的类型不一样:第二行走「这个文件已经读过」那条路
        variant.update(mime="text/html", file=comp["file"])

    _edit_pack(folder, ids["sprite_pack"], sprites)
    _edit_pack(folder, ids["scene_pack"], scenes)
    _edit_pack(folder, ids["cg_pack"], cgs)
    created = restore.restore_bundle(db, folder, read.read_manifest(folder), with_preset=False)
    db.commit()

    sp = _labels(db, PackSprite, created.sprite_packs[0])
    assert (sp["微笑"].mime, sp["微笑"].image_sha) == (None, None)  # 认不出:这一行照样建,当它还没有图
    assert sp["生气"].mime == "image/png"
    sc = _labels(db, SceneAsset, created.scene_packs[0])
    assert (sc["港口"].mime, sc["港口"].data_sha) == (None, None)
    assert sc["港口"].bgm_id == sc["日常"].id  # 引用不断
    assert sc["日常"].mime == "audio/mpeg"
    cg = db.scalars(select(CgAsset).where(CgAsset.pack_id == created.cg_packs[0])).all()
    assert [a.mime for a in cg] == ["image/png", "image/png"]
    # 带脚本的两个文件没放进仓库,blobs 表里也没有
    for bad in (SVG, HTML):
        assert db.get(Blob, sha_of(bad)) is None
        assert list(store().root.glob(f"*/{sha_of(bad)}.*")) == []
    # 正常的文件,blobs 表里登记的是认出来的类型
    assert db.get(Blob, sp["生气"].image_sha).mime == "image/png"
    # 报告里立绘包、场景包各说一句(各有 1 个);CG 包那两行都认得出,不提
    unreadable = [line for line in created.lines if "认不出格式" in line]
    assert len(unreadable) == 2 and all(";1 个文件" in line for line in unreadable)
    assert not any("CG 包" in line for line in unreadable)


def test_单包里写的文件类型也按文件头认(db, tmp_path):
    ids = seed(db)
    folder = _unzip(collect.collect_pack(db, "sprite", ids["sprite_pack"]), tmp_path)
    pack = folder / "pack.json"
    data = json.loads(pack.read_text("utf-8"))
    data["items"][0].update(mime="text/html", file=_asset(folder, "evil.png", HTML))
    pack.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    created = restore.restore_pack(db, folder, read.read_pack(folder))
    db.commit()
    sp = _labels(db, PackSprite, created.sprite_packs[0])
    assert (sp["微笑"].mime, sp["微笑"].image_sha) == (None, None)
    assert sp["生气"].mime == "image/png"


def test_包里素材的字段写歪了_导进来以后列表照样读得出(db, tmp_path):
    from app.api.cg_packs import asset_out
    from app.api.scenes import _asset_out
    from app.api.sprites import _out
    from app.models import CgAsset, SceneAsset, SpritePackLayout

    folder, ids = _bundle_folder(db, tmp_path)

    def sprites(p):
        smile, angry = p["items"]
        smile.update(label="【微笑】<x>", aliases=[1, "ok", "【ok】", " ", "smile"], description=None, sort="x",
                     enabled="yes", effect={"motion": "m" * 200, "bubble": "heart"}, face_scan=[1, 2, 3])
        angry.update(label=5, aliases="abc", effect="hop", face_scan={"face": None})
        p["pack"]["description"] = 3
        p["layouts"][0].update(zoom="big", auto="no")

    def scenes(p):
        by = {i["label"]: i for i in p["items"]}
        by["港口"].update(focus_x="中间", forms=["普通", 3], aliases={"a": 1}, size=1.5, sort=10**30)
        by["远山"].update(kind="music")  # 不认识的种类:这一行不建

    def cgs(p):
        comp = next(i for i in p["items"] if not i.get("parent_id"))
        comp.update(forms="普通", enabled=None, sort=None)
        p["pack"]["generated"] = "yes"

    _edit_pack(folder, ids["sprite_pack"], sprites)
    _edit_pack(folder, ids["scene_pack"], scenes)
    _edit_pack(folder, ids["cg_pack"], cgs)
    created = restore.restore_bundle(db, folder, read.read_manifest(folder), with_preset=False)
    db.commit()

    # 列表接口用的那几个转换都不抛错(修之前这里是 ValidationError,接口 500)
    sp = {o.label: o for o in map(_out, db.scalars(select(PackSprite).where(PackSprite.pack_id == created.sprite_packs[0])))}
    assert set(sp) == {"微笑x", "表情"}
    smile = sp["微笑x"]
    assert (smile.aliases, smile.description, smile.sort, smile.enabled, smile.face_scan) == (["ok", "smile"], "", 0, True, None)
    assert (smile.effect.motion, smile.effect.bubble, smile.effect.sound) == (None, "heart", None)
    assert (sp["表情"].aliases, sp["表情"].effect, sp["表情"].face_scan) == ([], None, {"face": None})
    assert db.get(SpritePack, created.sprite_packs[0]).description == ""
    layout = db.get(SpritePackLayout, created.sprite_packs[0])
    assert (layout.zoom, layout.auto) == (1.0, True)

    sc = {o.label: o for o in map(_asset_out, db.scalars(select(SceneAsset).where(SceneAsset.pack_id == created.scene_packs[0])))}
    assert set(sc) == {"港口", "日常"}
    assert (sc["港口"].focus_x, sc["港口"].forms, sc["港口"].aliases, sc["港口"].size, sc["港口"].sort) == (50, ["普通"], [], 0, 0)
    cg = [asset_out(a) for a in db.scalars(select(CgAsset).where(CgAsset.pack_id == created.cg_packs[0]))]
    comp = next(a for a in cg if a.parent_id is None)
    assert (comp.forms, comp.enabled, comp.sort) == ([], True, 0)
    assert db.get(CgPack, created.cg_packs[0]).generated is False
    assert any("种类不认识" in line for line in created.lines)
    assert any("字段不对" in line for line in created.lines)


def test_摆法的小数写成特别大的整数_导入不报错_超出范围的用默认值(db, tmp_path):
    from app.models import SpritePackLayout

    folder, ids = _bundle_folder(db, tmp_path)

    def sprites(p):
        # JSON 里一个 400 位的整数:换成小数会溢出(修之前 OverflowError,导入接口 500)
        p["layouts"][0].update(zoom=10**400, dx=10**300, dy=2)

    _edit_pack(folder, ids["sprite_pack"], sprites)
    created = restore.restore_bundle(db, folder, read.read_manifest(folder), with_preset=False)
    db.commit()
    layout = db.get(SpritePackLayout, created.sprite_packs[0])
    assert (layout.zoom, layout.dx, layout.dy) == (1.0, 1e300, 2.0)


def test_名字洗完撞上同一个包里别的名字_后面的加编号_撞上的别名丢掉(db, tmp_path):
    from app.api.cg_packs import asset_out
    from app.api.scenes import _asset_out
    from app.api.sprites import _out
    from app.models import CgAsset, SceneAsset

    folder, ids = _bundle_folder(db, tmp_path)
    long = "啊" * 45

    def sprites(p):
        smile, angry = p["items"]
        smile.update(label="【微笑】", aliases=["smile", "开心"])
        angry.update(label="微笑", aliases=["笑", "SMILE"])  # 去掉括号以后两行都叫「微笑」;别名 smile 不分大小写撞了
        for n, (label, aliases) in enumerate([(1, []), (None, []), (long + "1", []), (long + "2", []), ("开心", ["笑"])]):
            p["items"].append(dict(angry, key=f"extra{n}", label=label, aliases=aliases))

    def scenes(p):
        by = {i["label"]: i for i in p["items"]}
        by["远山"]["label"] = "【港口】"  # 和背景「港口」撞
        by["日常"]["label"] = "港口"  # 曲子和背景各用各的名字,不算撞

    def cgs(p):
        variant = next(i for i in p["items"] if i.get("parent_id"))
        variant["label"] = "花火"  # 差分只和同一张 CG 的差分比,和构图同名不算撞

    _edit_pack(folder, ids["sprite_pack"], sprites)
    _edit_pack(folder, ids["scene_pack"], scenes)
    _edit_pack(folder, ids["cg_pack"], cgs)
    created = restore.restore_bundle(db, folder, read.read_manifest(folder), with_preset=False)
    db.commit()

    rows = db.scalars(select(PackSprite).where(PackSprite.pack_id == created.sprite_packs[0]).order_by(PackSprite.created_at))
    got = sorted(((o.label, o.aliases) for o in map(_out, rows)), key=lambda x: x[0])
    assert got == sorted([
        ("微笑", ["smile", "开心"]),
        ("微笑 2", ["笑"]),
        ("表情", []),
        ("表情 2", []),
        ("啊" * 40, []),
        ("啊" * 38 + " 2", []),  # 加了编号也不超过 40 个字
        ("开心 2", []),  # 「开心」是第一行的别名,「笑」是第二行的别名
    ], key=lambda x: x[0])
    # 同一个包里所有名字和别名都不撞(同上传接口 _check_unique)
    names = [n.casefold() for label, aliases in got for n in [label, *aliases]]
    assert len(names) == len(set(names))

    sc = {(o.kind, o.label) for o in map(_asset_out, db.scalars(select(SceneAsset).where(SceneAsset.pack_id == created.scene_packs[0])))}
    assert sc == {("bg", "港口"), ("bg", "港口 2"), ("bgm", "港口")}
    cg = sorted(a.label for a in map(asset_out, db.scalars(select(CgAsset).where(CgAsset.pack_id == created.cg_packs[0]))))
    assert cg == ["花火", "花火"]
    assert any("字段不对" in line for line in created.lines)


def test_没改过的包导回来_名字一个不变_报告里也不说字段不对(db, tmp_path):
    folder, ids = _bundle_folder(db, tmp_path)
    created = restore.restore_bundle(db, folder, read.read_manifest(folder), with_preset=False)
    db.commit()
    labels = {r.label for r in db.scalars(select(PackSprite).where(PackSprite.pack_id == created.sprite_packs[0]))}
    assert labels == {"微笑", "生气"}
    assert not any("字段不对" in line for line in created.lines)
