import json
from datetime import datetime, timezone
from types import SimpleNamespace

from app.api.st_chat_codec import (
    chat_to_jsonl,
    iso_st,
    parse_st_jsonl,
    sanitize_st_filename,
    strip_branch_suffix,
)


def test_filename_sanitization_handles_windows_reserved_characters_and_empty_names():
    assert sanitize_st_filename('A/B:C*D?E"F<G>H|I.') == "A_B_C_D_E_F_G_H_I"
    assert sanitize_st_filename("...  ") == "chat"
    assert len(sanitize_st_filename("长" * 300)) == 180


def test_branch_suffix_stripping_only_removes_terminal_branch_number():
    assert strip_branch_suffix("主聊天 - Branch #31") == "主聊天"
    assert strip_branch_suffix("Branch #2 出现在正文") == "Branch #2 出现在正文"


def test_iso_timestamp_normalizes_naive_and_offset_datetimes_to_utc():
    assert iso_st(datetime(2026, 1, 2, 3, 4, 5, 678000)) == "2026-01-02T03:04:05.678Z"
    offset = datetime.fromisoformat("2026-01-02T11:04:05.678+08:00")
    assert iso_st(offset) == "2026-01-02T03:04:05.678Z"


def test_parser_skips_blank_malformed_and_non_object_lines():
    text = "\nnot-json\n[]\n" + json.dumps({"is_user": True, "mes": "仍可导入"})

    parsed = parse_st_jsonl("broken", text)

    assert len(parsed["messages"]) == 1
    assert parsed["messages"][0]["swipes"] == ["仍可导入"]


def test_parser_prefers_swipe_collection_and_clamps_invalid_selected_index():
    text = "\n".join(
        [
            json.dumps({"user_name": "玩家", "character_name": "角色", "chat_metadata": {}}),
            json.dumps(
                {
                    "is_user": False,
                    "mes": "不应覆盖 swipe",
                    "swipes": ["A", "B"],
                    "swipe_id": 99,
                }
            ),
        ]
    )

    parsed = parse_st_jsonl("chat", text)

    assert parsed["messages"][0]["swipes"] == ["A", "B"]
    assert parsed["messages"][0]["swipe_id"] == 0


def test_parser_maps_reasoning_timing_and_branch_links():
    text = "\n".join(
        [
            json.dumps(
                {
                    "user_name": "玩家",
                    "character_name": "角色",
                    "chat_metadata": {"tainted": True, "main_chat": "Root"},
                }
            ),
            json.dumps(
                {
                    "is_user": False,
                    "mes": "回答",
                    "swipes": ["回答"],
                    "swipe_id": 0,
                    "swipe_info": [
                        {
                            "gen_started": "2026-01-01T00:00:01.000Z",
                            "gen_finished": "2026-01-01T00:00:02.250Z",
                            "extra": {"model": "model-a"},
                        }
                    ],
                    "extra": {
                        "model": "model-a",
                        "reasoning": "推理",
                        "reasoning_type": "model",
                        "reasoning_duration": 400,
                        "time_to_first_token": 120,
                        "branches": ["Child A"],
                        "bookmark_link": "Child B",
                    },
                }
            ),
        ]
    )

    parsed = parse_st_jsonl("Child A", text)
    info = parsed["messages"][0]["swipe_info"][0]

    assert parsed["tainted"] is True
    assert parsed["main_chat"] == "Root"
    assert info == {
        "model": "model-a",
        "reasoning": "推理",
        "reasoningType": "model",
        "reasoningMs": 400,
        "ttftMs": 120,
        "totalMs": 1250,
    }
    assert parsed["branch_links"] == [("Child A", 0), ("Child B", 0)]


def test_export_then_parse_preserves_public_chat_content():
    now = datetime(2026, 2, 3, 4, 5, 6, tzinfo=timezone.utc)
    chat = SimpleNamespace(
        user_name="玩家", card_name="Anima", tainted=True
    )
    messages = [
        SimpleNamespace(
            role="user",
            swipes=["你好"],
            swipe_id=0,
            swipe_info=[{}],
            created_at=now,
        ),
        SimpleNamespace(
            role="assistant",
            swipes=["回答一", "回答二"],
            swipe_id=1,
            swipe_info=[{}, {"model": "mock", "reasoning": "思考", "reasoningType": "model"}],
            created_at=now,
        ),
    ]

    exported = chat_to_jsonl(chat, messages, parent_stem="Parent")
    parsed = parse_st_jsonl("Child", exported)

    assert parsed["user_name"] == "玩家"
    assert parsed["character_name"] == "Anima"
    assert parsed["tainted"] is True
    assert parsed["main_chat"] == "Parent"
    assert [message["role"] for message in parsed["messages"]] == ["user", "assistant"]
    assert parsed["messages"][1]["swipes"] == ["回答一", "回答二"]
    assert parsed["messages"][1]["swipe_id"] == 1
    assert parsed["messages"][1]["swipe_info"][1]["reasoning"] == "思考"


