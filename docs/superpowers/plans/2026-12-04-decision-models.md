# Decision 模型 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把「Jev 标注」改成「Decision 模型」:连接列表 + System One / Google / OpenAI 三种格式,页面中间放设置、右边放按段测试(逐句小卡),用量按连接记。

**Architecture:** 后端新增 `formats.py`(三种格式的请求 / 响应换算,纯函数)和 `connections.py`(连接列表存在 app_settings,老设置自动搬家);`client.ask` 改成吃一条连接;用量换成按 (天, 连接) 记的新表。前端加连接列表和按段测试两个组件,Jev 页换布局,界面文字统一改名,代码名不动。

**Tech Stack:** FastAPI + SQLAlchemy + httpx(后端,pytest + httpx.MockTransport);React + TypeScript + Vite(前端,vitest + renderToStaticMarkup)。

设计:`docs/superpowers/specs/2026-12-04-decision-models-design.md`。分支 `review/pr9-gemini-decision`,分身 `.claude/worktrees/pr9-decision`。

## Global Constraints

- 界面上的叫法:页标题「Decision 模型」;切换按钮「AI 写 / Decision」;局内「模型」页底部「Decision 模型 · <当前连接名>」。Jev 只作为连接名(「Jev 官方」「Jev(环境变量)」)出现
- 只改界面文字;代码里的名字(`jev.ts`、`JevPage`、模式值 `'jev'`、`swipe_info.jev`、`/api/annotate`、设置键 `plugin.jev`)不改
- 对方返回的报错照原文显示(英文不翻);我们自己的超时 / 连不上提示保持中文
- 不加数据库迁移步骤:新表 `decision_usage` 靠 `create_all` 建;老设置行不删
- key 一律存 `secret.` 开头的 app_settings 行(通用设置接口读不到、导出跳过),只能写不能读
- 新写的注释、测试例子不用私有卡名、成人词(会进公开仓库);测试卡名照现有测试用「星绘」
- 后端测试命令(在 `AnimaBackend/` 里):`"%USERPROFILE%/Desktop/AnimaVN/AnimaBackend/.venv/Scripts/python.exe" -m pytest <文件> -q -p no:cacheprovider`,下文简写 `PYTEST <文件>`
- 前端命令(在 `frontend/` 里):`npx vitest run <路径>`、`npx tsc -b --noEmit`、`npm run build`
- 提交信息照仓库习惯(英文、`type(scope): …`),**不加 Co-Authored-By**
- 浏览器实测一律静音(启动参数 `--mute-audio` 或页面里把 audio/video 设 muted)

---

### Task 1: 三种格式的换算(`formats.py`)

**Files:**
- Create: `AnimaBackend/app/annotate/formats.py`
- Test: `AnimaBackend/tests/test_decision_formats.py`

**Interfaces:**
- Produces:
  - `Format = Literal["systemone", "google", "openai"]`,`FORMATS: tuple[str, ...]`
  - `DEFAULTS: dict[str, tuple[str, str]]`(格式 → (官方地址, 默认模型))
  - `class FormatError(Exception)`
  - `@dataclass(frozen=True) Prepared(body: dict | None, headers: dict[str, str], local: dict[str, dict])`
  - `prepare(fmt: str, model: str, key: str, url: str, state, questions: dict) -> Prepared`
  - `parse(fmt: str, data: dict, local: dict) -> tuple[dict, int]`(统一答案 map, 输入 token);可能抛 `FormatError`
  - `http_error(status: int, text: str) -> str`

- [ ] **Step 1: 写失败的测试**

`AnimaBackend/tests/test_decision_formats.py`:

```python
"""三种决策模型格式的换算(app/annotate/formats.py):纯函数,不发请求。"""

import json

import pytest

from app.annotate import formats

Q = {
    "e2": {"type": "choice", "instructions": "第 2 句什么表情?", "criteria": {"微笑": "心情不错", "害羞": ""}},
    "bg1": {"type": "choice", "instructions": "要换场景吗?", "criteria": {"不换": "留在这里", "食堂": "学校食堂"}},
}
STATE = {"说明": "判断标签", "本条回复": [{"句": 1, "内容": "两人走进了食堂。"}]}


def test_systemone_sends_state_and_questions_as_they_are():
    p = formats.prepare("systemone", "jev-latest", "k", "https://api.typesafe.ai/v1/systemone", STATE, Q)
    assert p.body == {"model": "jev-latest", "state": STATE, "questions": Q}
    assert p.headers == {"Authorization": "Bearer k"}
    assert p.local == {}


def test_google_puts_the_state_in_input_as_text():
    p = formats.prepare("google", "gemini-decision-1", "AIza-k", formats.DEFAULTS["google"][0], STATE, Q)
    assert p.body is not None
    assert p.body["model"] == "gemini-decision-1"
    assert json.loads(p.body["input"]) == STATE
    assert "state" not in p.body
    assert p.body["questions"] == Q
    assert p.headers == {"x-goog-api-key": "AIza-k"}


@pytest.mark.parametrize(
    ("url", "key"),
    [("https://relay.example.com/v1beta/decisions", "relay-k"), (formats.DEFAULTS["google"][0], "sk-newapi")],
)
def test_google_relays_and_sk_keys_also_get_a_bearer(url, key):
    p = formats.prepare("google", "gemini-decision-1", key, url, STATE, Q)
    assert p.headers == {"x-goog-api-key": key, "Authorization": f"Bearer {key}"}


def test_openai_turns_the_question_map_into_a_list():
    p = formats.prepare("openai", "gpt-6-luna", "sk-o", formats.DEFAULTS["openai"][0], STATE, Q)
    assert p.body is not None
    assert json.loads(p.body["input"]) == STATE
    assert p.body["questions"] == [
        {
            "type": "choice",
            "name": "e2",
            "instructions": "第 2 句什么表情?",
            "choices": [{"value": "微笑", "description": "心情不错"}, {"value": "害羞"}],
        },
        {
            "type": "choice",
            "name": "bg1",
            "instructions": "要换场景吗?",
            "choices": [{"value": "不换", "description": "留在这里"}, {"value": "食堂", "description": "学校食堂"}],
        },
    ]
    assert p.headers == {"Authorization": "Bearer sk-o"}


@pytest.mark.parametrize("fmt", formats.FORMATS)
def test_a_one_option_question_is_answered_locally(fmt):
    only = {"e1": {"type": "choice", "instructions": "表情?", "criteria": {"微笑": ""}}}
    p = formats.prepare(fmt, "m", "k", formats.DEFAULTS[fmt][0], STATE, only)
    assert p.body is None
    assert p.local == {"e1": {"type": "choice", "choice": "微笑", "confidence": 1.0, "probabilities": {"微笑": 1.0}}}
    mixed = formats.prepare(fmt, "m", "k", formats.DEFAULTS[fmt][0], STATE, {**only, **Q})
    assert set(mixed.local) == {"e1"}
    assert mixed.body is not None


def ans(c, p=0.9):
    return {"type": "choice", "choice": c, "confidence": p, "probabilities": {c: p}}


def test_systemone_and_google_answers_come_back_as_they_are():
    local = {"e1": ans("微笑", 1.0)}
    so = {"answers": {"e2": ans("害羞")}, "usage": {"input_tokens": 1234}}
    assert formats.parse("systemone", so, local) == ({"e1": ans("微笑", 1.0), "e2": ans("害羞")}, 1234)
    g = {"answers": {"e2": ans("害羞")}, "usage": {"total_input_tokens": 456, "total_output_tokens": 0}}
    assert formats.parse("google", g, {}) == ({"e2": ans("害羞")}, 456)


def test_openai_answers_are_turned_back_into_a_map():
    data = {
        "answers": [
            {"type": "choice", "name": "e2", "choice": "害羞", "confidence": 0.8,
             "probabilities": [{"value": "害羞", "probability": 0.8}, {"value": "微笑", "probability": 0.2}]},
            {"type": "refusal", "name": "bg1"},
        ],
        "usage": {"input_tokens": 789, "input_tokens_details": {"cached_tokens": 0}},
    }
    answers, tokens = formats.parse("openai", data, {})
    assert answers == {"e2": {"type": "choice", "choice": "害羞", "confidence": 0.8,
                              "probabilities": {"害羞": 0.8, "微笑": 0.2}}}
    assert tokens == 789


def test_refused_questions_are_dropped_in_every_format():
    data = {"answers": {"e2": {"type": "refusal"}, "bg1": ans("食堂")}, "usage": {"input_tokens": 1}}
    assert formats.parse("systemone", data, {})[0] == {"bg1": ans("食堂")}


def test_a_google_block_without_answers_is_an_error():
    with pytest.raises(formats.FormatError, match="safety"):
        formats.parse("google", {"prompt_feedback": {"block_reason": "safety"}}, {})


def test_missing_or_odd_usage_counts_as_zero():
    assert formats.parse("systemone", {"answers": {}}, {}) == ({}, 0)
    assert formats.parse("openai", {"answers": [], "usage": {"input_tokens": "x"}}, {}) == ({}, 0)


@pytest.mark.parametrize(
    ("status", "text", "want"),
    [
        (401, '{"error": "invalid key"}', "HTTP 401: invalid key"),
        (400, '{"error": {"code": "prohibited_content", "message": "blocked"}}', "HTTP 400: prohibited_content blocked"),
        (429, '{"error": {"message": "rate limit"}}', "HTTP 429: rate limit"),
        (500, "boom", "HTTP 500: boom"),
    ],
)
def test_http_errors_keep_the_upstream_words(status, text, want):
    assert formats.http_error(status, text) == want
```

- [ ] **Step 2: 跑测试确认失败**

Run: `PYTEST tests/test_decision_formats.py`
Expected: FAIL,`ImportError: cannot import name 'formats'`

- [ ] **Step 3: 写实现**

`AnimaBackend/app/annotate/formats.py`:

```python
"""决策模型的三种请求格式(设计 docs/superpowers/specs/2026-12-04-decision-models-design.md 第二、三节)。

我们只问选择题(judge.py 出的全是 type=choice),每种格式做三件事:
- prepare:把 (model, state, questions) 变成请求体和请求头
- parse:把回来的 JSON 变成统一的 {题名: {type, choice, probabilities: {选项: 概率}, confidence}} 和输入 token 数
- http_error:出错的响应 → 一句话,对方的原文照抄、不翻译

System One(TypeSafe 定的,OpenRouter / 阿里百炼 / Telnyx 也用)原样发;Google 把 state 叫 input、要字符串;
OpenAI 的题目和答案都是数组。只有一个选项的题三种格式都在本地直接判(Google 要求至少两个选项,别家也省一次请求)。
"""

import json
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit

Format = Literal["systemone", "google", "openai"]
FORMATS: tuple[str, ...] = ("systemone", "google", "openai")

# 地址 / 模型名空着时用的官方值
DEFAULTS: dict[str, tuple[str, str]] = {
    "systemone": ("https://api.typesafe.ai/v1/systemone", "jev-latest"),
    "google": ("https://generativelanguage.googleapis.com/v1beta/decisions", "gemini-decision-1"),
    "openai": ("https://api.openai.com/v1/decisions", "gpt-6-luna"),
}

GOOGLE_HOST = "generativelanguage.googleapis.com"


class FormatError(Exception):
    """回了 200 但内容不能用(比如被内容安全拦了、没有答案)"""


@dataclass(frozen=True)
class Prepared:
    # None = 全在本地判完了,不用发请求
    body: dict | None
    headers: dict[str, str]
    # 本地直接判掉的题(只有一个选项的)
    local: dict[str, dict] = field(default_factory=dict)


def _split_single_option(questions: dict) -> tuple[dict, dict]:
    remote: dict = {}
    local: dict = {}
    for name, q in questions.items():
        crit = q.get("criteria") if isinstance(q, dict) else None
        if isinstance(q, dict) and q.get("type") == "choice" and isinstance(crit, dict) and len(crit) == 1:
            only = next(iter(crit))
            local[name] = {"type": "choice", "choice": only, "confidence": 1.0, "probabilities": {only: 1.0}}
        else:
            remote[name] = q
    return remote, local


def _as_text(state) -> str:
    return state if isinstance(state, str) else json.dumps(state, ensure_ascii=False)


def _openai_question(name: str, q: dict) -> dict:
    choices = [{"value": v, "description": d} if d else {"value": v} for v, d in q.get("criteria", {}).items()]
    return {"type": "choice", "name": name, "instructions": q.get("instructions", ""), "choices": choices}


def prepare(fmt: str, model: str, key: str, url: str, state, questions: dict) -> Prepared:
    remote, local = _split_single_option(questions)
    if not remote:
        return Prepared(None, {}, local)
    if fmt == "google":
        headers = {"x-goog-api-key": key}
        host = (urlsplit(url).hostname or "").lower()
        if host != GOOGLE_HOST or key.startswith("sk-"):
            # 中转(New API 之类)多半只认 Bearer;官方只认 x-goog-api-key,带了 Bearer 会 401
            headers["Authorization"] = f"Bearer {key}"
        return Prepared({"model": model, "input": _as_text(state), "questions": remote}, headers, local)
    headers = {"Authorization": f"Bearer {key}"}
    if fmt == "openai":
        body = {
            "model": model,
            "input": _as_text(state),
            "questions": [_openai_question(name, q) for name, q in remote.items()],
        }
        return Prepared(body, headers, local)
    return Prepared({"model": model, "state": state, "questions": remote}, headers, local)


def _tokens(v) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _openai_answers(raw) -> dict:
    out: dict = {}
    for a in raw if isinstance(raw, list) else []:
        # refusal 和不认识的题型都当没答
        if not isinstance(a, dict) or a.get("type") != "choice" or not isinstance(a.get("name"), str):
            continue
        probs = {
            p["value"]: p["probability"]
            for p in a.get("probabilities") or []
            if isinstance(p, dict) and isinstance(p.get("value"), str) and isinstance(p.get("probability"), (int, float))
        }
        out[a["name"]] = {"type": "choice", "choice": a.get("choice"), "confidence": a.get("confidence"), "probabilities": probs}
    return out


def parse(fmt: str, data: dict, local: dict) -> tuple[dict, int]:
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    if fmt == "openai":
        return {**local, **_openai_answers(data.get("answers"))}, _tokens(usage.get("input_tokens"))
    raw = data.get("answers")
    answers = {k: v for k, v in (raw if isinstance(raw, dict) else {}).items() if not (isinstance(v, dict) and v.get("type") == "refusal")}
    if fmt == "google":
        feedback = data.get("prompt_feedback")
        if isinstance(feedback, dict) and feedback.get("block_reason") and not answers:
            raise FormatError(f"blocked: {feedback['block_reason']}")
        tokens = usage.get("total_input_tokens", usage.get("input_tokens"))
    else:
        tokens = usage.get("input_tokens")
    return {**local, **answers}, _tokens(tokens)


def http_error(status: int, text: str) -> str:
    """对方原文照抄:JSON 里有 error.code / error.message 就取它们,error 是字符串就取它,不然取正文前 200 字"""
    detail = text.strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        err = parsed.get("error")
        if isinstance(err, dict):
            words = " ".join(str(x) for x in (err.get("code"), err.get("message")) if x)
            detail = words or detail
        elif isinstance(err, str):
            detail = err
    return f"HTTP {status}: {detail[:200]}"
```

