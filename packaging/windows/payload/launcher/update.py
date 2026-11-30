"""双击「更新.bat」跑的就是这个:去魔搭 / GitHub 看有没有新版,有就只换代码,存档不动。

    python\\python.exe launcher\\update.py

新版只改了代码 → 下一个二十来 MB 的更新包,换掉 UPDATE_ITEMS 里那几样。
新版换了运行环境(Python、依赖、情绪模型,打包时算的 runtime 指纹变了)→ 正在跑的 Python
换不掉自己,打开下载页让玩家重下整合包。
"""

import hashlib
import json
import os
import shutil
import sys
import time
import urllib.request
import webbrowser
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

# 更新时整个换掉的东西(相对整合包根目录)。存档 AnimaBackend/data、python、情绪模型都不在里面
UPDATE_ITEMS = ["AnimaBackend/app", "web", "launcher", "AnimaVN.bat", "更新.bat", "使用说明.txt", "语音小插件"]
DOWNLOAD = "_update.zip"
NEW_DIR = "_update_new"
OLD_DIR = "_update_old"
# 换文件前放进 _update_old 的说明:它在、文件夹里又有别的文件,就是上次没换完(回滚卡住或者中途断电),里面是唯一的原版
STUCK_NOTE = "更新没换完.txt"


class UpdateError(Exception):
    pass


class UpdateStuck(UpdateError):
    """有几样挪不回原位(这次回滚卡住,或者上次就没换完):原版还在 _update_old 里,要玩家自己拖回去"""


def _version_key(v: str):
    try:
        return tuple(int(x) for x in v.split("."))
    except ValueError:
        return None


def decide(local: dict, remote: dict) -> str:
    """latest:不用更新;update:只换代码;full:要重下整合包。"""
    lk, rk = _version_key(local["version"]), _version_key(remote["version"])
    if remote["version"] == local["version"] or (lk and rk and rk <= lk):
        return "latest"  # 有一边还没传完新版时,别把人「更新」回旧版
    if remote.get("runtime") != local.get("runtime"):
        return "full"
    return "update"


def fetch_manifest(sources: list[dict], get) -> tuple[dict, dict]:
    """按顺序问每个下载源的 latest.json,第一个答上来的算数。"""
    errors = []
    for source in sources:
        try:
            return source, json.loads(get(source["base"] + "latest.json"))
        except Exception as e:
            errors.append(f"  {source['name']}:{e}")
    raise UpdateError("哪个下载源都没问到新版信息(网络不通,或者还没发布):\n" + "\n".join(errors))


def check_file(path: Path, size: int, sha256: str) -> None:
    if path.stat().st_size != size:
        raise UpdateError(f"文件没下全({path.stat().st_size} / {size} 字节)")
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != sha256:
        raise UpdateError("下下来的文件校验不对,可能下坏了")


def _rename(src: str, dst: str, tries: int = 10, wait: float = 0.5) -> None:
    """只改名不复制(_update_old、_update_new 都在整合包根目录下,同一个盘):要么整个挪过去,要么原样不动。
    shutil.move 改名失败会改成「先复制再删」,删到一半被占用的文件就停,原位置只剩一半。
    杀毒软件、资源管理器常常只拿着文件一会儿,多等几次"""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(wait)


def _has_files(folder: Path, but: str = "") -> bool:
    return any(p.is_file() and p.name != but for p in folder.rglob("*")) if folder.is_dir() else False


def check_last_update(root: Path) -> None:
    """上次没换完(回滚卡住或者中途断电),原版只剩 _update_old 里这一份:别删,先让玩家拖回去。
    这时游戏停在没换完的样子,抛 UpdateStuck,main 就不会说「还是原来的版本」"""
    old = root / OLD_DIR
    if (old / STUCK_NOTE).exists() and _has_files(old, but=STUCK_NOTE):
        raise UpdateStuck(f"上次更新没换完,原来的文件还在 {OLD_DIR} 文件夹里。先把里面的东西拖回整合包文件夹的同一个位置"
                          f"(覆盖),再删掉 {OLD_DIR},然后再更新。")


