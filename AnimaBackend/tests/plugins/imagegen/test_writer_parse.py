"""读指导模型回的那段:JSON 前后夹着带花括号的话(漏出来的思考、草稿、注释)也要找对那个对象;
分镜和理由超过出图接口的上限时截掉,别让后面出图 422。不访问网络。"""

import pytest

from app.plugins.imagegen import writer
from app.plugins.imagegen.schemas import GenerateIn

REAL = (
    '{"draw": true, "at": 2, "importance": 2, "title": "河堤牵手", "description": "河堤上第一次牵手",'
    ' "scene": "riverbank, sunset", "people": [{"who": "Mira", "tags": "holding hands, blush", "clothes": "yukata"}]}'
)


@pytest.mark.parametrize(
    "text",
    [
        # 中转把英文思考漏进正文,思考里复述了格式
        "I'm thinking through how to approach this. The format wants {draw, importance} and a scene.\n" + REAL,
        # 本地推理模型把 <think> 写进正文,里面先写了一版没写完的草稿
        '<think>先打个草稿:{"draw": true, "scene": ..., "people": [...]} 好,写正式的</think>\n' + REAL,
        # JSON 后面跟一句带 {} 的注释
        REAL + "\n(注:people 没写的人留空 {})",
        # 截断的草稿里有能读成对象的子对象,不能拿到它
        '草稿 {"draw": true, "people": [{"who": "Mira"}], ...\n正式:\n' + REAL,
        # 先说不画、又改主意:取后面那个
        '{"draw": false}\n想了想还是要画:\n' + REAL,
        # 代码块里的老格式照旧
        "```json\n" + REAL + "\n```",
    ],
)
def test_parse_json_skips_prose_with_braces(text):
    data = writer.parse_json(text)
    assert data["scene"] == "riverbank, sunset"
    assert data["people"][0]["who"] == "Mira"
    r = writer.to_result(data, mode="auto", n_lines=5)
    assert r.draw is True and r.title == "河堤牵手"


def test_parse_json_prefers_the_object_with_the_fields_it_asked_for():
    # 注释里写了个像样的小对象:按要的字段挑,别把注释当回复
    text = REAL + '\n(注:Mira 的衣服照上次的 {"who": "Mira", "clothes": "yukata"})'
    data = writer.parse_json(text, keys=("draw", "scene", "people"))
    assert data["scene"] == "riverbank, sunset"
    # 状态笔记和外貌也一样
    note = '我先想想 {"who": "Mira"} 这样写行不行。\n{"place": "河堤", "people": [{"who": "Mira", "look": "blue hair"}], "story": "牵手"}'
    assert writer.parse_json(note, keys=("place", "people", "story"))["story"] == "牵手"
    look = '{"tags": "blue hair, long hair", "outfit": "yukata", "gender": "female"}\n(参考了卡上的 {"char": "Mira"})'
    assert writer.parse_json(look, keys=("tags", "outfit", "gender", "name_tag"))["tags"] == "blue hair, long hair"


def test_parse_json_errors_stay_the_same():
    with pytest.raises(writer.WriterError, match="指导模型回的不是 JSON"):
        writer.parse_json("我觉得这里不用画")
    # 有 { 但一个都读不出来:带上原来的报错,方便排查
    with pytest.raises(writer.WriterError, match="指导模型回的 JSON 解析不了:") as e:
        writer.parse_json('{"draw": true, "scene": ...}')
    assert e.value.raw.startswith('{"draw"')


def test_long_description_and_reason_are_clipped_to_what_the_draw_request_takes():
    # 改过的说明书要求写详细分镜、或者模型用英文写一大段:截到出图接口的上限,不然出图 422,前面那次构思白花钱
    r = writer.to_result({"draw": True, "scene": "cafe", "description": "长" * 450, "reason": "因" * 500}, mode="auto", n_lines=3)
    assert len(r.description) == 400 and len(r.reason) == 400
    GenerateIn(title=r.title, description=r.description, picture={"scene": "cafe"})
    # 分镜是空的时前端退到 reason
    r = writer.to_result({"draw": True, "scene": "cafe", "description": "", "reason": "因" * 500}, mode="auto", n_lines=3)
    GenerateIn(title=r.title, description=r.description or r.reason, picture={"scene": "cafe"})
