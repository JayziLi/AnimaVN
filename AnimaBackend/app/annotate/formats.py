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