- [ ] **Step 4: 跑测试确认通过**

Run: `PYTEST tests/test_decision_formats.py`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add AnimaBackend/app/annotate/formats.py AnimaBackend/tests/test_decision_formats.py
git commit -m "feat(decision): three wire formats for decision models - System One as is, Google with input as text, OpenAI with question and answer lists; one-option questions answered locally"
```

---

### Task 2: 连接列表和按连接记用量(`connections.py`、`usage.py`、`DecisionUsage`)

**Files:**
- Create: `AnimaBackend/app/annotate/connections.py`
- Modify: `AnimaBackend/app/annotate/usage.py`(整个换掉)
- Modify: `AnimaBackend/app/models.py`(在 `class JevUsage` 后面加 `DecisionUsage`)
- Test: `AnimaBackend/tests/test_decision_connections.py`

**Interfaces:**
- Consumes: `formats.DEFAULTS`、`formats.FORMATS`(Task 1)
- Produces:
  - `connections.Connection`(frozen dataclass:`id, name, format, url, model, has_key, env`;属性 `effective_url`、`effective_model`)
  - `connections.Resolved(conn: Connection, key: str)`
  - `connections.ENV_ID = "env"`
  - `list_connections(db) -> list[Connection]`、`current_id(db) -> str | None`、`get(db, cid) -> Connection`(没有抛 `KeyError`)
  - `resolve(db, cid) -> Resolved | None`、`resolve_current(db) -> Resolved | None`(没 key 返回 None)
  - `create(db, name, fmt, url, model) -> Connection`、`update(db, cid, name, fmt, url, model) -> Connection`、`delete(db, cid)`、`set_key(db, cid, key)`、`set_current(db, cid)`
  - 校验失败抛 `ValueError`(接口回 422);改环境变量那条抛 `PermissionError`(接口回 409)
  - `usage.record(db, connection_id: str, requests: int, tokens: int)`、`usage.summary(db, connection_id: str | None) -> dict[str, Total]`(None = 所有连接)、`usage.has_legacy(db) -> bool`、`usage.adopt_legacy(db, connection_id)`

- [ ] **Step 1: 写失败的测试**

`AnimaBackend/tests/test_decision_connections.py`:

```python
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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `PYTEST tests/test_decision_connections.py`
Expected: FAIL,`ImportError: cannot import name 'connections'`

- [ ] **Step 3: 加表**

`AnimaBackend/app/models.py`,在 `class JevUsage` 那段后面加:

```python
class DecisionUsage(Base):
    """决策模型用了多少(app/annotate/usage.py):一天一条连接一行,问一次加一次。只数 token 不算钱。
    新表,启动时 create_all 建,不用迁移步骤;老的 jev_usage 第一次搬连接时记到「Jev」那条名下"""

    __tablename__ = "decision_usage"

    # 本机日期 YYYY-MM-DD
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    connection_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
```

- [ ] **Step 4: 换掉 usage.py**

`AnimaBackend/app/annotate/usage.py` 整个换成:

```python
"""决策模型用量:每次问回来以后按 (天, 连接) 记一笔(判断、按段测试、测试都算),页面显示当前连接和所有连接合计。

只数 token 不算钱:各家、各中转的价格不一样。慢了重发的那份也发出去了,按两次记(token 按同一个请求算)。
并行的请求同时记账:一条 INSERT … ON CONFLICT 加上去,不会互相盖掉。
"""

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.models import DecisionUsage, JevUsage


def today() -> date:
    """本机日期(测试里换掉)"""
    return date.today()


def _add(db: Session, day: str, connection_id: str, requests: int, tokens: int) -> None:
    stmt = insert(DecisionUsage).values(day=day, connection_id=connection_id, requests=requests, input_tokens=tokens)
    stmt = stmt.on_conflict_do_update(
        index_elements=[DecisionUsage.day, DecisionUsage.connection_id],
        set_={
            "requests": DecisionUsage.requests + stmt.excluded.requests,
            "input_tokens": DecisionUsage.input_tokens + stmt.excluded.input_tokens,
        },
    )
    db.execute(stmt)


def record(db: Session, connection_id: str, requests: int, tokens: int) -> None:
    _add(db, today().isoformat(), connection_id, requests, tokens)
    db.commit()


def has_legacy(db: Session) -> bool:
    """老表 jev_usage 里有没有记录"""
    return db.execute(select(func.count()).select_from(JevUsage)).scalar_one() > 0


def adopt_legacy(db: Session, connection_id: str) -> None:
    """老表的每一天记到这条连接名下(搬连接时调一次;不提交,跟着搬家一起提交)"""
    for row in db.execute(select(JevUsage)).scalars():
        _add(db, row.day, connection_id, row.requests, row.input_tokens)


@dataclass(frozen=True)
class Total:
    requests: int
    tokens: int


def _total(db: Session, since: date | None, connection_id: str | None) -> Total:
    q = select(
        func.coalesce(func.sum(DecisionUsage.requests), 0), func.coalesce(func.sum(DecisionUsage.input_tokens), 0)
    )
    if since is not None:
        q = q.where(DecisionUsage.day >= since.isoformat())
    if connection_id is not None:
        q = q.where(DecisionUsage.connection_id == connection_id)
    requests, tokens = db.execute(q).one()
    return Total(int(requests), int(tokens))


def summary(db: Session, connection_id: str | None) -> dict[str, Total]:
    """今天、这 7 天(含今天)、这个月、全部;connection_id 为 None = 所有连接加起来"""
    d = today()
    return {
        "today": _total(db, d, connection_id),
        "week": _total(db, d - timedelta(days=6), connection_id),
        "month": _total(db, d.replace(day=1), connection_id),
        "all": _total(db, None, connection_id),
    }
```

- [ ] **Step 5: 写 connections.py**

`AnimaBackend/app/annotate/connections.py`:

```python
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
    db.add(AppSetting(key=LIST_SETTING, value=items))
    _set(db, CURRENT_SETTING, current)
    db.commit()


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
    cid = _value(db, CURRENT_SETTING)
    return cid if isinstance(cid, str) and any(x["id"] == cid for x in _items(db)) else None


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
```

注意 `_save_items` 改的是 JSON 列:SQLAlchemy 的 JSON 列整值赋新列表会被识别成改动(这里每次都传新列表,不要原地 append)。

- [ ] **Step 6: 跑测试确认通过**

Run: `PYTEST tests/test_decision_connections.py`
Expected: 全部 PASS

- [ ] **Step 7: 提交**

```bash
git add AnimaBackend/app/annotate/connections.py AnimaBackend/app/annotate/usage.py AnimaBackend/app/models.py AnimaBackend/tests/test_decision_connections.py
git commit -m "feat(decision): a list of decision model connections in app settings, keys under secret., old Jev / Google settings moved in once, and usage counted per connection in a new table"
```

(这时 `app/api/annotate.py` 还在用旧的 `usage.record(db, requests, tokens)`,标注接口的测试会挂 —— Task 3 修。只跑本任务的测试文件。)

---

### Task 3: 客户端和接口改成用连接

