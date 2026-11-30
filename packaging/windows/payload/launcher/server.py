"""整合包的后端:一个端口同时给接口和打包好的游戏页面。

启动器(gui.py)用不带窗口的方式开它,输出收进控制台页;黑窗口版(start.py)直接在自己的进程里调 serve。
    python\\python.exe launcher\\server.py --port 8000 [--host 0.0.0.0]
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

# vite 打包出来带内容哈希的 js / css(assets/debug-AbCdEfGh.js):内容变了名字就变。和 deploy/nginx.conf 那条一样
HASHED = re.compile(r"-[A-Za-z0-9_-]{8,}\.(js|css)$")


def game_files(directory: Path):
    """打包好的游戏页面,带上缓存头(和 deploy/nginx.conf 一样)。
    不带缓存头时,游戏窗口(WebView2 的缓存一直留着)和浏览器按「文件多久没改」自己估保鲜期:
    装了 20 天的整合包,更新完还会拿缓存里的旧 debug.html 用两天左右,旧页面连新后端。
    所以页面每次都回来问一下(没变就是本机 304),带哈希的 js / css 一直缓存;别的(图标、示例素材)照旧"""
    from fastapi.staticfiles import StaticFiles

    class GameFiles(StaticFiles):
        def file_response(self, full_path, stat_result, scope, status_code=200):
            resp = super().file_response(full_path, stat_result, scope, status_code)
            name = os.path.basename(full_path)
            if name.endswith(".html"):
                resp.headers["Cache-Control"] = "no-cache"
            elif os.path.basename(os.path.dirname(full_path)) == "assets" and HASHED.search(name):
                resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return resp

    return GameFiles(directory=directory, html=True)


def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="AnimaVN 后端 + 游戏页面")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    return ap.parse_args(argv)


def serve(host: str, port: int, root: Path = common.ROOT, log_level: str = "info") -> None:
    sys.path.insert(0, str(root / "AnimaBackend"))
    import uvicorn

    from app.main import app

    # 接口都在 /api 下面(先挂的先匹配),剩下的路径都交给打包好的游戏页面
    app.mount("/", game_files(root / "web"), name="web")
    uvicorn.run(app, host=host, port=port, log_level=log_level)


if __name__ == "__main__":
    a = parse_args(sys.argv[1:])
    serve(a.host, a.port)
