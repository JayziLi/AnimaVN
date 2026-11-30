import hashlib
import shutil
import sys
import zipfile

import pytest

import update


def _manifest(version, runtime="rt-1"):
    return {"version": version, "runtime": runtime, "update": {}, "full": {}}


# ---- 要不要更新 ----

def test_same_version_is_latest():
    assert update.decide({"version": "2026.10.17", "runtime": "rt-1"}, _manifest("2026.10.17")) == "latest"


def test_older_remote_is_latest():
    # 魔搭和 GitHub 有一边还没传完新版时,别把人「更新」回旧版
    assert update.decide({"version": "2026.10.17.2", "runtime": "rt-1"}, _manifest("2026.10.17")) == "latest"


def test_newer_code_same_runtime_is_small_update():
    assert update.decide({"version": "2026.10.17", "runtime": "rt-1"}, _manifest("2026.10.20")) == "update"


def test_runtime_change_needs_full_package():
    assert update.decide({"version": "2026.10.17", "runtime": "rt-1"}, _manifest("2026.10.20", "rt-2")) == "full"


def test_two_digit_day_sorts_after_one_digit():
    assert update.decide({"version": "2026.10.9", "runtime": "rt-1"}, _manifest("2026.10.17")) == "update"


# ---- 从哪下 ----

SOURCES = [
    {"name": "魔搭", "base": "https://ms.example/AnimaVN/", "page": "https://ms.example/page"},
    {"name": "GitHub", "base": "https://gh.example/download/", "page": "https://gh.example/page"},
]


def test_manifest_falls_back_to_next_source():
    asked = []

    def get(url):
        asked.append(url)
        if url.startswith("https://ms.example"):
            raise OSError("连不上")
        return b'{"version": "2026.10.20", "runtime": "rt-1"}'

    source, manifest = update.fetch_manifest(SOURCES, get)
    assert source["name"] == "GitHub"
    assert manifest["version"] == "2026.10.20"
    assert asked == ["https://ms.example/AnimaVN/latest.json", "https://gh.example/download/latest.json"]


def test_manifest_error_lists_every_source():
    def get(url):
        raise OSError("timed out")

    with pytest.raises(update.UpdateError) as e:
        update.fetch_manifest(SOURCES, get)
    assert "魔搭" in str(e.value) and "GitHub" in str(e.value)


# ---- 下完的文件对不对 ----

def test_check_file_accepts_right_hash(tmp_path):
    f = tmp_path / "a.zip"
    f.write_bytes(b"hello")
    update.check_file(f, 5, hashlib.sha256(b"hello").hexdigest())


def test_check_file_rejects_wrong_hash(tmp_path):
    f = tmp_path / "a.zip"
    f.write_bytes(b"hellO")
    with pytest.raises(update.UpdateError):
        update.check_file(f, 5, hashlib.sha256(b"hello").hexdigest())


def test_check_file_rejects_short_download(tmp_path):
    f = tmp_path / "a.zip"
    f.write_bytes(b"hell")
    with pytest.raises(update.UpdateError):
        update.check_file(f, 5, hashlib.sha256(b"hell").hexdigest())


# ---- 换代码 ----

def _game(root, tag):
    (root / "AnimaBackend" / "app").mkdir(parents=True)
    (root / "AnimaBackend" / "app" / "main.py").write_text(tag)
    (root / "web").mkdir()
    (root / "web" / "debug.html").write_text(tag)
    (root / "launcher").mkdir()
    (root / "launcher" / "version.json").write_text(tag)
    (root / "AnimaVN.bat").write_text(tag)
    return root


ITEMS = ["AnimaBackend/app", "web", "launcher", "AnimaVN.bat"]
MARKER = {
    "AnimaBackend/app": "AnimaBackend/app/main.py",
    "web": "web/debug.html",
    "launcher": "launcher/version.json",
    "AnimaVN.bat": "AnimaVN.bat",
}


def test_apply_update_replaces_code_and_keeps_saves(tmp_path):
    root = _game(tmp_path / "AnimaVN", "old")
    (root / "AnimaBackend" / "app" / "removed_in_new.py").write_text("old")
    data = root / "AnimaBackend" / "data"
    data.mkdir()
    (data / "animabackend.db").write_text("存档")
    new = _game(tmp_path / "new" / "AnimaVN", "new")

    update.apply_update(root, new, ITEMS)

    assert (root / "AnimaBackend" / "app" / "main.py").read_text() == "new"
    assert not (root / "AnimaBackend" / "app" / "removed_in_new.py").exists()  # 旧版删掉的文件别留着
    assert (root / "web" / "debug.html").read_text() == "new"
    assert (root / "AnimaVN.bat").read_text() == "new"
    assert (data / "animabackend.db").read_text() == "存档"
    assert not (root / update.OLD_DIR).exists()