**Files:**
- Modify: `AnimaBackend/app/annotate/client.py`(整个换掉)
- Delete: `AnimaBackend/app/annotate/google_decision.py`
- Modify: `AnimaBackend/app/api/annotate.py`(接口部分,见下)
- Modify: `AnimaBackend/app/config.py`(删掉 PR #9 加的四个设置)
- Modify: `AnimaBackend/tests/test_annotate_api.py`(假服务器、夹具、key / 地址 / 用量 / Google 的测试)

**Interfaces:**
- Consumes: `formats.prepare / parse / http_error / FormatError`(Task 1);`connections.*`、`usage.record / summary`(Task 2)
- Produces(HTTP,前端 Task 5 用):
  - `GET /api/annotate/connections` → `ConnectionOut[]`:`{id, name, format, url, model, default_url, default_model, has_key, env, current}`
  - `POST /api/annotate/connections`(body `{name, format, url, model}`)→ 201 `ConnectionOut`
  - `PUT /api/annotate/connections/{id}`(同上 body)→ `ConnectionOut`;`DELETE …/{id}` → 204
  - `PUT /api/annotate/connections/{id}/key`(`{key}`)→ 204;`PUT /api/annotate/current`(`{id}`)→ 204
  - `POST /api/annotate/connections/{id}/test` → `{ms}`
  - `GET /api/annotate/status` → `{has_key, source, url, model, url_source, model_source, default_url, default_model, connection_id, connection_name, format}`
  - `GET /api/annotate/usage` → `{current: {today, week, month, all}, everyone: {today, week, month, all}}`,每格 `{requests, tokens}`
  - 出错:没这条 404、环境变量那条 409、校验 422、没当前连接或没 key 503

- [ ] **Step 1: 改测试(先让它们失败)**

`AnimaBackend/tests/test_annotate_api.py`:

1. 文件头的说明改成 `"""/api/annotate:Decision 模型的标注接口和连接。决策模型用假的(httpx.MockTransport)。"""`
2. `FakeJev.handler` 里 `if request.url.path != "/v1/systemone": …` 那两行换成按路径回三种格式:

```python
        body = json.loads(request.content) if request.method == "POST" else {}
        path = request.url.path
        if path.endswith("/v1beta/decisions"):
            answers = {k: v for k, v in self.answers.items() if k in body["questions"]}
            return httpx.Response(200, json={"answers": answers, "usage": {"total_input_tokens": 456}})
        if path.endswith("/v1/decisions"):
            names = {q["name"] for q in body["questions"]}
            answers = [
                {"type": "choice", "name": k, "choice": v["choice"], "confidence": v["confidence"],
                 "probabilities": [{"value": c, "probability": p} for c, p in v["probabilities"].items()]}
                for k, v in self.answers.items() if k in names
            ]
            return httpx.Response(200, json={"answers": answers, "usage": {"input_tokens": 789}})
        if not path.endswith("/v1/systemone"):
            return httpx.Response(404, json={"error": "not found"})
        answers = {k: v for k, v in self.answers.items() if k in body["questions"]}
```

(后面那行 `return httpx.Response(200, json={"model": "jev-1.13.0", …})` 不动。)

3. `jev` 夹具里删掉 PR #9 加的四行 `monkeypatch.setattr(settings, "decision_provider" / "google_decision_*", None)`,换成:

```python
    monkeypatch.setattr(settings, "jev_base_url", None)
    monkeypatch.setattr(settings, "jev_model", None)
```

4. 在 `with_key` 夹具后面加一个小工具:

```python
def add_conn(client: TestClient, fmt: str = "systemone", key: str | None = "k", url: str = "", model: str = "",
             name: str = "测试连接") -> str:
    """新建一条连接(第一条自动成为当前),给了 key 就填上;回它的 id"""
    r = client.post("/api/annotate/connections", json={"name": name, "format": fmt, "url": url, "model": model})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    if key is not None:
        assert client.put(f"/api/annotate/connections/{cid}/key", json={"key": key}).status_code == 204
    return cid
```

5. `test_annotate_explains_jev_failures` 的参数表第一行改成 `(httpx.Response(401, json={"error": "invalid key"}), 502, "invalid key")`(报错照原文)。
6. 从 `def test_key_test_asks_jev_one_small_question` 到 `def test_warmup_opens_a_connection_only_with_a_key` 结束(四个测试)整段换成:

```python
def test_the_connection_test_asks_one_small_question(client: TestClient, jev):
    assert client.post("/api/annotate/test").status_code == 503
    cid = add_conn(client)
    ok = client.post(f"/api/annotate/connections/{cid}/test")
    assert ok.status_code == 200, ok.text
    assert ok.json()["ms"] >= 0
    assert client.post("/api/annotate/test").status_code == 200
    assert len(jev.bodies()) == 2
    jev.reply = httpx.Response(401, json={"error": "invalid key"})
    bad = client.post(f"/api/annotate/connections/{cid}/test")
    assert bad.status_code == 502
    assert bad.json()["detail"] == "测试连接: HTTP 401: invalid key"


def test_keys_can_be_set_but_never_read_back(client: TestClient, jev):
    assert key_status(client) == {"has_key": False, "source": None}
    cid = add_conn(client, key=" sk-jev ")
    assert key_status(client) == {"has_key": True, "source": "settings"}
    assert all("key" not in c or c["key"] is None for c in client.get("/api/annotate/connections").json())
    assert client.get(f"/api/settings/secret.decision_key.{cid}").status_code == 400
    assert client.put(f"/api/settings/secret.decision_key.{cid}", json={"value": "x"}).status_code == 400

    jev.answers = {"s2": choice("char"), "e2": choice("害羞")}
    assert client.post("/api/annotate/lines", json={**PAYLOAD, "targets": [1]}).status_code == 200
    assert jev.requests[-1].headers["authorization"] == "Bearer sk-jev"

    assert client.put(f"/api/annotate/connections/{cid}/key", json={"key": ""}).status_code == 204
    assert key_status(client) == {"has_key": False, "source": None}


def test_the_environment_key_is_a_fixed_current_connection(client: TestClient, jev, with_key):
    cid = add_conn(client, key="from-page")
    assert key_status(client) == {"has_key": True, "source": "env"}
    listed = client.get("/api/annotate/connections").json()
    assert (listed[0]["id"], listed[0]["env"], listed[0]["current"]) == ("env", True, True)
    assert client.put("/api/annotate/current", json={"id": cid}).status_code == 409
    assert client.delete("/api/annotate/connections/env").status_code == 409


def test_warmup_opens_a_connection_only_with_a_key(client: TestClient, jev):
    assert client.post("/api/annotate/warmup").status_code == 204
    assert jev.requests == []
    add_conn(client)
    assert client.post("/api/annotate/warmup").status_code == 204
    assert [r.method for r in jev.requests] == ["GET"]
    jev.reply = httpx.ConnectError("down")
    assert client.post("/api/annotate/warmup").status_code == 204
```

7. 「地址、模型名(走中转)」那一节(`RELAY = …` 到 `test_the_environment_address_wins` 结束)整段换成:

```python
# ---- 连接:地址、模型名、格式 ----

RELAY = "https://relay.example.com/v1/systemone"


def test_a_new_connection_uses_the_official_address_by_default(client: TestClient):
    add_conn(client, key=None)
    (c,) = client.get("/api/annotate/connections").json()
    assert (c["url"], c["default_url"], c["model"], c["default_model"], c["current"]) == (
        "", "https://api.typesafe.ai/v1/systemone", "", "jev-latest", True)
    body = client.get("/api/annotate/status").json()
    assert (body["url"], body["model"], body["url_source"], body["connection_name"], body["format"]) == (
        "https://api.typesafe.ai/v1/systemone", "jev-latest", "default", "测试连接", "systemone")


def test_a_relay_address_and_model_name_are_used(client: TestClient, jev):
    cid = add_conn(client, url=f" {RELAY} ", model="typesafe/jev")
    body = client.get("/api/annotate/status").json()
    assert (body["url"], body["model"], body["url_source"], body["model_source"]) == (
        RELAY, "typesafe/jev", "settings", "settings")
    jev.answers = {"s2": choice("char")}
    assert client.post("/api/annotate/lines", json={**PAYLOAD, "targets": [1]}).status_code == 200
    req = [r for r in jev.requests if r.method == "POST"][-1]
    assert str(req.url) == RELAY
    assert json.loads(req.content)["model"] == "typesafe/jev"
    client.post("/api/annotate/warmup")
    assert str(jev.requests[-1].url) == "https://relay.example.com/"
    # 清空 = 回到官方的
    r = client.put(f"/api/annotate/connections/{cid}", json={"name": "测试连接", "format": "systemone", "url": "", "model": ""})
    assert r.status_code == 200
    assert client.get("/api/annotate/status").json()["url_source"] == "default"


@pytest.mark.parametrize(
    "change",
    [{"url": "relay.example.com"}, {"name": ""}, {"format": "nope"}, {"model": "m" * 101}],
)
def test_bad_connections_are_rejected(client: TestClient, change):
    body = {"name": "x", "format": "systemone", "url": "", "model": "", **change}
    assert client.post("/api/annotate/connections", json=body).status_code == 422


def test_unknown_connections_are_404(client: TestClient):
    body = {"name": "x", "format": "systemone", "url": "", "model": ""}
    assert client.put("/api/annotate/connections/nope", json=body).status_code == 404
    assert client.delete("/api/annotate/connections/nope").status_code == 404
    assert client.put("/api/annotate/connections/nope/key", json={"key": "k"}).status_code == 404
    assert client.put("/api/annotate/current", json={"id": "nope"}).status_code == 404
    assert client.post("/api/annotate/connections/nope/test").status_code == 404


def test_switching_and_deleting_the_current_connection(client: TestClient, jev):
    a = add_conn(client, name="A")
    b = add_conn(client, fmt="google", name="B", key="AIza")
    assert client.put("/api/annotate/current", json={"id": b}).status_code == 204
    jev.answers = {"s2": choice("char")}
    assert client.post("/api/annotate/lines", json={**PAYLOAD, "targets": [1]}).status_code == 200
    req = [r for r in jev.requests if r.method == "POST"][-1]
    assert req.url.path == "/v1beta/decisions"
    assert req.headers["x-goog-api-key"] == "AIza"
    assert client.delete(f"/api/annotate/connections/{b}").status_code == 204
    assert client.post("/api/annotate/lines", json=PAYLOAD).status_code == 503
    assert client.put("/api/annotate/current", json={"id": a}).status_code == 204
    assert client.post("/api/annotate/lines", json={**PAYLOAD, "targets": [1]}).status_code == 200


@pytest.mark.parametrize(("fmt", "path", "tokens"), [("google", "/v1beta/decisions", 456), ("openai", "/v1/decisions", 789)])
def test_google_and_openai_connections_annotate_lines(client: TestClient, jev, day, fmt, path, tokens):
    add_conn(client, fmt=fmt)
    jev.answers = {"bg1": choice("食堂", 0.92), "bgm1": choice("不换", 0.88), "s2": choice("char", 0.95),
                   "e2": choice("微笑", 0.74)}
    r = client.post("/api/annotate/lines", json=PAYLOAD)
    assert r.status_code == 200, r.text
    assert r.json()["tokens"] == tokens
    assert r.json()["lines"][0]["bg"] == "食堂"
    assert r.json()["lines"][1]["emotion"] == "微笑"
    (req,) = [x for x in jev.requests if x.method == "POST"]
    assert req.url.path == path
    assert "state" not in json.loads(req.content)


def test_a_one_option_question_is_not_sent(client: TestClient, jev):
    add_conn(client, fmt="google")
    one = {**PAYLOAD, "targets": [1], "emotions": [{"label": "微笑"}], "ask_speaker": False}
    r = client.post("/api/annotate/lines", json=one)
    assert r.status_code == 200, r.text
    assert r.json()["lines"][0]["emotion"] == "微笑"
    assert r.json()["lines"][0]["confidence"] == {"emotion": 1.0}
    assert jev.bodies() == []


def test_a_content_block_is_reported_in_the_upstream_words(client: TestClient, jev, day):
    add_conn(client, fmt="google", name="Google")
    jev.reply = httpx.Response(400, json={"error": {"code": "prohibited_content", "message": "blocked"}})
    r = client.post("/api/annotate/lines", json={**PAYLOAD, "targets": [1]})
    assert (r.status_code, r.json()["detail"]) == (502, "Google: HTTP 400: prohibited_content blocked")
    jev.reply = httpx.Response(200, json={"prompt_feedback": {"block_reason": "safety"}})
    r = client.post("/api/annotate/lines", json={**PAYLOAD, "targets": [1]})
    assert (r.status_code, r.json()["detail"]) == (502, "Google: blocked: safety")
    assert client.get("/api/annotate/usage").json()["current"]["today"] == {"requests": 0, "tokens": 0}
```

8. 用量那一节:`test_usage_counts_every_call_per_day`、`test_a_raced_request_counts_twice`、`test_failed_calls_are_not_counted` 里所有 `client.get("/api/annotate/usage").json()` 后面取 `["today"]` / `u["…"]` 的地方改成取 `["current"]`(比如 `u = client.get(...).json()["current"]`;第一句断言改成 `assert client.get("/api/annotate/usage").json() == {"current": {"today": empty, "week": empty, "month": empty, "all": empty}, "everyone": {"today": empty, "week": empty, "month": empty, "all": empty}}`)。这三个测试用的是 `with_key`(环境变量那条),不用改别的。再在这一节末尾加:

```python
def test_usage_is_shown_for_the_current_connection_and_everyone(client: TestClient, jev, day):
    a = add_conn(client, name="A")
    b = add_conn(client, fmt="google", name="B")
    jev.answers = {"s2": choice("char")}
    client.post("/api/annotate/lines", json={**PAYLOAD, "targets": [1]})
    client.put("/api/annotate/current", json={"id": b})
    client.post("/api/annotate/lines", json={**PAYLOAD, "targets": [1]})
    u = client.get("/api/annotate/usage").json()
    assert u["current"]["today"] == {"requests": 1, "tokens": 456}
    assert u["everyone"]["today"] == {"requests": 2, "tokens": 1234 + 456}
    assert a != b
```

9. 删掉文件末尾整段「Google Gemini Decisions API (gemini-decision-1)」(`class FakeGoogleDecision` 到最后一个 `test_google_decision_relay_and_sk_keys_include_bearer_authorization`):它们测的东西已经由上面的连接测试和 `test_decision_formats.py` 覆盖。

Run: `PYTEST tests/test_annotate_api.py`
Expected: FAIL(`/api/annotate/connections` 404 等)

- [ ] **Step 2: 换掉 client.py**

`AnimaBackend/app/annotate/client.py` 整个换成:

```python
"""和决策模型说话:进程里一个常驻的 httpx 客户端,连接复用。

每次新建连接都要重新握手:实测一句的判断新连接要 0.54 秒(p50),复用连接 0.16 秒。
所以客户端只建一次;玩家发消息时前端先叫一声 warmup,LLM 还在想的时候把连接连好。

连哪儿、用哪种格式、用哪个 key 由连接列表决定(app/annotate/connections.py);
三种格式(System One / Google / OpenAI)的换算在 app/annotate/formats.py。
"""

import asyncio
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from app.annotate import formats
from app.annotate.connections import Resolved
from app.tts.http import _ssl_context

# 一句的判断通常 0.2 秒;过了这么久还没回,这句就不标了(前端照没标处理)
TIMEOUT = 8.0
# 过了这么久还没回就再发一份(见 ask)
HEDGE_AFTER = 1.0


class JevError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT,
        verify=_ssl_context(),
        limits=httpx.Limits(max_connections=16, max_keepalive_connections=8, keepalive_expiry=300),
    )


_client: httpx.AsyncClient | None = None


def _shared() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = make_client()
    return _client


def reset() -> None:
    """测试用:下次按当前的 make_client 重新建"""
    global _client
    _client = None


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/"


def _error(name: str, e: BaseException | None, r: httpx.Response | None, url: str) -> JevError:
    if isinstance(e, httpx.TimeoutException):
        return JevError(504, f"{name} 判断超时({TIMEOUT:.0f} 秒没回)")
    if e is not None:
        return JevError(502, f"连不上 {name}({urlsplit(url).netloc}):{e}")
    assert r is not None
    return JevError(502, f"{name}: {formats.http_error(r.status_code, r.text)}")


@dataclass(frozen=True)
class Answer:
    answers: dict
    # 输入 token:先回来的那份报的
    tokens: int
    ms: int
    # 发出去了几份(0 = 全在本地判完,1,或者重发以后 2):记用量时都算
    sent: int


async def ask(target: Resolved, state, questions: dict) -> Answer:
    """用这条连接问一次。失败抛 JevError。

    过了 HEDGE_AFTER 秒还没回就再发一份一样的,先回来的算数:实测 2464 次里有 1.5% 超过
    1.5 秒、最慢 28 秒,重发的那份通常 0.2 秒就回来。只有慢的那些多花一次钱
    """
    c = target.conn
    url = c.effective_url
    prep = formats.prepare(c.format, c.effective_model, target.key, url, state, questions)
    if prep.body is None:
        return Answer(prep.local, 0, 0, 0)
    started = time.perf_counter()

    def post() -> asyncio.Task:
        return asyncio.create_task(_shared().post(url, json=prep.body, headers=prep.headers))

    pending: set[asyncio.Task] = {post()}
    done, _ = await asyncio.wait(pending, timeout=HEDGE_AFTER)
    if not done:
        pending.add(post())
    sent = len(pending)
    failure: tuple[BaseException | None, httpx.Response | None] = (None, None)
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                e = task.exception()
                r = None if e is not None else task.result()
                if r is not None and r.status_code == 200:
                    ms = round((time.perf_counter() - started) * 1000)
                    try:
                        data = r.json()
                    except ValueError:
                        data = None
                    if not isinstance(data, dict):
                        # 回了 200 但不是 JSON 对象(网关的错误页之类):当成服务出错,别 500
                        raise JevError(502, f"{c.name} 返回的不是 JSON")
                    try:
                        answers, tokens = formats.parse(c.format, data, prep.local)
                    except formats.FormatError as err:
                        raise JevError(502, f"{c.name}: {err}") from err
                    return Answer(answers, tokens, ms, sent)
                failure = (e, r)
    finally:
        for task in pending:
            task.cancel()
    raise _error(c.name, *failure, url)


async def warmup(url: str) -> None:
    """先把连接连上(GET 那台主机的首页,回 404 也算连上了)。连不上不报错"""
    try:
        await _shared().get(_origin(url))
    except httpx.HTTPError:
        pass
```

然后删掉 `AnimaBackend/app/annotate/google_decision.py`:`git rm AnimaBackend/app/annotate/google_decision.py`。

- [ ] **Step 3: 改 config.py**

`AnimaBackend/app/config.py` 删掉 PR #9 加的这六行(注释两行 + 四个设置):

```python
    # 判断模型提供方("jev" | "google");不设则用 Jev 页里选的,再没有默认 "jev"
    decision_provider: str | None = None
    # Google Decision(gemini-decision-1)的 key、地址和模型名;不设则用 Jev 页里填的或官方默认
    google_decision_api_key: str | None = None
    google_decision_base_url: str | None = None
    google_decision_model: str | None = None
```

`jev_api_key` 上面的注释改成 `# Jev(TypeSafe)的 key:设了就多一条只读的「Jev(环境变量)」决策模型连接并固定为当前(app/annotate/connections.py)`;`jev_base_url` 上面的注释改成 `# 那条环境变量连接的地址和模型名;不设就用官方的`。

- [ ] **Step 4: 改接口**

`AnimaBackend/app/api/annotate.py`:

1. 文件头第一行改成 `"""Decision 模型标注:LLM 写好的句子 → 每句谁说的、什么表情、场景和音乐换没换、该不该出 CG。`
2. import 加:`from app.annotate import connections as conns` 和 `from app.annotate import formats`。
3. 把 `class StatusOut` 到 `def _ask` 结束(含 `ProviderIn`、`EndpointIn`、`KeyIn`、`_missing_key_message`)整段换成:

```python
class StatusOut(BaseModel):
    """当前连接的摘要;没有当前连接时 has_key=False,地址和模型名是 System One 的官方值"""

    has_key: bool
    # env = 环境变量那条;settings = 页面上填的;没 key 时 None
    source: str | None
    url: str
    model: str
    url_source: str
    model_source: str
    default_url: str
    default_model: str
    connection_id: str | None = None
    connection_name: str | None = None
    format: str | None = None


class ConnectionOut(BaseModel):
    id: str
    name: str
    format: str
    url: str
    model: str
    default_url: str
    default_model: str
    has_key: bool
    env: bool
    current: bool


class ConnectionIn(BaseModel):
    name: Annotated[str, StringConstraints(max_length=200)]
    format: str
    url: Annotated[str, StringConstraints(max_length=500)] = ""
    model: Annotated[str, StringConstraints(max_length=200)] = ""


class KeyIn(BaseModel):
    key: Annotated[str, StringConstraints(max_length=500)]


class CurrentIn(BaseModel):
    id: str


MISSING_KEY = "还没设 Decision 模型的连接或 key(插件抽屉「Decision 模型」页里填)"


def _choices(items: list[ChoiceIn]) -> list[Choice]:
    return [Choice(c.label, tuple(c.aliases), c.description) for c in items]


async def _ask(db: Session, state, questions: dict, target: conns.Resolved | None = None) -> jev.Answer:
    """用这条连接(默认当前那条)问一次,回来以后按连接记用量;没 key 回 503,出错按 JevError 回"""
    target = target or conns.resolve_current(db)
    if target is None:
        raise HTTPException(503, MISSING_KEY)
    try:
        answer = await jev.ask(target, state, questions)
    except jev.JevError as e:
        raise HTTPException(e.status, e.message) from e
    if answer.sent:
        usage.record(db, target.conn.id, answer.sent, answer.tokens * answer.sent)
    return answer
```

4. `annotate_lines` 开头的

```python
    provider, _ = jev.provider_source(db)
    key, _ = jev.key_source(db, provider)
    if not key:
        raise HTTPException(503, _missing_key_message(provider))
```

换成

```python
    target = conns.resolve_current(db)
    if target is None:
        raise HTTPException(503, MISSING_KEY)
```

并把这个函数里的 `await _ask(db, state, questions)` 改成 `await _ask(db, state, questions, target)`。

5. 从 `@router.post("/test", …)` 开始到文件末尾整段换成:

```python
class TryOut(BaseModel):
    ms: int


TEST_QUESTION = {
    "ok": {
        "type": "choice",
        "instructions": "这句话是在打招呼吗?",
        "criteria": {"yes": "是打招呼", "no": "不是"},
    }
}


@router.post("/test", response_model=TryOut)
async def try_current(db: Session = Depends(get_db)):
    """用当前连接问一道小题:通了回耗时,不通回原因"""
    answer = await _ask(db, "你好,欢迎回来!", TEST_QUESTION)
    return TryOut(ms=answer.ms)


def _get_or_404(db: Session, cid: str) -> conns.Connection:
    try:
        return conns.get(db, cid)
    except KeyError:
        raise HTTPException(404, "没有这条连接") from None


@router.post("/connections/{cid}/test", response_model=TryOut)
async def try_connection(cid: str, db: Session = Depends(get_db)):
    """用这条连接(不一定是当前的)问一道小题"""
    _get_or_404(db, cid)
    target = conns.resolve(db, cid)
    if target is None:
        raise HTTPException(503, "这条连接还没填 key")
    answer = await _ask(db, "你好,欢迎回来!", TEST_QUESTION, target)
    return TryOut(ms=answer.ms)


@router.post("/warmup", status_code=204)
async def warmup(db: Session = Depends(get_db)):
    """玩家发消息时叫一声:LLM 还在想的时候先把到当前连接的连接连好"""
    target = conns.resolve_current(db)
    if target is not None:
        await jev.warmup(target.conn.effective_url)
    return Response(status_code=204)


def _connection_out(c: conns.Connection, current: str | None) -> ConnectionOut:
    url, model = formats.DEFAULTS[c.format]
    return ConnectionOut(id=c.id, name=c.name, format=c.format, url=c.url, model=c.model, default_url=url,
                         default_model=model, has_key=c.has_key, env=c.env, current=c.id == current)


@router.get("/status", response_model=StatusOut)
def status(db: Session = Depends(get_db)):
    cid = conns.current_id(db)
    if cid is None:
        url, model = formats.DEFAULTS["systemone"]
        return StatusOut(has_key=False, source=None, url=url, model=model, url_source="default",
                         model_source="default", default_url=url, default_model=model)
    c = conns.get(db, cid)
    default_url, default_model = formats.DEFAULTS[c.format]
    src = "env" if c.env else "settings"
    return StatusOut(
        has_key=c.has_key,
        source=src if c.has_key else None,
        url=c.effective_url,
        model=c.effective_model,
        url_source=src if c.url else "default",
        model_source=src if c.model else "default",
        default_url=default_url,
        default_model=default_model,
        connection_id=c.id,
        connection_name=c.name,
        format=c.format,
    )


def _rule_errors(fn):
    """连接的增删改:校验不过 422、没这条 404、环境变量那条 409"""
    try:
        return fn()
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except KeyError:
        raise HTTPException(404, "没有这条连接") from None
    except PermissionError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/connections", response_model=list[ConnectionOut])
def list_connections(db: Session = Depends(get_db)):
    current = conns.current_id(db)
    return [_connection_out(c, current) for c in conns.list_connections(db)]


@router.post("/connections", response_model=ConnectionOut, status_code=201)
def create_connection(req: ConnectionIn, db: Session = Depends(get_db)):
    c = _rule_errors(lambda: conns.create(db, req.name, req.format, req.url, req.model))
    return _connection_out(c, conns.current_id(db))


@router.put("/connections/{cid}", response_model=ConnectionOut)
def update_connection(cid: str, req: ConnectionIn, db: Session = Depends(get_db)):
    c = _rule_errors(lambda: conns.update(db, cid, req.name, req.format, req.url, req.model))
    return _connection_out(c, conns.current_id(db))


@router.delete("/connections/{cid}", status_code=204)
def delete_connection(cid: str, db: Session = Depends(get_db)):
    _rule_errors(lambda: conns.delete(db, cid))
    return Response(status_code=204)


@router.put("/connections/{cid}/key", status_code=204)
def put_key(cid: str, req: KeyIn, db: Session = Depends(get_db)):
    """只能写、不能读;传空串就删掉"""
    _rule_errors(lambda: conns.set_key(db, cid, req.key))
    return Response(status_code=204)


@router.put("/current", status_code=204)
def put_current(req: CurrentIn, db: Session = Depends(get_db)):
    _rule_errors(lambda: conns.set_current(db, req.id))
    return Response(status_code=204)


class TotalOut(BaseModel):
    requests: int
    tokens: int


class PeriodsOut(BaseModel):
    today: TotalOut
    week: TotalOut
    month: TotalOut
    all: TotalOut


class UsageOut(BaseModel):
    # 当前连接的;没有当前连接时全是 0
    current: PeriodsOut
    # 所有连接加起来
    everyone: PeriodsOut


def _periods(totals: dict[str, usage.Total]) -> PeriodsOut:
    return PeriodsOut(**{k: TotalOut(requests=v.requests, tokens=v.tokens) for k, v in totals.items()})


@router.get("/usage", response_model=UsageOut)
def get_usage(db: Session = Depends(get_db)):
    """用了多少 token:今天、这 7 天(含今天)、这个月、全部。只数 token 不算钱"""
    cid = conns.current_id(db)
    current = usage.summary(db, cid) if cid is not None else {k: usage.Total(0, 0) for k in ("today", "week", "month", "all")}
    return UsageOut(current=_periods(current), everyone=_periods(usage.summary(db, None)))
```

- [ ] **Step 5: 跑后端测试**

Run: `PYTEST tests/test_annotate_api.py tests/test_decision_formats.py tests/test_decision_connections.py`
Expected: 全部 PASS

Run: `PYTEST tests/`(全套,约 1–2 分钟)
Expected: 全部 PASS(只有原来就跳过的那几个跳过)。有别的测试引用 `jev_client.JEV_URL`、`google_decision`、`settings.decision_provider` 的话照新名字改。

- [ ] **Step 6: 提交**

```bash
git add -A AnimaBackend/app/annotate AnimaBackend/app/api/annotate.py AnimaBackend/app/config.py AnimaBackend/tests/test_annotate_api.py
git commit -m "feat(decision): annotate through the current decision model connection - connection CRUD, per-connection test, status and usage for the current connection and everyone; upstream errors shown in their own words; the provider switch from PR #9 is replaced"
```

---

### Task 4: 判断结果带上「没过门槛」的那项(按段测试要用)

**Files:**
- Modify: `AnimaBackend/app/annotate/judge.py`(`LineDecision`、`_cg_decision`、`decide`)
- Modify: `AnimaBackend/app/api/annotate.py`(`LineDecisionOut` 加 `near`)
- Test: `AnimaBackend/tests/test_annotate_api.py`(加一个测试)

**Interfaces:**
- Produces:`LineDecision.near: dict[str, tuple[str, float]]`,键是 `speaker` / `bg` / `bgm` / `cg`,值是 (选的那项, 把握);只在「选了别的但把握没过门槛、所以没换」时有。接口里每行多一个 `near: {"bg": ["食堂", 0.42]}`(默认 `{}`)

- [ ] **Step 1: 写失败的测试**

加到 `test_annotate_api.py` 末尾:

```python
def test_picks_below_the_threshold_come_back_as_near(client: TestClient, jev, with_key):
    jev.answers = {
        "bg1": choice("食堂", 0.42),
        "bgm1": choice("紧张", 0.3),
        "s2": choice("user", 0.5),
        "e2": choice("微笑", 0.9),
    }
    r = client.post("/api/annotate/lines", json=PAYLOAD)
    assert r.status_code == 200, r.text
    first, second = r.json()["lines"]
    assert first["bg"] is None and first["bgm"] is None
    assert first["near"] == {"bg": ["食堂", 0.42], "bgm": ["紧张", 0.3]}
    assert second["speaker"] == "char"
    assert second["near"] == {"speaker": ["user", 0.5]}
    jev.answers = {"bg1": choice("食堂", 0.92), "s2": choice("char", 0.95)}
    r = client.post("/api/annotate/lines", json=PAYLOAD)
    assert all(line["near"] == {} for line in r.json()["lines"])
```

Run: `PYTEST tests/test_annotate_api.py::test_picks_below_the_threshold_come_back_as_near`
Expected: FAIL,`KeyError: 'near'`

- [ ] **Step 2: 改 judge.py**

`LineDecision` 的 `confidence` 后面加一行:

```python
    # 选了别的但把握没过门槛、所以没换的:{"bg": ("食堂", 0.42)}(按段测试显示成淡的小签)
    near: dict[str, tuple[str, float]] = field(default_factory=dict)
```

`_cg_decision` 改成返回四项(最后一项是没过门槛时最高的那张和加起来的把握):

```python
def _cg_decision(inp: AnnotateInput, answers: dict, name: str) -> tuple[str | None, bool, float, tuple[str, float] | None]:
```

函数体里三处 `return` 改成:`return None, False, 0.0, None`(开头没答那处)、`return None, inp.scene.cg is not None, probs[off], None`、`return max(others, key=lambda k: others[k]), False, total, None`;最后一行 `return None, False, 0.0` 换成:

```python
    if others:
        return None, False, 0.0, (max(others, key=lambda k: others[k]), total)
    return None, False, 0.0, None
```

`decide` 里:
- `conf: dict[str, float] = {}` 下面加 `near: dict[str, tuple[str, float]] = {}`
- 说话人那段的 `if who:` 下面加:

```python
                if who and who != "char" and who_conf < t.speaker:
                    near["speaker"] = (who, who_conf)
```

- 场景:`if where and where != keep_key(inp.bgs) and where != inp.scene.bg and p >= t.bg:` 那个 if 后面接:

```python
                elif where and where != keep_key(inp.bgs) and where != inp.scene.bg:
                    near["bg"] = (where, p)
```

- 音乐同理:

```python
                elif tune and tune != keep_key(inp.bgms) and tune != inp.scene.bgm:
                    near["bgm"] = (tune, p)
```

- CG:`cg, cg_off, p = _cg_decision(...)` 改成 `cg, cg_off, p, cg_near = _cg_decision(...)`,`if cg or cg_off:` 那段后面加 `elif cg_near: near["cg"] = cg_near`
- 最后 `out.append(LineDecision(i, speaker, emotion, bg, bgm, cg, cg_off, tone, conf))` 改成 `out.append(LineDecision(i, speaker, emotion, bg, bgm, cg, cg_off, tone, conf, near))`

- [ ] **Step 3: 改接口的输出**

`app/api/annotate.py` 的 `class LineDecisionOut` 末尾加 `near: dict[str, tuple[str, float]] = {}`;把 decision 转成 `LineDecisionOut` 的地方(搜 `LineDecisionOut(`)照 `confidence` 一样把 `near=d.near` 带上。

- [ ] **Step 4: 跑测试**

Run: `PYTEST tests/test_annotate_api.py tests/test_annotate_judge.py`(没有后一个文件就只跑前一个;`grep -l "decide(" tests/` 找到用 decide 的测试一起跑)
Expected: 全部 PASS。原有断言整行比对 `lines` 的(比如 `test_annotate_does_not_call_jev_when_nothing_is_asked`)要在期望里补 `"near": {}`。

- [ ] **Step 5: 提交**

```bash
git add AnimaBackend/app/annotate/judge.py AnimaBackend/app/api/annotate.py AnimaBackend/tests/
git commit -m "feat(decision): each line also reports picks that did not reach the threshold (speaker, scene, music, CG), for the per-line test"
```

---

### Task 5: 前端接口类型和连接的小工具

**Files:**
- Modify: `frontend/src/debug/lib/api.ts`
- Create: `frontend/src/debug/plugins/decisionConnections.ts`
- Test: `frontend/src/debug/plugins/decisionConnections.test.ts`
- Modify: `frontend/src/debug/plugins/jev.ts`(`JevDecision` 加 `near`)

**Interfaces:**
- Consumes: Task 3 的 HTTP 接口
- Produces:
  - `api.ts`:`type DecisionFormat = 'systemone' | 'google' | 'openai'`;`interface DecisionConnection { id; name; format; url; model; default_url; default_model; has_key; env; current }`;`interface DecisionConnectionInput { name; format; url; model }`;`JevKeyStatus` 去掉 `provider` / `provider_source`,加 `connection_id?: string | null; connection_name?: string | null; format?: DecisionFormat | null`;`JevUsage` 改成 `{ current: JevUsagePeriods; everyone: JevUsagePeriods }`(`JevUsagePeriods = { today; week; month; all }`,每格 `JevUsageTotal`)
  - `debugApi`:`decisionConnections()`、`createDecisionConnection(input)`、`updateDecisionConnection(id, input)`、`deleteDecisionConnection(id)`、`setDecisionKey(id, key)`、`setDecisionCurrent(id)`、`testDecisionConnection(id)`;删掉 `setDecisionProvider`、`setJevKey`、`setJevEndpoint`
  - `decisionConnections.ts`:`FORMAT_LABEL`、`FORMATS`、`DECISION_TEMPLATES`、`templateInput(t, list)`、`uniqueName(base, list)`、`looksLikeUrl(v)`、`canSave(input, template?)`
  - `jev.ts`:`JevDecision.near?: Record<string, [string, number]>`

- [ ] **Step 1: 写失败的测试**

`frontend/src/debug/plugins/decisionConnections.test.ts`:

```ts
import { describe, expect, it } from 'vitest';
import type { DecisionConnection } from '../lib/api';
import { DECISION_TEMPLATES, FORMAT_LABEL, canSave, looksLikeUrl, templateInput, uniqueName } from './decisionConnections';

const conn = (name: string): DecisionConnection => ({
  id: name,
  name,
  format: 'systemone',
  url: '',
  model: '',
  default_url: 'https://api.typesafe.ai/v1/systemone',
  default_model: 'jev-latest',
  has_key: false,
  env: false,
  current: false,
});

describe('decision connections', () => {
  it('每种格式都有名字', () => {
    expect(FORMAT_LABEL).toEqual({ systemone: 'System One', google: 'Google', openai: 'OpenAI' });
  });

  it('模板覆盖三种格式,官方的地址和模型名留空', () => {
    const byId = Object.fromEntries(DECISION_TEMPLATES.map((t) => [t.id, t]));
    expect(byId.jev).toMatchObject({ name: 'Jev 官方', format: 'systemone', url: '', model: '' });
    expect(byId.google).toMatchObject({ format: 'google', url: '', model: '' });
    expect(byId.openai).toMatchObject({ format: 'openai', url: '', model: '' });
    expect(byId.openrouter).toMatchObject({ format: 'systemone', url: 'https://openrouter.ai/api/v1/systemone' });
    expect(byId.alibaba.needUrl).toBe(true);
  });

  it('同名的自动加序号', () => {
    expect(uniqueName('Jev 官方', [])).toBe('Jev 官方');
    expect(uniqueName('Jev 官方', [conn('Jev 官方')])).toBe('Jev 官方 2');
    expect(uniqueName('Jev 官方', [conn('Jev 官方'), conn('Jev 官方 2')])).toBe('Jev 官方 3');
  });

  it('从模板拿到新建用的表单', () => {
    const t = DECISION_TEMPLATES.find((x) => x.id === 'openrouter')!;
    expect(templateInput(t, [conn('OpenRouter')])).toEqual({
      name: 'OpenRouter 2',
      format: 'systemone',
      url: 'https://openrouter.ai/api/v1/systemone',
      model: 'typesafe/jev-1.14',
    });
  });

  it('地址要像网址;要填地址的模板没填不能存', () => {
    expect(looksLikeUrl('https://x.example.com/v1')).toBe(true);
    expect(looksLikeUrl('x.example.com')).toBe(false);
    const ali = DECISION_TEMPLATES.find((x) => x.id === 'alibaba')!;
    expect(canSave({ name: 'a', format: 'systemone', url: '', model: '' }, ali)).toBe(false);
    expect(canSave({ name: 'a', format: 'systemone', url: 'https://ws.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/systemone', model: '' }, ali)).toBe(true);
    expect(canSave({ name: ' ', format: 'systemone', url: '', model: '' })).toBe(false);
    expect(canSave({ name: 'a', format: 'systemone', url: 'bad', model: '' })).toBe(false);
    expect(canSave({ name: 'a', format: 'google', url: '', model: '' })).toBe(true);
  });
});
```

Run: `npx vitest run src/debug/plugins/decisionConnections.test.ts`
Expected: FAIL(模块不存在)

- [ ] **Step 2: 写 decisionConnections.ts**

```ts
import type { DecisionConnection, DecisionConnectionInput, DecisionFormat } from '../lib/api';

/**
 * Decision 模型的连接(设计 docs/superpowers/specs/2026-12-04-decision-models-design.md):
 * 三种格式的名字、新建用的模板、表单的检查。连接本身存在后端(/api/annotate/connections)。
 */

export const FORMATS: readonly DecisionFormat[] = ['systemone', 'google', 'openai'];

export const FORMAT_LABEL: Record<DecisionFormat, string> = {
  systemone: 'System One',
  google: 'Google',
  openai: 'OpenAI',
};

export interface DecisionTemplate {
  id: string;
  name: string;
  format: DecisionFormat;
  /** 空 = 这种格式的官方地址 */
  url: string;
  model: string;
  /** 地址必须自己填(比如阿里百炼的地址里带工作空间 ID) */
  needUrl?: boolean;
  /** 地址框的占位提示 */
  urlHint?: string;
}

export const DECISION_TEMPLATES: readonly DecisionTemplate[] = [
  { id: 'jev', name: 'Jev 官方', format: 'systemone', url: '', model: '' },
  { id: 'openrouter', name: 'OpenRouter', format: 'systemone', url: 'https://openrouter.ai/api/v1/systemone', model: 'typesafe/jev-1.14' },
  {
    id: 'alibaba',
    name: '阿里百炼',
    format: 'systemone',
    url: '',
    model: 'decision-model',
    needUrl: true,
    urlHint: 'https://<工作空间ID>.<地域>.maas.aliyuncs.com/compatible-mode/v1/systemone',
  },
  { id: 'google', name: 'Google 官方', format: 'google', url: '', model: '' },
  { id: 'openai', name: 'OpenAI 官方', format: 'openai', url: '', model: '' },
  { id: 'custom', name: '自定义', format: 'systemone', url: '', model: '' },
];

export function uniqueName(base: string, list: readonly DecisionConnection[]): string {
  const names = new Set(list.map((c) => c.name));
  if (!names.has(base)) return base;
  let n = 2;
  while (names.has(`${base} ${n}`)) n += 1;
  return `${base} ${n}`;
}

export function templateInput(t: DecisionTemplate, list: readonly DecisionConnection[]): DecisionConnectionInput {
  return { name: uniqueName(t.name, list), format: t.format, url: t.url, model: t.model };
}

export const looksLikeUrl = (v: string) => /^https?:\/\/[^/\s]+/.test(v.trim());

/** 表单能不能存:名字不空、地址空着或像网址、要填地址的模板填了 */
export function canSave(input: DecisionConnectionInput, template?: DecisionTemplate): boolean {
  const url = input.url.trim();
  if (!input.name.trim()) return false;
  if (url && !looksLikeUrl(url)) return false;
  if (template?.needUrl && !url) return false;
  return true;
}
```

- [ ] **Step 3: 改 api.ts**

1. 删掉 `DecisionProvider` 类型和它的注释;`JevKeyStatus` 里删掉 `provider?` / `provider_source?` 两行,加:

```ts
  /** 当前连接;没有当前连接时为 null */
  connection_id?: string | null;
  connection_name?: string | null;
  format?: DecisionFormat | null;
```

2. 在 `JevKeyStatus` 前面加:

```ts
/** 决策模型的三种请求格式(后端 app/annotate/formats.py) */
export type DecisionFormat = 'systemone' | 'google' | 'openai';

/** 一条决策模型连接(后端 /api/annotate/connections);key 只能写,这里只有 has_key */
export interface DecisionConnection {
  id: string;
  name: string;
  format: DecisionFormat;
  /** 空 = 官方的(default_url) */
  url: string;
  model: string;
  default_url: string;
  default_model: string;
  has_key: boolean;
  /** 来自后端环境变量 JEV_API_KEY:只读,固定为当前 */
  env: boolean;
  current: boolean;
}

export interface DecisionConnectionInput {
  name: string;
  format: DecisionFormat;
  url: string;
  model: string;
}
```

3. `JevUsage` 换成:

```ts
export interface JevUsagePeriods {
  today: JevUsageTotal;
  /** 这 7 天(含今天) */
  week: JevUsageTotal;
  month: JevUsageTotal;
  all: JevUsageTotal;
}
/** 当前连接的、所有连接加起来的 */
export interface JevUsage {
  current: JevUsagePeriods;
  everyone: JevUsagePeriods;
}
```

4. `debugApi` 里 `setDecisionProvider`、`setJevKey`、`setJevEndpoint` 三个删掉,换成:

```ts
  /** Decision 模型的连接列表(环境变量那条在最前面) */
  decisionConnections: () => request<DecisionConnection[]>('/api/annotate/connections'),
  createDecisionConnection: (input: DecisionConnectionInput) =>
    request<DecisionConnection>('/api/annotate/connections', { method: 'POST', body: JSON.stringify(input) }),
  updateDecisionConnection: (id: string, input: DecisionConnectionInput) =>
    request<DecisionConnection>(`/api/annotate/connections/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(input),
    }),
  deleteDecisionConnection: (id: string) =>
    request<void>(`/api/annotate/connections/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** 只能写、不能读;空串 = 删掉 */
  setDecisionKey: (id: string, key: string) =>
    request<void>(`/api/annotate/connections/${encodeURIComponent(id)}/key`, { method: 'PUT', body: JSON.stringify({ key }) }),
  setDecisionCurrent: (id: string) =>
    request<void>('/api/annotate/current', { method: 'PUT', body: JSON.stringify({ id }) }),
  /** 用这条连接问一道小题:通了回耗时,不通抛出原因 */
  testDecisionConnection: (id: string) =>
    request<{ ms: number }>(`/api/annotate/connections/${encodeURIComponent(id)}/test`, { method: 'POST' }),
```

5. `plugins/jev.ts` 的 `JevDecision` 在 `confidence` 后面加:

```ts
  /** 选了别的但把握没过门槛、所以没换的(按段测试显示成淡的):{ bg: ['食堂', 0.42] }。后端是旧版时没有 */
  near?: Record<string, [string, number]>;
```

- [ ] **Step 4: 跑测试**

Run: `npx vitest run src/debug/plugins/decisionConnections.test.ts`
Expected: PASS
(`npx tsc -b --noEmit` 这时会因为 DebugApp / JevPage 还在用删掉的函数报错 —— Task 7 修,这里先不跑)

- [ ] **Step 5: 提交**

```bash
git add frontend/src/debug/lib/api.ts frontend/src/debug/plugins/decisionConnections.ts frontend/src/debug/plugins/decisionConnections.test.ts frontend/src/debug/plugins/jev.ts
git commit -m "feat(decision): frontend types and calls for decision model connections, the templates (Jev, OpenRouter, Alibaba, Google, OpenAI, custom) and form checks"
```

---

### Task 6: 连接列表和按段测试两个组件

**Files:**
- Create: `frontend/src/debug/components/decision/DecisionConnections.tsx`
- Create: `frontend/src/debug/components/decision/TrialCards.tsx`
- Create: `frontend/src/debug/components/decision/decision.css`
- Test: `frontend/src/debug/components/decision/decision.test.tsx`

**Interfaces:**
- Consumes: Task 5 的类型和 `decisionConnections.ts`;`JevTrial`(`plugins/jevRun.ts`)、`JevKinds` / `JevDecision`(`plugins/jev.ts`);`SettingRow`(`components/settings/SettingRow.tsx`,`control={{ kind: 'custom', render }}`);`DeleteButton`(`components/pluginFields.tsx`,`{ disabled, onConfirm, label? }`,点两下才删)
- Produces:
  - `interface DecisionControls { list: DecisionConnection[] | null; create(input): Promise<DecisionConnection>; update(id, input): Promise<void>; remove(id): Promise<void>; setKey(id, key): Promise<void>; setCurrent(id): Promise<void>; test(id): Promise<{ ms: number }> }`(从 `DecisionConnections.tsx` 导出)
  - `<DecisionConnections c={DecisionControls} notify={(kind, msg) => void} />`
  - `lineChips(d: JevDecision, kinds: JevKinds): { text: string; faint?: boolean }[]`、`<TrialCards trial={JevTrial} kinds={JevKinds} connectionName?={string} />`(从 `TrialCards.tsx` 导出)

- [ ] **Step 1: 写失败的测试**

`frontend/src/debug/components/decision/decision.test.tsx`:

```tsx
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { DecisionConnection } from '../../lib/api';
import type { JevDecision, JevKinds } from '../../plugins/jev';
import type { JevTrial } from '../../plugins/jevRun';
import { DecisionConnections, type DecisionControls } from './DecisionConnections';
import { TrialCards, lineChips } from './TrialCards';

const ALL: JevKinds = { sprite: true, bg: true, bgm: true, cg: true, player: true };

const dec = (over: Partial<JevDecision>): JevDecision => ({
  index: 0,
  speaker: null,
  emotion: null,
  bg: null,
  bgm: null,
  confidence: {},
  ...over,
});

describe('lineChips', () => {
  it('换了的带箭头和把握,没过门槛的变淡', () => {
    expect(
      lineChips(dec({ speaker: 'char', emotion: '微笑', bg: '食堂', confidence: { speaker: 0.95, emotion: 0.74, bg: 0.92 }, near: { bgm: ['紧张', 0.3] } }), ALL),
    ).toEqual([
      { text: '角色 0.95' },
      { text: '微笑 0.74' },
      { text: '场景 → 食堂 0.92' },
      { text: 'BGM 紧张 0.30', faint: true },
    ]);
  });

  it('说话人没过门槛时写「角色」,另一个淡的写判的那个', () => {
    expect(lineChips(dec({ speaker: 'char', confidence: { speaker: 0.5 }, near: { speaker: ['user', 0.5] } }), ALL)).toEqual([
      { text: '角色' },
      { text: '玩家 0.50', faint: true },
    ]);
  });

  it('只显示交给 Decision 的那几路', () => {
    const onlyBg: JevKinds = { sprite: false, bg: true, bgm: false, cg: false, player: false };
    expect(lineChips(dec({ speaker: 'char', emotion: '微笑', bg: '食堂', confidence: { bg: 0.9 } }), onlyBg)).toEqual([
      { text: '场景 → 食堂 0.90' },
    ]);
  });
});

describe('TrialCards', () => {
  it('每句一张卡,没判成的写原因', () => {
    const trial: JevTrial = {
      lines: [
        { index: 0, text: '两人走进了食堂。', speaker: null, decision: dec({ bg: '食堂', confidence: { bg: 0.92 } }) },
        { index: 1, text: '「哇,今天有咖喱!」', speaker: '星绘', decision: 'failed' },
      ],
      stats: { kinds: ['bg'], lines: 2, requests: 1, tokens: 1234, maxMs: 300, failed: 1, error: 'HTTP 429: rate limit' },
      ms: 300,
    } as JevTrial;
    const html = renderToStaticMarkup(<TrialCards trial={trial} kinds={ALL} connectionName="Jev 官方" />);
    expect(html).toContain('2 句 · 1 次请求 · 0.30 秒 · 1,234 token · Jev 官方');
    expect(html).toContain('两人走进了食堂。');
    expect(html).toContain('场景 → 食堂 0.92');
    expect(html).toContain('没判成:HTTP 429: rate limit');
  });
});

const conn = (over: Partial<DecisionConnection>): DecisionConnection => ({
  id: 'a',
  name: 'Jev 官方',
  format: 'systemone',
  url: '',
  model: '',
  default_url: 'https://api.typesafe.ai/v1/systemone',
  default_model: 'jev-latest',
  has_key: true,
  env: false,
  current: true,
  ...over,
});

const controls = (list: DecisionConnection[] | null): DecisionControls => ({
  list,
  create: async () => conn({}),
  update: async () => {},
  remove: async () => {},
  setKey: async () => {},
  setCurrent: async () => {},
  test: async () => ({ ms: 1 }),
});

describe('DecisionConnections', () => {
  it('列出连接,当前那条写「当前」、别的有「设为当前」,当前那条的表单展开', () => {
    const html = renderToStaticMarkup(
      <DecisionConnections c={controls([conn({}), conn({ id: 'b', name: 'Google 反代', format: 'google', current: false })])} notify={() => {}} />,
    );
    expect(html).toContain('Jev 官方');
    expect(html).toContain('Google 反代');
    expect(html).toContain('System One');
    expect(html).toContain('当前');
    expect(html).toContain('设为当前');
    expect(html).toContain('https://api.typesafe.ai/v1/systemone'); // 地址框的占位
    expect(html).toContain('+ 新建');
  });

  it('环境变量那条只读', () => {
    const html = renderToStaticMarkup(<DecisionConnections c={controls([conn({ id: 'env', env: true, name: 'Jev(环境变量)' })])} notify={() => {}} />);
    expect(html).toContain('来自后端环境变量 JEV_API_KEY');
    expect(html).not.toContain('设为当前');
  });

  it('后端是旧版时说一句', () => {
    expect(renderToStaticMarkup(<DecisionConnections c={controls(null)} notify={() => {}} />)).toContain('重启后端');
  });
});
```

Run: `npx vitest run src/debug/components/decision`
Expected: FAIL(模块不存在)

- [ ] **Step 2: 写 TrialCards.tsx**

```tsx
import type { JevDecision, JevKinds } from '../../plugins/jev';
import type { JevTrial } from '../../plugins/jevRun';
import './decision.css';

/**
 * Decision 模型页右边的「按段测试」:用最新一条回复判一遍,每句一张小卡
 * (设计 docs/superpowers/specs/2026-12-04-decision-models-design.md 4.2)。
 * 第一行序号 + 句子;第二行一排小签。换了的带「→」和把握;选了别的但没过门槛的变淡。
 */

const SPEAKER_NAME: Record<string, string> = { char: '角色', user: '玩家', other: '别人', none: '不是说话' };

export interface Chip {
  text: string;
  faint?: boolean;
}

const num = (v: number) => v.toFixed(2);
const withConf = (v: number | undefined) => (v === undefined ? '' : ` ${num(v)}`);

export function lineChips(d: JevDecision, kinds: JevKinds): Chip[] {
  const out: Chip[] = [];
  const near = d.near ?? {};
  if ((kinds.sprite || kinds.player) && d.speaker) {
    // 没过门槛时 speaker 记成角色,confidence 是判的那个人的把握,别把它安在「角色」上
    out.push({ text: `${SPEAKER_NAME[d.speaker]}${near.speaker ? '' : withConf(d.confidence.speaker)}` });
    if (near.speaker) out.push({ text: `${SPEAKER_NAME[near.speaker[0]] ?? near.speaker[0]} ${num(near.speaker[1])}`, faint: true });
  }
  if (kinds.sprite && d.emotion) out.push({ text: `${d.emotion}${withConf(d.confidence.emotion)}` });
  if (kinds.bg) {
    if (d.bg) out.push({ text: `场景 → ${d.bg}${withConf(d.confidence.bg)}` });
    else if (near.bg) out.push({ text: `场景 ${near.bg[0]} ${num(near.bg[1])}`, faint: true });
  }
  if (kinds.bgm) {
    if (d.bgm) out.push({ text: `BGM → ${d.bgm}${withConf(d.confidence.bgm)}` });
    else if (near.bgm) out.push({ text: `BGM ${near.bgm[0]} ${num(near.bgm[1])}`, faint: true });
  }
  if (kinds.cg) {
    if (d.cg) out.push({ text: `CG → ${d.cg}${withConf(d.confidence.cg)}` });
    else if (d.cg_off) out.push({ text: `收起 CG${withConf(d.confidence.cg)}` });
    else if (near.cg) out.push({ text: `CG ${near.cg[0]} ${num(near.cg[1])}`, faint: true });
  }
  return out;
}

export function TrialCards({ trial, kinds, connectionName }: { trial: JevTrial; kinds: JevKinds; connectionName?: string }) {
  const s = trial.stats;
  return (
    <div className="dc-trial">
      <span className="dc-trial-sum">
        {trial.lines.length} 句 · {s.requests} 次请求 · {(trial.ms / 1000).toFixed(2)} 秒 · {s.tokens.toLocaleString()} token
        {connectionName ? ` · ${connectionName}` : ''}
      </span>
      {trial.lines.map((l) => {
        const failed = l.decision === 'failed';
        const d = l.decision && l.decision !== 'failed' ? l.decision : null;
        const chips = d ? lineChips(d, kinds) : [];
        return (
          <div key={l.index} className={`dc-line${failed ? ' failed' : ''}`}>
            <div className="dc-line-text">
              <b>{l.index + 1}</b>
              <span>{l.text}</span>
            </div>
            <div className="dc-chips">
              {failed ? (
                <span className="dc-chip warn">没判成{s.error ? `:${s.error}` : ''}</span>
              ) : chips.length > 0 ? (
                chips.map((c) => (
                  <span key={c.text} className={`dc-chip${c.faint ? ' faint' : ''}`}>
                    {c.text}
                  </span>
                ))
              ) : (
                <span className="dc-chip faint">没问</span>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
```

- [ ] **Step 3: 写 DecisionConnections.tsx**

```tsx
import { useEffect, useState } from 'react';
import type { DecisionConnection, DecisionConnectionInput, DecisionFormat } from '../../lib/api';
import { DECISION_TEMPLATES, FORMATS, FORMAT_LABEL, canSave, templateInput, type DecisionTemplate } from '../../plugins/decisionConnections';
import { DeleteButton } from '../pluginFields';
import { SettingRow } from '../settings/SettingRow';
import './decision.css';

/**
 * Decision 模型页中间的「连接」(设计 docs/superpowers/specs/2026-12-04-decision-models-design.md 4.1):
 * 一行一条连接(当前的实心点、名字、格式、测没测通的小圆点、设为当前),点一行在下面展开它的表单;
 * 「+ 新建」选模板,填好再存(要填地址的模板不填存不了)。key 只能写,已设置时写「已设置 · 填新的就换掉」。
 */

export interface DecisionControls {
  /** null = 后端还是旧版 */
  list: DecisionConnection[] | null;
  create: (input: DecisionConnectionInput) => Promise<DecisionConnection>;
  update: (id: string, input: DecisionConnectionInput) => Promise<void>;
  remove: (id: string) => Promise<void>;
  setKey: (id: string, key: string) => Promise<void>;
  setCurrent: (id: string) => Promise<void>;
  test: (id: string) => Promise<{ ms: number }>;
}

type Notify = (kind: 'ok' | 'error', message: string) => void;
type Tested = Record<string, { ok: boolean; text: string }>;

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const inputOf = (c: DecisionConnection): DecisionConnectionInput => ({ name: c.name, format: c.format, url: c.url, model: c.model });
const sameInput = (a: DecisionConnectionInput, b: DecisionConnectionInput) =>
  a.name === b.name && a.format === b.format && a.url === b.url && a.model === b.model;

export function DecisionConnections({ c, notify }: { c: DecisionControls; notify: Notify }) {
  const list = c.list;
  const current = list?.find((x) => x.current) ?? null;
  const [selected, setSelected] = useState<string | null>(null);
  /** 正在新建:用的哪个模板 */
  const [creating, setCreating] = useState<DecisionTemplate | null>(null);
  const [menu, setMenu] = useState(false);
  const [draft, setDraft] = useState<DecisionConnectionInput | null>(null);
  const [keyDraft, setKeyDraft] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [tested, setTested] = useState<Tested>({});
  const sel = creating ? null : (list?.find((x) => x.id === (selected ?? current?.id)) ?? list?.[0] ?? null);

  // 换了一条就丢掉没存的草稿
  useEffect(() => {
    setKeyDraft('');
    if (!creating) setDraft(null);
  }, [sel?.id, creating]);

  if (list === null) return <div className="dc-muted">后端还是旧版,重启后端以后才有连接列表。</div>;

  const run = async (what: string, fn: () => Promise<void>) => {
    setBusy(what);
    try {
      await fn();
    } catch (e) {
      notify('error', errText(e));
    } finally {
      setBusy(null);
    }
  };

  const startCreate = (t: DecisionTemplate) => {
    setMenu(false);
    setCreating(t);
    setDraft(templateInput(t, list));
    setKeyDraft('');
  };

  const shown: DecisionConnectionInput | null = draft ?? (sel ? inputOf(sel) : null);
  const dirty = creating !== null || (sel !== null && shown !== null && !sameInput(shown, inputOf(sel)));
  const defaults = (fmt: DecisionFormat) => {
    const same = list.find((x) => x.format === fmt);
    // 官方地址 / 模型名后端每条都带;新建时借同格式那条的,没有就用格式名提示
    return { url: same?.default_url ?? `${FORMAT_LABEL[fmt]} 官方地址`, model: same?.default_model ?? '' };
  };

  const save = () =>
    run('save', async () => {
      if (!shown) return;
      if (creating) {
        const made = await c.create(shown);
        if (keyDraft.trim()) await c.setKey(made.id, keyDraft.trim());
        setCreating(null);
        setDraft(null);
        setSelected(made.id);
        notify('ok', `已新建「${made.name}」`);
        return;
      }
      if (!sel) return;
      if (dirty) await c.update(sel.id, shown);
      if (keyDraft.trim()) await c.setKey(sel.id, keyDraft.trim());
      setDraft(null);
      setKeyDraft('');
      notify('ok', `「${shown.name}」已保存`);
    });

  const test = (x: DecisionConnection) =>
    run('test', async () => {
      try {
        const r = await c.test(x.id);
        setTested((t) => ({ ...t, [x.id]: { ok: true, text: `通了 · ${(r.ms / 1000).toFixed(2)} 秒` } }));
      } catch (e) {
        setTested((t) => ({ ...t, [x.id]: { ok: false, text: errText(e) } }));
      }
    });

  const envFixed = list.some((x) => x.env);
  const set = (patch: Partial<DecisionConnectionInput>) => shown && setDraft({ ...shown, ...patch });
  const fmtDefaults = shown ? defaults(shown.format) : null;

  return (
    <div className="dc-conns">
      <div className="dc-list" role="list" aria-label="Decision 模型的连接">
        {list.map((x) => {
          const t = tested[x.id];
          return (
            <div key={x.id} role="listitem" className={`dc-row${x.id === sel?.id ? ' sel' : ''}`}>
              <button type="button" className="dc-row-main" onClick={() => { setCreating(null); setSelected(x.id); }}>
                <i className={`dc-cur${x.current ? ' on' : ''}`} aria-hidden="true" />
                <span className="dc-name">{x.name}</span>
                <span className="dc-fmt">{FORMAT_LABEL[x.format]}</span>
                <i
                  className={`dc-dot ${!x.has_key ? 'missing' : t ? (t.ok ? 'ok' : 'bad') : 'idle'}`}
                  title={!x.has_key ? '还没填 key' : t ? t.text : '还没测'}
                  aria-hidden="true"
                />
              </button>
              {x.current ? (
                <span className="dc-cur-text">当前</span>
              ) : envFixed ? null : (
                <button
                  type="button"
                  className="btn small"
                  disabled={busy !== null}
                  onClick={() => void run('current', async () => { await c.setCurrent(x.id); notify('ok', `当前改成「${x.name}」`); })}
                >
                  设为当前
                </button>
              )}
            </div>
          );
        })}
        {list.length === 0 && !creating && <div className="dc-muted">还没有连接,点下面「+ 新建」选一家。</div>}
      </div>

      <div className="dc-new">
        <button type="button" className="btn small" disabled={busy !== null} aria-expanded={menu} onClick={() => setMenu(!menu)}>
          + 新建
        </button>
        {menu && (
          <div className="dc-menu" role="menu">
            {DECISION_TEMPLATES.map((t) => (
              <button key={t.id} type="button" role="menuitem" onClick={() => startCreate(t)}>
                {t.name}
                <span>{FORMAT_LABEL[t.format]}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      {sel?.env ? (
        <div className="dc-form">
          <span className="dc-muted">这条来自后端环境变量 JEV_API_KEY,这里改不了,而且固定是当前。</span>
        </div>
      ) : shown && fmtDefaults ? (
        <div className="dc-form" aria-label={creating ? '新建连接' : `「${sel?.name ?? ''}」的设置`}>
          {creating && <div className="dc-form-title">新建 · {creating.name}</div>}
          <SettingRow
            label="名字"
            control={{ kind: 'custom', render: () => <input className="text-input set-text" aria-label="连接名字" value={shown.name} onChange={(e) => set({ name: e.target.value })} /> }}
          />
          <SettingRow
            label="格式"
            tip="decision_format"
            control={{
              kind: 'custom',
              render: () => (
                <div className="set-seg" role="radiogroup" aria-label="请求格式">
                  {FORMATS.map((f) => (
                    <button key={f} type="button" role="radio" aria-checked={shown.format === f} className={shown.format === f ? 'on' : ''} onClick={() => set({ format: f })}>
                      {FORMAT_LABEL[f]}
                    </button>
                  ))}
                </div>
              ),
            }}
          />
          <SettingRow
            label="地址"
            tip="decision_url"
            control={{
              kind: 'custom',
              render: () => (
                <input
                  className="text-input set-text mono"
                  aria-label="地址"
                  value={shown.url}
                  placeholder={creating?.urlHint ?? (sel && sel.format === shown.format ? sel.default_url : fmtDefaults.url)}
                  onChange={(e) => set({ url: e.target.value })}
                />
              ),
            }}
          />
          <SettingRow
            label="key"
            tip="decision_key"
            control={{
              kind: 'custom',
              render: () => (
                <input
                  className="text-input set-text"
                  type="password"
                  autoComplete="off"
                  aria-label="key"
                  value={keyDraft}
                  placeholder={sel?.has_key ? '已设置 · 填新的就换掉' : '粘贴这家给的 key'}
                  onChange={(e) => setKeyDraft(e.target.value)}
                />
              ),
            }}
          />
          <SettingRow
            label="模型名"
            control={{
              kind: 'custom',
              render: () => (
                <input
                  className="text-input set-text mono"
                  aria-label="模型名"
                  value={shown.model}
                  placeholder={sel && sel.format === shown.format ? sel.default_model : fmtDefaults.model}
                  onChange={(e) => set({ model: e.target.value })}
                />
              ),
            }}
          />
          <div className="dc-actions">
            <button
              type="button"
              className="btn small accent"
              disabled={busy !== null || !canSave(shown, creating ?? undefined) || (!dirty && !keyDraft.trim())}
              onClick={() => void save()}
            >
              {busy === 'save' ? '保存中…' : '保存'}
            </button>
            {creating ? (
              <button type="button" className="btn small" onClick={() => { setCreating(null); setDraft(null); }}>
                取消
              </button>
            ) : (
              sel && (
                <>
                  <button type="button" className="btn small" disabled={busy !== null || !sel.has_key || dirty} onClick={() => void test(sel)}>
                    {busy === 'test' ? '测试中…' : '测试'}
                  </button>
                  <DeleteButton
                    disabled={busy !== null}
                    onConfirm={() => void run('delete', async () => { await c.remove(sel.id); setSelected(null); notify('ok', `已删除「${sel.name}」`); })}
                  />
                  {tested[sel.id] && <span className={`dc-test ${tested[sel.id].ok ? 'ok' : 'bad'}`}>{tested[sel.id].text}</span>}
                </>
              )
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}
```

(`tip="decision_format" / "decision_url" / "decision_key"` 三个提示在 Task 8 加进 `tips.ts`;这一步先在 `tips.ts` 的 `TIPS` 里加占位能编译的三条,文字见 Task 8 的表。)

- [ ] **Step 4: 写 decision.css**

```css
/* Decision 模型页:连接列表(中间)、按段测试的逐句小卡(右边)。颜色跟主题变量(--av-*)走 */
.dc-conns { display: flex; flex-direction: column; gap: 8px; }
.dc-list { display: flex; flex-direction: column; gap: 2px; }
.dc-row { display: flex; align-items: center; gap: 8px; border-radius: 6px; padding: 2px 4px; }
.dc-row.sel { background: var(--av-hover, rgba(127, 127, 127, 0.12)); }
.dc-row-main { flex: 1; min-width: 0; display: flex; align-items: center; gap: 8px; background: none; border: 0; padding: 6px 4px; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.dc-cur { width: 8px; height: 8px; border-radius: 50%; border: 1.5px solid var(--av-faint, #999); flex: none; }
.dc-cur.on { background: var(--av-accent, #c86); border-color: var(--av-accent, #c86); }
.dc-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dc-fmt { font-size: 11px; padding: 0 6px; border-radius: 4px; border: 1px solid var(--av-hair, #ccc); color: var(--av-faint, #888); flex: none; }
.dc-dot { width: 7px; height: 7px; border-radius: 50%; margin-left: auto; flex: none; background: var(--av-faint, #aaa); }
.dc-dot.ok { background: #4caf50; }
.dc-dot.bad, .dc-dot.missing { background: #e0a030; }
.dc-cur-text { font-size: 12px; color: var(--av-accent, #c86); padding: 0 8px; }
.dc-new { position: relative; }
.dc-menu { position: absolute; z-index: 5; top: 100%; left: 0; margin-top: 4px; min-width: 200px; display: flex; flex-direction: column; background: var(--av-paper, #fff); border: 1px solid var(--av-hair, #ccc); border-radius: 6px; box-shadow: 0 6px 18px rgba(0, 0, 0, 0.15); padding: 4px; }
.dc-menu button { display: flex; justify-content: space-between; gap: 12px; background: none; border: 0; padding: 6px 8px; border-radius: 4px; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.dc-menu button:hover { background: var(--av-hover, rgba(127, 127, 127, 0.12)); }
.dc-menu button span { color: var(--av-faint, #888); font-size: 12px; }
.dc-form { display: flex; flex-direction: column; gap: 4px; border-top: 1px solid var(--av-hair, #ddd); padding-top: 8px; }
.dc-form-title { font-weight: 600; }
.dc-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding-top: 4px; }
.dc-test { font-size: 12px; word-break: break-all; }
.dc-test.ok { color: #4caf50; }
.dc-test.bad { color: #d9822b; }
.dc-muted { color: var(--av-faint, #888); font-size: 13px; }

.dc-trial { display: flex; flex-direction: column; gap: 8px; }
.dc-trial-sum { font-size: 12px; color: var(--av-faint, #888); }
.dc-line { border: 1px solid var(--av-hair, #ddd); border-radius: 6px; padding: 6px 8px; display: flex; flex-direction: column; gap: 4px; }
.dc-line.failed { border-color: #e0a030; }
.dc-line-text { display: flex; gap: 6px; font-size: 13px; line-height: 1.45; }
.dc-line-text b { flex: none; color: var(--av-faint, #888); font-weight: 600; }
.dc-line-text span { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.dc-chips { display: flex; flex-wrap: wrap; gap: 4px; }
.dc-chip { font-size: 11px; padding: 1px 6px; border-radius: 10px; background: var(--av-hover, rgba(127, 127, 127, 0.14)); }
.dc-chip.faint { opacity: 0.5; }
.dc-chip.warn { background: rgba(224, 160, 48, 0.2); }
```

- [ ] **Step 5: 跑测试**

Run: `npx vitest run src/debug/components/decision`
Expected: PASS

- [ ] **Step 6: 提交**

```bash
git add frontend/src/debug/components/decision frontend/src/debug/components/drawer/tips.ts
git commit -m "feat(decision): the connection list (rows, template menu, form with format / address / key / model, test, delete) and per-line test cards with faint chips for picks below the threshold"
```

---

### Task 7: Decision 模型页换布局,接上 DebugApp 和局内「模型」页

**Files:**
- Modify: `frontend/src/debug/components/JevSettings.tsx`(`JevControls`)
- Modify: `frontend/src/debug/components/JevPage.tsx`
- Modify: `frontend/src/debug/DebugApp.tsx`(约 751–766 行的 Jev 状态、1560 行的启动加载、3335 行的 `jev={{…}}`)
- Modify: `frontend/src/debug/components/connections/connModel.ts`、`connModel.test.ts`、`ConnectionsGame.tsx`、`ConnectionsGame.test.tsx`

**Interfaces:**
- Consumes: `DecisionControls`、`<DecisionConnections>`、`<TrialCards>`(Task 6);`debugApi.*Decision*`(Task 5)
- Produces:`JevControls.connections: DecisionControls`(替换 `onSaveProvider` / `onSaveKey` / `onSaveEndpoint`);`jevLine(status)` 的新文字

- [ ] **Step 1: 先改测试**

`connModel.test.ts` 的 `describe('jevLine', …)` 换成:

```ts
describe('jevLine', () => {
  const st = (p: Partial<JevKeyStatus>): JevKeyStatus => ({ has_key: false, source: null, ...p });
  it('写当前连接的名字和状态', () => {
    expect(jevLine(null)).toEqual({ tone: 'wait', text: '正在问后端…' });
    expect(jevLine(st({}))).toEqual({ tone: 'missing', text: '还没选连接' });
    expect(jevLine(st({ connection_name: 'Google 反代' }))).toEqual({ tone: 'missing', text: 'Google 反代 · 还没填 key' });
    expect(jevLine(st({ connection_name: 'Jev 官方', has_key: true, source: 'settings' }))).toEqual({ tone: 'ok', text: 'Jev 官方' });
  });
});
```

`ConnectionsGame.test.tsx` 里两处 `'判断模型 Jev'` 改成 `'Decision 模型'`,测试名 `'左 连接列表 + Jev,中 表单,右 测试'` 改成 `'左 连接列表 + Decision 模型,中 表单,右 测试'`、`'不给 jev 就没有 Jev 那一块'` 改成 `'不给 jev 就没有 Decision 模型那一块'`。

Run: `npx vitest run src/debug/components/connections`
Expected: FAIL

- [ ] **Step 2: 改 connModel.ts 和 ConnectionsGame.tsx**

`connModel.ts`:

```ts
/** 局内「模型」页底部 Decision 模型那一行:点 + 字。status 为 null = 还在问后端 */
export function jevLine(status: JevKeyStatus | null): { tone: 'ok' | 'missing' | 'wait'; text: string } {
  if (status === null) return { tone: 'wait', text: '正在问后端…' };
  if (!status.connection_name) return { tone: 'missing', text: '还没选连接' };
  if (!status.has_key) return { tone: 'missing', text: `${status.connection_name} · 还没填 key` };
  return { tone: 'ok', text: status.connection_name };
}
```

同文件 `TIPS`/说明里那句 `jev: 'Jev 是给立绘、背景、BGM、CG 标标签的判断模型,key 和地址在插件页「Jev 标注」里填。…'` 改成 `jev: 'Decision 模型给立绘、背景、BGM、CG 标标签:主模型只写正文,它逐句判断。连接在插件页「Decision 模型」里管。标的结果另存,不改模型原文。'`;文件头注释里的「Jev 的一行状态」改成「Decision 模型的一行状态」。

`ConnectionsGame.tsx` 第 174 行 `判断模型 Jev` 改成 `Decision 模型`;文件头注释和第 125 行注释里的 `Jev` 改成 `Decision 模型`。

Run: `npx vitest run src/debug/components/connections`
Expected: PASS

- [ ] **Step 3: 改 JevControls**

`JevSettings.tsx` 的 `JevControls` 里删掉 `onSaveProvider`、`onSaveKey`、`onSaveEndpoint` 三项(和注释),加:

```ts
  /** Decision 模型的连接列表和增删改(DebugApp 给) */
  connections: DecisionControls;
```

import 里去掉 `DecisionProvider`,加 `import type { DecisionControls } from './decision/DecisionConnections';`。

- [ ] **Step 4: 改 DebugApp.tsx**

1. `saveDecisionProvider`、`saveJevKey`、`saveJevEndpoint` 三个函数整段换成:

```tsx
  const [decisionConns, setDecisionConns] = useState<DecisionConnection[] | null>(null);
  /** 连接有变化以后重读列表和当前连接的摘要(模型页底部那行、插件页的指路都看它) */
  const reloadDecision = async () => {
    const [list, status] = await Promise.all([debugApi.decisionConnections(), debugApi.annotateStatus()]);
    setDecisionConns(list);
    setJevKey(status);
  };
  const decisionControls: DecisionControls = {
    list: decisionConns,
    create: async (input) => {
      const made = await debugApi.createDecisionConnection(input);
      await reloadDecision();
      return made;
    },
    update: async (id, input) => {
      await debugApi.updateDecisionConnection(id, input);
      await reloadDecision();
    },
    remove: async (id) => {
      await debugApi.deleteDecisionConnection(id);
      await reloadDecision();
    },
    setKey: async (id, key) => {
      await debugApi.setDecisionKey(id, key);
      await reloadDecision();
    },
    setCurrent: async (id) => {
      await debugApi.setDecisionCurrent(id);
      await reloadDecision();
    },
    test: (id) => debugApi.testDecisionConnection(id),
  };
```

import 加 `type DecisionConnection`(从 `./lib/api`)和 `import type { DecisionControls } from './components/decision/DecisionConnections';`。

2. 启动时读 `annotateStatus` 那段后面加:

```tsx
    debugApi
      .decisionConnections()
      .then(setDecisionConns)
      .catch(() => setDecisionConns(null));
```

3. `jev={{ … }}` 里删掉 `onSaveProvider`、`onSaveKey`、`onSaveEndpoint` 三行,加 `connections: decisionControls,`。

- [ ] **Step 5: 改 JevPage.tsx**

1. 删掉「提供方、地址、模型名、key 的草稿」那一段(`const provider … const modelEnv = …`)、`saveProvider` / `saveEndpoint` / `saveKey` / `test` 四个函数、整个 `connRows`;import 去掉 `DecisionProvider`、`DeleteButton`,加:

```tsx
import { DecisionConnections } from './decision/DecisionConnections';
import { TrialCards } from './decision/TrialCards';
```

2. 文件头注释换成:

```tsx
/**
 * 插件抽屉里单独的「Decision 模型」页(设计 docs/superpowers/specs/2026-12-04-decision-models-design.md 第四节):
 * 游戏皮中间 = 连接(列表 + 表单)/ 哪几路交给 Decision / 常用 / 高级(说话人门槛 · 两条队列 · 问法);
 * 右边 = 按段测试(逐句小卡)+ 用量(当前连接 + 所有连接合计)。调试台一列。
 * 代码里还叫 Jev(模式值 'jev'、jev.ts),界面上一律叫 Decision。
 */
```

3. 用量:`usage` 的类型照新 `JevUsage`,四格读 `usage.current[k]`;四格下面加一行:

```tsx
            <div className="dw-muted">
              所有连接合计:今天 {tokenText(usage.everyone.today.tokens)} · 全部 {tokenText(usage.everyone.all.tokens)} token
            </div>
```

(`usage` 是 `null` 或 `'old'` 时不显示这行。)

4. `renderGame()` 里:
   - `head` 的 `title="Jev 标注"` 改成 `title="Decision 模型"`
   - 新建 `const connSection = (<Section title="连接" en="Connections" tip="decision_connections"><DecisionConnections c={jev.connections} notify={notify} /></Section>);`
   - `kindsSection` 标题改成 `title="哪几路交给 Decision"`;每行切换按钮文字 `m === 'ai' ? 'AI 写' : 'Decision'`
   - `advanced` 的 `tabs` 去掉 `{ id: 'conn', name: '连接' }`,`render` 里去掉 `tab === 'conn'` 那一支
   - 原来 `mid` 里的试判 `Panel` 和用量改成右边用的:

```tsx
    const trialSection = (
      <Section
        title="按段测试"
        en="Per line"
        tip="jev_trial"
        right={
          <button type="button" className="btn small accent" disabled={busy !== null || !keyStatus?.has_key} onClick={() => void runTrial()}>
            {busy === 'trial' ? '判断中…' : '用最新一条回复测'}
          </button>
        }
      >
        {trial ? (
          <TrialCards trial={trial} kinds={jev.kinds} connectionName={keyStatus?.connection_name ?? undefined} />
        ) : (
          <div className="dc-muted">
            {keyStatus?.has_key
              ? `${cardName ? `${cardName}最新一条回复` : '最新一条回复'} · 交给 Decision 的:${routed.join(' · ') || '(都是 AI 写)'}`
              : '还没有能用的连接,先在左边「连接」里新建一条、填好 key'}
          </div>
        )}
      </Section>
    );
```

   - 用量那段包成 `const usageSection = (<Section title="用量" en="Usage" tip="jev_usage">…四格 + 合计那行…</Section>);`
   - 最后一行换成:

```tsx
    const settingsColumn = (
      <>
        {connSection}
        {common}
        {advanced}
      </>
    );
    // PageShell 的游戏皮:preview 放中间、common 放右边 —— 这一页反过来用:设置在中间,按段测试在右边
    return <PageShell head={head} preview={settingsColumn} common={<>{trialSection}{usageSection}</>} />;
```

   (`common` 变量原来是「哪几路 + 常用」,保持不变;`renderGame` 里原来叫 `mid` 的那段删掉。)

5. 调试台那份(`return (<div className="jev-page">…`):
   - 标题改成 `Decision 模型`
   - `<SettingGroup title="连接">{connRows}</SettingGroup>` 换成 `<SettingGroup title="连接"><DecisionConnections c={jev.connections} notify={notify} /></SettingGroup>`
   - 顺序调成:连接 → 哪几路交给 Decision → 常用 → 高级 → 按段测试 → 用量(把「用量」那个 `SettingGroup` 挪到最后)
   - 「哪几路交给 Jev」改成「哪几路交给 Decision」,切换文字同上
   - 「试判」那组改名「按段测试」,按钮文字「用最新一条回复测」,`{trial && <TrialTable …/>}` 换成 `{trial && <TrialCards trial={trial} kinds={jev.kinds} connectionName={keyStatus?.connection_name ?? undefined} />}`
   - 用量四格读 `usage.current[k]`,下面加同样的合计那行

6. `TrialTable` 不再有人用:从 `JevSettings.tsx` 删掉它和 `SPEAKER_NAME`(`grep -rn TrialTable frontend/src` 确认没人引用)。

- [ ] **Step 6: 编译和测试**

Run: `npx tsc -b --noEmit`
Expected: 没有输出(退出码 0)。报错的地方多半是还在读 `usage.today` 或 `keyStatus.provider` 的,照新类型改。

Run: `npx vitest run src/debug`
Expected: 全部 PASS。JevPage 相关的旧测试(`grep -rln "Jev 标注\|试判" src/debug --include=*.test.*`)照新文字改。

- [ ] **Step 7: 提交**

```bash
git add frontend/src/debug
git commit -m "feat(decision): the Decision model page - connections, routes, common and advanced in the middle, the per-line test and usage on the right; the model page footer shows the current connection"
```

---

### Task 8: 界面文字统一改名 + 防回退测试 + README

**Files:**
- Modify: `frontend/src/debug/components/drawer/tips.ts` 和下表列的文件
- Create: `frontend/src/debug/decisionWording.test.ts`
- Modify: `README.md`(「可选:Jev 标注」一节和另外两处)

**Interfaces:**
- Consumes: 前面各任务的组件
- Produces: 界面文字里不再有泛指的「Jev」;只允许连接名「Jev 官方」「Jev(环境变量)」、模型名 `jev-latest` / `typesafe/jev…`、环境变量名 `JEV_API_KEY`

- [ ] **Step 1: 写防回退测试**

`frontend/src/debug/decisionWording.test.ts`:

```ts
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * 界面上统一叫「Decision 模型」(设计 2026-12-04-decision-models-design.md 4.4):
 * 源码里的字符串和 JSX 文字不该再泛指 Jev。代码名(JevPage、jev.ts、'jev')不算 —— 只查引号里和标签之间的字。
 */

const ROOT = join(__dirname);
const ALLOWED = [/Jev 官方/, /Jev\(环境变量\)/, /JEV_API_KEY/, /jev-latest/, /typesafe\/jev/];

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return name === 'node_modules' ? [] : files(p);
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [p] : [];
  });
}

function offenders(source: string): string[] {
  const code = source
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .split('\n')
    .filter((line) => !/^\s*\/\//.test(line) && !/^\s*(import|export)\b.*from\s/.test(line))
    .join('\n');
  const found: string[] = [];
  const literal = /'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`/g;
  const jsxText = />([^<>{}\n]*)</g;
  for (const m of code.matchAll(literal)) found.push(m[0]);
  for (const m of code.matchAll(jsxText)) found.push(m[1]);
  return found.filter((s) => /Jev/.test(s) && !/^['"`]\.{1,2}\//.test(s) && !ALLOWED.some((a) => a.test(s)));
}

describe('界面文字里不再泛指 Jev', () => {
  it('源码里没有剩下的', () => {
    const bad = files(ROOT).flatMap((f) => offenders(readFileSync(f, 'utf8')).map((s) => `${relative(ROOT, f)}: ${s}`));
    expect(bad).toEqual([]);
  });
});
```

Run: `npx vitest run src/debug/decisionWording.test.ts`
Expected: FAIL,列出剩下的几十处(这就是要改的清单)

- [ ] **Step 2: 照规则改**

规则(按顺序套用,改完再跑 Step 1 的测试直到清单为空):

| 原来 | 改成 |
|---|---|
| `Jev 标注`(页名、标题、aria) | `Decision 模型` |
| 切换按钮 `Jev 标` / `Jev 标注`(插件页 ModeBar、Jev 页、局内菜单) | `Decision` |
| `AI 写标签`(ModeBar 那个按钮) | `AI 写` |
| `交给 Jev` / `Jev 判的` / `Jev 标的` / `Jev 不判` | `交给 Decision` / `Decision 判的` / `Decision 标的` / `Decision 不判` |
| `Jev 的 key` / `还没填 Jev 的 key` | `Decision 模型的 key` / `当前连接还没填 key` |
| `去 Jev 页 →` / `在「Jev 标注」页` | `去 Decision 页 →` / `在「Decision 模型」页` |
| `Jev(TypeSafe 的判断模型)` | `决策模型(Jev、Google、OpenAI 等)` |
| 其他句子里泛指的 `Jev` | `Decision 模型` |

`JevPointer` 的文字:`'还没填 Jev 的 key,现在照旧由 AI 写标签'` → `'当前连接还没填 key,现在照旧由 AI 写标签'`;另一句 → `` `标签交给 Decision 模型(当前:${jev.keyStatus?.connection_name ?? '未选'}),连接和共用设置在「Decision 模型」页` ``;按钮 `'去填 →' / '去 Decision 页 →'`。

`ModeBar` 两处提示:`'后端还是旧版,不认 Jev 标注 —— 重启后端。现在照旧由 AI 写标签'` → `'后端还是旧版,不认 Decision 模型 —— 重启后端。现在照旧由 AI 写标签'`;`'还没填 Jev 的 key(在「Jev 标注」页填)—— 现在照旧由 AI 写标签'` → `'当前连接还没填 key(在「Decision 模型」页填)—— 现在照旧由 AI 写标签'`。`OFF_NOTE` 里的 `Jev 不判` → `Decision 不判`。

`tips.ts`:`jev_page`、`jev_kinds`、`jev_trial`、`jev_usage` 等所有带 Jev 的照表改;删掉 PR #9 加的 `jev_provider`、`jev_url`、`jev_key`(连接表单不用了;`grep -rn "jev_provider\|jev_url\|jev_key\|jev_model" src` 确认没人用);加(或改好 Task 6 的占位):

```ts
  decision_connections: '存好几条连接,选一条当前用。格式分三种:System One(Jev、OpenRouter、阿里百炼等)、Google、OpenAI。中转、反代就是改个地址。',
  decision_format: '这家用哪种请求格式。Jev、OpenRouter、阿里百炼、Telnyx 都是 System One;gemini-decision-1 选 Google;gpt-6-luna 选 OpenAI。',
  decision_url: '空着 = 这种格式的官方地址。用中转、反代、聚合平台就填它给的完整地址。',
  decision_key: '只保存在后台,填好后没法再查看。',
```

`jev_page` 改成 `'主模型只写正文。选了「Decision」的那几路,由决策模型逐句判断并补上标签。连接、共用设置和按段测试都在这一页。'`;`jev_trial` 改成 `'用最新一条回复按当前连接判一遍,每句一张卡:换了的带「→」和把握,淡的是判了别的但把握没过门槛。'`;`jev_usage` 改成 `'只数 token 不算钱:四格是当前连接的,下面一行是所有连接加起来的。'`。

后端的提示也照同样规则检查一遍:`grep -rn "Jev" AnimaBackend/app --include=*.py | grep -v "^\s*#"` 里会显示给玩家的字符串(报错、503 提示)改成 Decision 的说法;注释可以留。

- [ ] **Step 3: README**

`README.md`:
- 第 124 行左右「立绘交给 Jev 时,Jev 还会认出哪句是你说的」→「立绘交给 Decision 模型时,它还会认出哪句是你说的」
- 「### 可选:Jev 标注」一节换成:

```markdown
### 可选:Decision 模型

默认由写剧情的模型自己写立绘 / 场景 / 音乐标签。也可以打开 **插件**,在立绘、背景、BGM、CG 页的最上面把「AI 写」换成「Decision」:主模型只管写剧情,每切出一句,交给一个专门做判断的决策模型判断谁在说话、什么表情、要不要换场景和音乐。连接在左边「全局」里的 **Decision 模型** 页管,支持三种格式:System One([TypeSafe](https://typesafe.ai) 的 Jev、OpenRouter、阿里百炼等)、Google(gemini-decision-1,有免费额度)、OpenAI(gpt-6-luna)。每次约 0.2–0.5 秒,每条回复约 0.001–0.003 美元。不建连接就照常用 AI 写标签。
```

- 第 409 行左右目录树 `annotate/           Jev 标注` → `annotate/           Decision 模型标注`
- 第 470 行左右「把「AI 写」换成「Jev 标」」→「把「AI 写」换成「Decision」」

- [ ] **Step 4: 全部测试**

Run: `npx vitest run src/debug` 和 `npx tsc -b --noEmit` 和 `npm run build`
Expected: 全过,build 成功

Run(后端):`PYTEST tests/`
Expected: 全过

- [ ] **Step 5: 提交**

```bash
git add frontend/src README.md AnimaBackend/app
git commit -m "feat(decision): the interface says Decision model everywhere - page title, the AI / Decision switch, pointers, tips and README; Jev stays only as a connection name; a test keeps generic Jev wording out of the source"
```

---

### Task 9: 真接口 + 浏览器验收(手动)

**Files:** 无代码改动(发现问题回到对应任务修)

- [ ] **Step 1: 重启测试版后端**

测试版后端是 WMI 起的(8012,cmd 包着 uvicorn)。按 PID 结束(先 `Get-CimInstance Win32_Process` 核对命令行里有 `--port 8012`),再用同样的命令重起(见会话记录;日志在会话草稿区 `pr9-backend.log`)。前端 vite(5175)是热更新,不用重启。启动日志应有「数据库迁移:ok(没有要升级)」,并且建了 `decision_usage` 表。

- [ ] **Step 2: 看老设置搬过来了没有**

`curl -s http://127.0.0.1:8012/api/annotate/connections`:应只有一条「Jev」(System One,has_key=true,带着库里的老用量,当前)。12-04 已从副本里删掉 PR #9 的 Google 设置(当时指着反代),所以不会有「Google」那条。`curl -s http://127.0.0.1:8012/api/annotate/usage` 里 `everyone.all` 应等于原来 Jev 页「全部」那格。

- [ ] **Step 3: 真接口只测 Jev**

- 「Jev」(官方,用户的 key,每次约 0.0001 美元):`curl -s -X POST http://127.0.0.1:8012/api/annotate/connections/<id>/test` → `{"ms": …}`。只发 1–2 次
- **决策模型一律不走反代测**(反代调决策模型有封号风险)。Google 只用假服务器测;用户要真测再问,而且只用官方付费 key
- OpenAI / OpenRouter / 阿里:没有 key,不测(用户给了再补)

- [ ] **Step 4: 浏览器点一遍(静音)**

Playwright 打开 `http://localhost:5175/debug.html`,进页面先执行静音脚本(把所有 audio/video 设 muted,并给 `HTMLMediaElement.prototype.play` 包一层)。依次:
1. 插件 → 全局 →「Decision 模型」:左上标题、中间连接列表(一条「Jev」,当前)、表单、哪几路(切换写「AI 写 | Decision」)、常用、高级(没有「连接」页签);右边按段测试 + 用量四格 + 合计行。截图
2. 「+ 新建」→「Google 官方」→ 表单预填 → 名字改「假 Google」、地址填一个不存在的地址(`http://127.0.0.1:9/v1beta/decisions`)、key 填 `x` → 保存 →「设为当前」→ 列表里实心点移过去 →「测试」→ 旁边出连不上的原因 → 删掉它(当前变回「没有」)→ 把「Jev」设回当前。截图(不发任何真的 Google 请求)
3. 点「Jev」行 →「测试」→ 旁边出「通了 · x 秒」
4. 右边「用最新一条回复测」→ 逐句小卡,有淡的小签就截图(走 Jev,花几分钱以内)
5. 立绘插件页:最上面切换写「AI 写 | Decision」,指路那行写「标签交给 Decision 模型(当前:Jev)」
6. 局内菜单「模型」页:底部一行「Decision 模型 · Jev」
截图存 `.playwright-mcp/`(已被 gitignore),给用户看。

- [ ] **Step 5: 汇报**

告诉用户:测试版链接(`http://localhost:5175/debug.html?play=1`,标明是测试版、库副本)、点哪里看、真接口测了哪几家、没测的哪几家;问验收结果。验收后按设计第七节:GitHub 合并 PR #9 → 我们的提交推公开 main → 合私有主线 → 同步台式机 → 提醒发整合包(每一步对外的动作先问用户)。