def test_wrong_field_types_in_a_hand_edited_file_fall_back_instead_of_crashing():
    header = {"user_name": 3, "character_name": None, "chat_metadata": "oops"}
    msg = {"mes": "hi", "is_user": False, "swipes": ["hi"], "swipe_id": 0,
           "swipe_info": [{"extra": "not a dict"}]}
    parsed = parse_st_jsonl("x", json.dumps(header) + "\n" + json.dumps(msg))

    assert parsed["user_name"] == "3" and parsed["character_name"] == ""
    assert parsed["main_chat"] is None and parsed["tainted"] is False
    assert parsed["messages"][0]["swipes"] == ["hi"]


def test_non_string_main_chat_is_ignored():
    header = {"user_name": "U", "character_name": "C", "chat_metadata": {"main_chat": ["a"]}}
    parsed = parse_st_jsonl("x", json.dumps(header))
    assert parsed["main_chat"] is None


def _lines(*rows) -> str:
    return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"


def test_new_sillytavern_header_says_unused_so_names_come_from_the_messages():
    """新版酒馆存聊天时第一行的名字固定写 'unused'(public/script.js saveChat),真名只在每条消息的 name 里。
    旁白(extra.type=narrator)、系统消息、隐藏的消息(is_system)不算,它们的 name 是「System」这类"""
    text = _lines(
        {"chat_metadata": {"integrity": "x", "tainted": False}, "user_name": "unused", "character_name": "unused"},
        {"name": "System", "is_user": False, "is_system": False, "mes": "旁白", "extra": {"type": "narrator"}},
        {"name": "SillyTavern System", "is_user": False, "is_system": True, "mes": "欢迎", "extra": {"type": "welcome"}},
        {"name": "Seraphina", "is_user": False, "is_system": False, "mes": "你醒了"},
        {"name": "Ji", "is_user": True, "is_system": False, "mes": "嗯"},
        {"name": "Seraphina", "is_user": False, "mes": "别动"},
    )

    parsed = parse_st_jsonl("Seraphina - 2026-11-18@10h00m00s000ms", text)

    assert parsed["character_name"] == "Seraphina"
    assert parsed["user_name"] == "Ji"
    assert len(parsed["messages"]) == 5


def test_real_names_in_the_header_still_win_over_message_names():
    """老版酒馆和 AnimaVN 自己导出的文件,第一行写的是真名,照旧以第一行为准"""
    text = _lines(
        {"chat_metadata": {}, "user_name": "玩家", "character_name": "Anima"},
        {"name": "别的名字", "is_user": False, "mes": "你好"},
        {"name": "旧人设", "is_user": True, "mes": "嗯"},
    )

    parsed = parse_st_jsonl("x", text)

    assert (parsed["character_name"], parsed["user_name"]) == ("Anima", "玩家")


def test_unused_header_and_no_message_names_falls_back_to_empty_and_user():
    text = _lines(
        {"chat_metadata": {}, "user_name": "unused", "character_name": "unused"},
        {"is_user": False, "mes": "你好"},
        {"is_user": True, "mes": "嗯", "name": "  "},
    )

    parsed = parse_st_jsonl("x", text)

    assert (parsed["character_name"], parsed["user_name"]) == ("", "User")


def test_our_own_export_of_a_chat_without_a_card_comes_back_without_a_card():
    """AnimaVN 导出没绑卡的对话:第 0 行 character_name 是空串,消息的 name 是兜底的「Character」。导回来还是没卡,别认成叫 Character 的卡"""
    now = datetime(2026, 2, 3, tzinfo=timezone.utc)
    chat = SimpleNamespace(user_name="玩家", card_name="", tainted=False)
    messages = [SimpleNamespace(role="assistant", swipes=["你好"], swipe_id=0, swipe_info=[{}], created_at=now)]

    parsed = parse_st_jsonl("x", chat_to_jsonl(chat, messages, parent_stem=None))

    assert (parsed["character_name"], parsed["user_name"]) == ("", "玩家")