def test_apply_update_rolls_back_when_a_move_fails(tmp_path):
    root = _game(tmp_path / "AnimaVN", "old")
    new = _game(tmp_path / "new" / "AnimaVN", "new")
    calls = []

    def flaky_move(src, dst):
        calls.append(src)
        if len(calls) == 4:  # 换到第二样(web)放新版时出错
            raise PermissionError("文件被占用")
        return shutil.move(src, dst)

    with pytest.raises(update.UpdateError):
        update.apply_update(root, new, ITEMS, move=flaky_move)

    for item in ITEMS:
        assert (root / MARKER[item]).read_text() == "old", item
    assert not (root / update.OLD_DIR).exists()


@pytest.mark.skipif(sys.platform != "win32", reason="文件被开着就改不了文件夹名,只有 Windows 这样")
def test_a_file_held_open_while_moving_the_old_version_loses_nothing(tmp_path, monkeypatch):
    # 资源管理器 / 杀毒软件 / 编辑器一直开着 web 里的一个文件:web 整个挪不走。
    # 以前改用「先复制再删」,删到一半报错,回滚又把复制好的那份删了,web 只剩一半还说「已经退回原来的版本」
    monkeypatch.setattr(update.time, "sleep", lambda s: None)
    root = _game(tmp_path / "AnimaVN", "old")
    (root / "web" / "index.html").write_text("old")
    (root / "web" / "assets").mkdir()
    (root / "web" / "assets" / "app.js").write_text("old")
    before = sorted(p.relative_to(root).as_posix() for p in (root / "web").rglob("*"))
    new = _game(tmp_path / "new" / "AnimaVN", "new")

    with open(root / "web" / "debug.html", "rb"):
        with pytest.raises(update.UpdateError) as e:
            update.apply_update(root, new, ITEMS)

    assert sorted(p.relative_to(root).as_posix() for p in (root / "web").rglob("*")) == before
    for item in ITEMS:
        assert (root / MARKER[item]).read_text() == "old", item
    assert not (root / update.OLD_DIR).exists()
    assert "已经退回原来的版本" in str(e.value)  # 真的都退回去了,这句话才对


def _stuck_web(root, new):
    """换 web 放新版时出错,把原来的 web 挪回去时也出错(还被占着)"""
    calls = []

    def flaky_move(src, dst):
        calls.append(src)
        if len(calls) == 4 or src.replace("\\", "/").endswith(update.OLD_DIR + "/web"):
            raise PermissionError("文件被占用")
        return shutil.move(src, dst)

    update.apply_update(root, new, ITEMS, move=flaky_move)


def test_when_rollback_cannot_put_something_back_the_backup_is_kept(tmp_path):
    root = _game(tmp_path / "AnimaVN", "old")
    new = _game(tmp_path / "new" / "AnimaVN", "new")

    with pytest.raises(update.UpdateStuck) as e:
        _stuck_web(root, new)

    # 挪不回去的那样还在 _update_old 里,没被删;别的照样退回去了;提示里说了是哪样、在哪
    assert (root / update.OLD_DIR / "web" / "debug.html").read_text() == "old"
    assert (root / "AnimaBackend" / "app" / "main.py").read_text() == "old"
    assert "web" in str(e.value) and update.OLD_DIR in str(e.value)


def test_update_refuses_to_start_while_last_times_backup_is_still_there(tmp_path):
    root = _game(tmp_path / "AnimaVN", "old")
    new = _game(tmp_path / "new" / "AnimaVN", "new")
    with pytest.raises(update.UpdateStuck):
        _stuck_web(root, new)
    new = _game(tmp_path / "new2" / "AnimaVN", "new")

    with pytest.raises(update.UpdateStuck):  # 游戏停在没换完的样子,main 不能接着说「还是原来的版本」
        update.apply_update(root, new, ITEMS)

    assert (root / update.OLD_DIR / "web" / "debug.html").read_text() == "old"  # 上次留下的原版没被删


