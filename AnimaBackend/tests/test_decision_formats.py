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
