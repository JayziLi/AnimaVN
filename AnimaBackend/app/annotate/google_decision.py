"""Google Gemini Decisions API (gemini-decision-1) 适配层。

与 TypeSafe Jev 同属「单次前向计算 + 结构化选项概率」的判断模型接口,但请求/响应字段有几处差异:
- Endpoint: POST https://generativelanguage.googleapis.com/v1beta/decisions
- 鉴权头: x-goog-api-key(不是 Bearer)
- 顶层输入字段: input(字符串或内容块,不直接接受 dict,需将 Jev 的 state 序列化成 JSON 字符串)
- choice 题目至少需要 2 个选项(只有 1 个选项时 Google 会回 400;此处直接本地以概率 1.0 判定,不发出请求)
- usage 字段: total_input_tokens(output_tokens 恒为 0)
- 安全策略拦截: 可能返回 HTTP 400(error.code 在 SAFETY_BLOCK_CODES 中)或 HTTP 200 但带 prompt_feedback.block_reason
"""

import json
from typing import Any

GOOGLE_URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
GOOGLE_MODEL = "gemini-decision-1"

MAX_CHOICE_OPTIONS = 255
SAFETY_BLOCK_CODES = frozenset({"safety", "prohibited_content", "blocklist", "image_safety", "content_blocked"})


class GoogleDecisionBlockError(Exception):
    """请求被 Google 安全策略拦截(HTTP 400 安全码或 200 + prompt_feedback.block_reason)。"""

    def __init__(self, reason: str):
        super().__init__(f"Google Decision 内容被安全策略拦截({reason})")
        self.reason = reason


def _serialize_input(state: Any) -> str:
    if isinstance(state, str):
        return state
    return json.dumps(state, ensure_ascii=False)


def _normalize_question(q: dict) -> dict:
    qtype = q.get("type")
    if qtype == "noul" and isinstance(q.get("criteria"), dict):
        crit = q["criteria"]
        mapped = {
            ("true_description" if k == "true" else "false_description" if k == "false" else k): v
            for k, v in crit.items()
        }
        return {**q, "criteria": mapped}
    if qtype == "choice" and isinstance(q.get("criteria"), dict):
        items = list(q["criteria"].items())[:MAX_CHOICE_OPTIONS]
        return {**q, "criteria": dict(items)}
    return q


def prepare_request(model: str, state: Any, questions: dict) -> tuple[dict | None, dict[str, dict]]:
    """将 Jev 的 (state, questions) 转为 Google Decisions API 请求体。

    返回 (body_or_none, local_answers):
    - 若某些 choice 题只有 1 个候选选项,不发给 Google(避免 HTTP 400),直接在 local_answers 里以概率 1.0 给出。
    - 若全部题目都在本地处理完毕,body_or_none 为 None。
    """
    local_answers: dict[str, dict] = {}
    remote_questions: dict[str, dict] = {}

    for name, q in questions.items():
        if not isinstance(q, dict):
            continue
        if q.get("type") == "choice":
            criteria = q.get("criteria")
            if isinstance(criteria, dict) and len(criteria) == 1:
                only_key = next(iter(criteria))
                local_answers[name] = {
                    "type": "choice",
                    "choice": only_key,
                    "confidence": 1.0,
                    "probabilities": {only_key: 1.0},
                }
                continue
        remote_questions[name] = _normalize_question(q)

    if not remote_questions:
        return None, local_answers

    return {
        "model": model,
        "input": _serialize_input(state),
        "questions": remote_questions,
    }, local_answers


def parse_response(data: dict, local_answers: dict[str, dict]) -> tuple[dict, int]:
    """解析 Google Decisions API 的 JSON 响应,返回 (merged_answers, input_tokens)。"""
    raw_answers = data.get("answers")
    answers = raw_answers if isinstance(raw_answers, dict) else {}

    feedback = data.get("prompt_feedback")
    if isinstance(feedback, dict) and feedback.get("block_reason") and not answers:
        raise GoogleDecisionBlockError(str(feedback["block_reason"]))

    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    raw_tokens = usage.get("total_input_tokens")
    if raw_tokens is None:
        raw_tokens = usage.get("input_tokens")
    try:
        tokens = int(raw_tokens or 0)
    except (TypeError, ValueError):
        tokens = 0

    merged = {**local_answers, **answers}
    return merged, tokens


def format_http_error(status_code: int, text: str) -> str:
    """将 Google Decisions API 的非 200 响应转成可读错误提示。"""
    code = ""
    msg = ""
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None

    if isinstance(parsed, dict):
        err = parsed.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or "")
            msg = str(err.get("message") or "")

    if status_code in (401, 403):
        return f"Google Decision 不认这个 key 或权限不足({status_code}),去 Jev 页重新填"
    if status_code == 429:
        return "Google Decision 请求过快(429),免费额度每分钟最多 200 次"
    if status_code == 400 and code in SAFETY_BLOCK_CODES:
        return f"Google Decision 内容被安全策略拦截({code})"

    detail = (msg or text)[:200]
    return f"Google Decision 返回 HTTP {status_code}:{detail}"