def test_leftovers_of_a_finished_update_do_not_block_the_next_one(tmp_path):
    # 上次更新成功了,只是 _update_old 没删干净(删的时候杀毒软件拿着):下次照常更新,顺手删掉
    root = _game(tmp_path / "AnimaVN", "old")
    (root / update.OLD_DIR / "web").mkdir(parents=True)
    (root / update.OLD_DIR / "web" / "debug.html").write_text("older")
    new = _game(tmp_path / "new" / "AnimaVN", "new")

    update.apply_update(root, new, ITEMS)

    assert (root / "web" / "debug.html").read_text() == "new"
    assert not (root / update.OLD_DIR).exists()


def test_main_does_not_say_nothing_changed_when_rollback_got_stuck(tmp_path, monkeypatch, capsys):
    import common

    data = tmp_path / "AnimaBackend" / "data"
    monkeypatch.setattr(common, "ROOT", tmp_path)
    monkeypatch.setattr(common, "DATA", data)
    monkeypatch.setattr(common, "LOCK", data / "launcher.lock")
    monkeypatch.setattr(common, "VERSION_FILE", tmp_path / "version.json")
    (tmp_path / "version.json").write_text('{"version": "2026.10.17", "runtime": "rt-1", "sources": []}', "utf-8")
    source = {"name": "魔搭", "base": "https://ms.example/", "page": "https://ms.example/page"}
    remote = {"version": "2026.10.20", "runtime": "rt-1", "update": {"file": "u.zip", "size": 1, "sha256": "x"}}
    monkeypatch.setattr(update, "fetch_manifest", lambda sources, get: (source, remote))

    def fake_download(sources, info, dest):
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr("AnimaVN/web/debug.html", "new")

    def stuck(root, new_root, items):
        raise update.UpdateStuck("有几样没退回去:web")

    monkeypatch.setattr(update, "download_any", fake_download)
    monkeypatch.setattr(update, "apply_update", stuck)

    assert update.main() == 1
    out = capsys.readouterr().out
    assert "没退回去" in out and "还是原来的版本" not in out


def test_main_stops_before_downloading_when_last_update_was_left_half_done(tmp_path, monkeypatch, capsys):
    # 上次回滚卡住、原版还在 _update_old:游戏停在没换完的样子,不能说「还是原来的版本」,也别白下一遍更新包
    import common

    data = tmp_path / "AnimaBackend" / "data"
    monkeypatch.setattr(common, "ROOT", tmp_path)
    monkeypatch.setattr(common, "DATA", data)
    monkeypatch.setattr(common, "LOCK", data / "launcher.lock")
    monkeypatch.setattr(common, "VERSION_FILE", tmp_path / "version.json")
    (tmp_path / "version.json").write_text('{"version": "2026.10.17", "runtime": "rt-1", "sources": []}', "utf-8")
    old = tmp_path / update.OLD_DIR
    (old / "web").mkdir(parents=True)
    (old / "web" / "debug.html").write_text("old")
    (old / update.STUCK_NOTE).write_text("上次没换完", "utf-8")
    asked = []
    monkeypatch.setattr(update, "fetch_manifest", lambda sources, get: asked.append(1))

    assert update.main() == 1

    out = capsys.readouterr().out
    assert "上次更新没换完" in out and "还是原来的版本" not in out
    assert asked == []  # 没去问新版,更没下载
    assert (old / "web" / "debug.html").read_text() == "old"  # 原版一点没动


def test_apply_update_refuses_incomplete_package(tmp_path):
    root = _game(tmp_path / "AnimaVN", "old")
    new = tmp_path / "new" / "AnimaVN"
    (new / "web").mkdir(parents=True)

    with pytest.raises(update.UpdateError):
        update.apply_update(root, new, ITEMS)
    assert (root / "AnimaBackend" / "app" / "main.py").read_text() == "old"


def test_update_refuses_while_the_launchers_background_still_runs(tmp_path, monkeypatch):
    # 启动器关了、游戏还开着:后台(host.py)拿着 run/host.lock,后端在跑,不能换文件
    import common

    data = tmp_path / "AnimaBackend" / "data"
    monkeypatch.setattr(common, "ROOT", tmp_path)
    monkeypatch.setattr(common, "DATA", data)
    monkeypatch.setattr(common, "LOCK", data / "launcher.lock")
    monkeypatch.setattr(common, "VERSION_FILE", tmp_path / "version.json")
    (tmp_path / "version.json").write_text('{"version": "2026.10.17", "sources": []}', "utf-8")
    host = common.try_lock(data / "run" / "host.lock")
    try:
        assert update.main() == 1
    finally:
        common.release(host)
    # 放开了以后更新器自己拿得到两把锁(这里没有下载源,走到查新版那一步就停)
    assert common.try_lock(data / "launcher.lock") is not None