def apply_update(root: Path, new_root: Path, items: list[str], move=_rename) -> None:
    """把 new_root 里的 items 换进 root。旧的先挪进 OLD_DIR,中途出错全部挪回来。"""
    missing = [i for i in items if not (new_root / i).exists()]
    if missing:
        raise UpdateError(f"更新包不完整,少了:{'、'.join(missing)}")
    check_last_update(root)  # main 下载前查过一次;这里再查,别的地方直接调也删不掉唯一的原版
    old = root / OLD_DIR
    shutil.rmtree(old, ignore_errors=True)  # 上次更新成功、只是没删干净的旧版
    old.mkdir(parents=True, exist_ok=True)
    (old / STUCK_NOTE).write_text(
        f"这里是更新前的原版。更新窗口关了这个文件夹还在,说明上次更新没换完:\n"
        f"把这里的东西拖回整合包文件夹的同一个位置(覆盖),再删掉 {OLD_DIR}。\n", "utf-8")
    done = []  # (item, 原来有没有)
    try:
        for item in items:
            cur = root / item
            had_old = cur.exists()
            if had_old:
                (old / item).parent.mkdir(parents=True, exist_ok=True)
                move(str(cur), str(old / item))
            done.append((item, had_old))
            cur.parent.mkdir(parents=True, exist_ok=True)
            move(str(new_root / item), str(cur))
    except Exception as e:
        stuck = []  # 挪不回去的:原版留在 _update_old 里,不能删
        for item, had_old in reversed(done):
            cur = root / item
            try:
                if cur.is_dir():
                    shutil.rmtree(cur)
                elif cur.exists():
                    cur.unlink()
                if had_old:
                    move(str(old / item), str(cur))
            except Exception:  # noqa: BLE001 —— 一样挪不回去,别的照样往回挪
                stuck.append(item)
        if stuck:
            raise UpdateStuck(f"换文件时出错,有几样没能退回原来的版本:{'、'.join(reversed(stuck))}。原来的文件在 {OLD_DIR} "
                              f"文件夹里,关掉占着文件的程序以后把它们拖回原来的位置(覆盖):{e}") from e
        (old / STUCK_NOTE).unlink(missing_ok=True)
        shutil.rmtree(old, ignore_errors=True)
        raise UpdateError(f"换文件时出错,已经退回原来的版本:{e}") from e
    (old / STUCK_NOTE).unlink(missing_ok=True)
    shutil.rmtree(old, ignore_errors=True)


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "AnimaVN-updater"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read()


def _download(url: str, dest: Path, size: int) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "AnimaVN-updater"})
    got, t0, last = 0, time.time(), 0.0
    with urllib.request.urlopen(req, timeout=30) as r, dest.open("wb") as f:
        while chunk := r.read(1 << 16):
            f.write(chunk)
            got += len(chunk)
            if time.time() - last > 0.5:
                speed = got / max(time.time() - t0, 0.1) / 1048576
                print(f"\r  {got / 1048576:.1f} / {size / 1048576:.1f} MB  {speed:.1f} MB/s   ", end="", flush=True)
                last = time.time()
    print(f"\r  {got / 1048576:.1f} / {size / 1048576:.1f} MB  下完了          ")


def download_any(sources: list[dict], info: dict, dest: Path) -> None:
    errors = []
    for source in sources:
        print(f"  从{source['name']}下载更新包……")
        try:
            _download(source["base"] + info["file"], dest, info["size"])
            check_file(dest, info["size"], info["sha256"])
            return
        except Exception as e:
            print(f"\n  {source['name']}没下成:{e}")
            errors.append(f"  {source['name']}:{e}")
    raise UpdateError("更新包下载失败:\n" + "\n".join(errors))


def main() -> int:
    root = common.ROOT
    local = common.read_json(common.VERSION_FILE)
    print(f"AnimaVN 更新(现在是 {local['version']})\n")

    lock = common.try_lock(common.LOCK)
    # 启动器关了、游戏还开着时,后台(host.py)拿着自己的锁、后端还在跑:也不能换文件
    host = common.try_lock(common.DATA / "run" / "host.lock") if lock is not None else None
    if lock is None or host is None:
        if lock is not None:
            common.release(lock)
        print("  游戏还开着:先关掉 AnimaVN 的启动器和游戏窗口(或者黑窗口),再双击「更新.bat」。")
        return 1
    zip_path, new_dir = root / DOWNLOAD, root / NEW_DIR
    try:
        check_last_update(root)  # 上次没换完就先停,别白下一遍更新包
        # 刚解压完还没玩过就点了更新:先把里面那层解开,不然第一次启动时会拿旧代码盖掉新的
        common.unpack_runtime(root)
        print("  看看有没有新版……")
        source, remote = fetch_manifest(local["sources"], _get)
        what = decide(local, remote)
        if what == "latest":
            print(f"  已经是最新版了({local['version']})。")
            return 0
        print(f"  有新版:{remote['version']}")
        if what == "full":
            print(
                "\n  这次更新换了游戏的运行环境,要重新下载整合包:\n"
                f"    {source['page']}\n"
                "  下好解压以后,把这个文件夹里的 AnimaBackend\\data 整个拷到新文件夹的同一个位置,\n"
                "  角色卡、存档就都在了。"
            )
            webbrowser.open(source["page"])
            return 0
        others = [s for s in local["sources"] if s is not source]
        download_any([source, *others], remote["update"], zip_path)
        print("  解压、换文件……")
        shutil.rmtree(new_dir, ignore_errors=True)
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(new_dir)
        apply_update(root, new_dir / "AnimaVN", UPDATE_ITEMS)
        print(f"\n  更新好了:{local['version']} → {remote['version']}。双击 AnimaVN.bat 开始玩。")
        return 0
    except UpdateStuck as e:
        print(f"\n  更新没成功:{e}\n  存档没动。")  # 有几样没退回去,不能说「还是原来的版本」
        return 1
    except UpdateError as e:
        print(f"\n  更新没成功:{e}\n  游戏还是原来的版本,存档没动。")
        return 1
    finally:
        zip_path.unlink(missing_ok=True)
        shutil.rmtree(new_dir, ignore_errors=True)
        common.release(host)
        common.release(lock)


if __name__ == "__main__":
    sys.exit(main())
