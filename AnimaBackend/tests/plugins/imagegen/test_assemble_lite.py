"""提示词「精简」写法(11-15):长相只用卡上固定的,不加构图句;场景、这一刻穿的、动作照旧"""

from app.plugins.imagegen.assemble import Look, Person, Plan, Style, assemble

PLAN = Plan(
    scene="seaside, afternoon",
    people=(
        Person("守岸人", tags="soft smile, blush", clothes="black off-shoulder jacket", look="long light blue hair, ears flushed"),
        Person("漂泊者", tags="standing, gentle expression", clothes="black shirt", look="short black hair, ears red"),
    ),
    composition="Close-up from the side, sea wind lifting her hair.",
)
LOOKS = {
    "守岸人": Look(tags="light blue hair, purple eyes", gender="female", name_tag="shorekeeper (wuthering waves)"),
    "漂泊者": Look(tags="rover (wuthering waves)", gender="male", player=True),
}


def _build(**kw):
    return assemble(PLAN, LOOKS, Style(artists="wuthering waves, official art"), model="nai-diffusion-5-full", quality="", **kw)


def test_full_is_unchanged_by_default():
    a = _build()
    assert "Close-up from the side" in a.prompt
    assert a.chars[0].prompt == (
        "girl, shorekeeper (wuthering waves), long light blue hair, ears flushed, black off-shoulder jacket, soft smile, blush"
    )
    assert a.chars[1].prompt == "boy, short black hair, ears red, black shirt, standing, gentle expression"


def test_lite_uses_name_tag_or_card_look_and_drops_the_sentence():
    a = _build(lite=True)
    assert "Close-up" not in a.prompt
    assert a.prompt == "1girl, 1boy, couple, wuthering waves, official art, seaside, afternoon"
    # 有角色名标签:只靠标签,不写指导模型的长相、也不写卡上的长相
    assert a.chars[0].prompt == "girl, shorekeeper (wuthering waves), black off-shoulder jacket, soft smile, blush"
    # 没有标签(玩家、原创角色):用卡上写的长相
    assert a.chars[1].prompt == "boy, rover (wuthering waves), black shirt, standing, gentle expression"
    # 反向不变
    assert a.negative == _build().negative


def test_lite_with_reference_leaves_the_look_to_the_image():
    looks = {**LOOKS, "守岸人": Look(tags="light blue hair", gender="female", ref=True)}
    a = assemble(PLAN, looks, Style(), model="nai-diffusion-4-5-full", quality="", lite=True)
    assert a.chars[0].prompt == "girl, black off-shoulder jacket, soft smile, blush"


def test_lite_old_plan_still_fills_the_usual_outfit():
    """10-22 以前存的老画面(look 是 None、没写这一刻穿的):衣服照老规矩补卡上平时的"""
    old = Plan(scene="room", people=(Person("守岸人", tags="smile"),))
    looks = {"守岸人": Look(tags="light blue hair", gender="female", outfit="white dress", name_tag="shorekeeper (wuthering waves)")}
    a = assemble(old, looks, Style(), model="nai-diffusion-5-full", quality="", lite=True)
    assert a.chars[0].prompt == "girl, shorekeeper (wuthering waves), white dress, smile"
