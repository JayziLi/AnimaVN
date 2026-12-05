"""Decision 模型标注:LLM 写好的句子 → 每句谁说的、什么表情、场景和音乐换没换、该不该出 CG。

前端流式时每写完一句(或几句)发一次;候选(立绘、背景、音乐、CG)、门槛、改过的问法由前端带过来,
接口不查库。判断逻辑在 app/annotate/judge.py,设计见 docs/superpowers/specs/2026-10-01-jev-director-design.md
"""

from dataclasses import replace
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, StringConstraints, model_validator
from sqlalchemy.orm import Session

from app.annotate import client as jev
from app.annotate import connections as conns
from app.annotate import formats, usage
from app.annotate.judge import (
    CG_OFF,
    DEFAULT_PROMPTS,
    KEEP,
    PROMPT_MAX,
    AnnotateInput,
    Choice,
    Line,
    SceneState,
    Thresholds,
    build_request,
    decide,
)
from app.contracts import JEV_BEFORE_LINES, LABEL_MAX, SPEAKER_THRESHOLD, SWITCH_THRESHOLD
from app.db import get_db

router = APIRouter(prefix="/api/annotate", tags=["annotate"])

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LABEL_MAX)]


def _clip(n: int):
    """超长的截掉而不是 422:库里的描述、别名、卡名没有这些上限,写得详细一点的 CG 描述、
    一条长回复就会让整批标注失败,而且前端只看到「失败」、标注悄悄全停了"""
    return BeforeValidator(lambda v: v[:n] if isinstance(v, (str, list)) else v)


def Clipped(n: int):  # noqa: N802 —— 当类型用
    return Annotated[str, _clip(n), StringConstraints(max_length=n)]


def _strip_clip(n: int):
    """先去空格再截:先截的话纯空格的名字会混过非空检查,79 个空格 + 名字会只剩名字的头一个字"""
    return BeforeValidator(lambda v: v.strip()[:n] if isinstance(v, str) else v)


# 卡名和每句的 speaker 用同一套规则:judge 靠 speaker == char 认出角色的台词。酒馆卡的名字原样导入,
# 可能带空格(「星绘 」),只给 char 去空格的话 speaker 永远对不上,这张卡的台词全当别人说的
Name = Annotated[str, _strip_clip(80), StringConstraints(max_length=80)]


# 一次最多判这么多句:每句的题目都带着整份候选,句子多了会超过 Jev 一次 64K token 的上限
MAX_TARGETS = 16


class ChoiceIn(BaseModel):
    label: Label
    aliases: Annotated[list[Label], _clip(20)] = Field(default_factory=list, max_length=20)
    description: Clipped(300) = ""


class LineIn(BaseModel):
    text: Annotated[str, StringConstraints(max_length=2000)]
    speaker: Name | None = None


class BeforeLineIn(BaseModel):
    """上一条回复的一句:只是前情,太长截掉,别让整批标注失败"""

    text: Clipped(2000)
    speaker: Name | None = None


class SceneIn(BaseModel):
    bg: str | None = None
    bgm: str | None = None
    # 这条回复里已经换过了:不再问(一条回复各最多换一次)
    bg_changed: bool = False
    bgm_changed: bool = False
    # 现在画面上的 CG;现在的地点(背景名和说明,CG 题用)
    cg: str | None = None
    place: Clipped(400) = ""


def _threshold(t: dict[str, float]):
    """门槛的默认值和可调范围:前后端共用,在 app/contracts.py"""
    return Field(t["default"], ge=t["min"], le=t["max"])


class ThresholdsIn(BaseModel):
    speaker: float = _threshold(SPEAKER_THRESHOLD)
    bg: float = _threshold(SWITCH_THRESHOLD)
    bgm: float = _threshold(SWITCH_THRESHOLD)
    cg: float = _threshold(SWITCH_THRESHOLD)


def _known_prompt(key: str) -> str:
    """问法的键要是 DEFAULT_PROMPTS 里有的(内核的,加上卡带登记的)"""
    if key not in DEFAULT_PROMPTS:
        raise ValueError(f"没有这个问法:{key}")
    return key


PromptKey = Annotated[str, AfterValidator(_known_prompt)]


class AnnotateRequest(BaseModel):
    # 和 speaker 同一套规则(见 Name),另外不许是空的
    char: Annotated[str, _strip_clip(80), StringConstraints(min_length=1, max_length=80)]
    user: Clipped(80) = ""
    prev: Clipped(8000) = ""
    lines: list[LineIn] = Field(min_length=1, max_length=400)
    targets: list[int] = Field(min_length=1, max_length=MAX_TARGETS)
    # 立绘是 Jev 才带;背景 / BGM 是 Jev 才带。不带就不问
    emotions: list[ChoiceIn] = Field(default_factory=list, max_length=200)
    bgs: list[ChoiceIn] = Field(default_factory=list, max_length=200)
    bgms: list[ChoiceIn] = Field(default_factory=list, max_length=200)
    # CG 是 Jev 才带(只带构图,差分前端按表情挑)
    cgs: list[ChoiceIn] = Field(default_factory=list, max_length=200)
    scene: SceneIn = Field(default_factory=SceneIn)
    # 立绘或玩家台词是 Jev 时问「谁说的」
    ask_speaker: bool = True
    # 角色的台词多问一道「这句的档」(卡带登记了才问,见 judge.register_tone)
    ask_tone: bool = False
    thresholds: ThresholdsIn = Field(default_factory=ThresholdsIn)
    # 插件页里改过的问法;没改的不传,用默认
    prompts: dict[PromptKey, Annotated[str, StringConstraints(max_length=PROMPT_MAX)]] = Field(
        default_factory=dict
    )
    # 上一条 AI 回复的最后几句(Jev 页「带上一条回复」);多了只留最后那几句
    before: Annotated[
        list[BeforeLineIn], BeforeValidator(lambda v: v[-JEV_BEFORE_LINES["max"] :] if isinstance(v, list) else v)
    ] = Field(default_factory=list)

    @model_validator(mode="after")
    def _targets_in_range(self):
        if any(t < 0 or t >= len(self.lines) for t in self.targets):
            raise ValueError("targets 里有超出句子范围的下标")
        return self


class LineDecisionOut(BaseModel):
    index: int
    speaker: str | None
    emotion: str | None
    bg: str | None
    bgm: str | None
    cg: str | None = None
    cg_off: bool = False
    tone: str | None = None
    confidence: dict[str, float]
    # 选了别的但把握没过门槛、所以没换的(speaker / bg / bgm / cg):[选的那项, 把握]
    near: dict[str, tuple[str, float]] = {}


class AnnotateResponse(BaseModel):
    lines: list[LineDecisionOut]
    # 这次请求 Jev 花了多久、多少输入 token(没问 Jev 时都是 0)
    ms: int
    tokens: int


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


def _input(req: AnnotateRequest) -> AnnotateInput:
    """请求 → 出题要的输入。真判(/lines)和只看题(/preview)用的是同一份"""
    return AnnotateInput(
        char=req.char,
        user=req.user,
        prev=req.prev,
        lines=[Line(x.text, x.speaker) for x in req.lines],
        targets=list(dict.fromkeys(req.targets)),
        emotions=_choices(req.emotions),
        bgs=_choices(req.bgs),
        bgms=_choices(req.bgms),
        cgs=_choices(req.cgs),
        scene=SceneState(
            req.scene.bg,
            req.scene.bgm,
            req.scene.bg_changed,
            req.scene.bgm_changed,
            req.scene.cg,
            req.scene.place,
        ),
        ask_speaker=req.ask_speaker,
        ask_tone=req.ask_tone,
        thresholds=Thresholds(
            req.thresholds.speaker, req.thresholds.bg, req.thresholds.bgm, req.thresholds.cg
        ),
        prompts={k: v for k, v in req.prompts.items() if v.strip()},
        before=[Line(x.text, x.speaker) for x in req.before],
    )


@router.post("/lines", response_model=AnnotateResponse)
async def annotate_lines(req: AnnotateRequest, db: Session = Depends(get_db)):
    target = conns.resolve_current(db)
    if target is None:
        raise HTTPException(503, MISSING_KEY)
    inp = _input(req)
    state, questions = build_request(inp)
    answers, tokens, ms = {}, 0, 0
    if questions:
        answer = await _ask(db, state, questions, target)
        answers, tokens, ms = answer.answers, answer.tokens, answer.ms
    return AnnotateResponse(
        lines=[LineDecisionOut(**d.__dict__) for d in decide(inp, answers)], ms=ms, tokens=tokens
    )


class PreviewOut(BaseModel):
    # 题名(e1 第 1 句的表情、bg1、bgm1、cg1、s1……)→ 那道题的问法和选项,和发给 Jev 的一样
    prompts: dict[str, str]


def _question_text(question: dict) -> str:
    """一道题拼成给人看的样子:问法,下面一行一个选项(有说明的带上说明)"""
    options = [label if desc == label else f"{label}:{desc}" for label, desc in question["criteria"].items()]
    return question["instructions"] + "\n选项:\n" + "\n".join(f"- {o}" for o in options)


@router.post("/preview", response_model=PreviewOut)
def preview(req: AnnotateRequest):
    """只拼题、不问 Jev、不记用量:插件抽屉「高级 · 问法」看改过的问法代入一句以后 Jev 实际收到什么。
    请求和 /lines 一样,只出第一个要判的句子的题;不要 key"""
    inp = _input(req)
    _, questions = build_request(replace(inp, targets=inp.targets[:1]))
    return PreviewOut(prompts={name: _question_text(q) for name, q in questions.items()})


class DefaultsOut(BaseModel):
    prompts: dict[str, str]
    keep: str
    # CG 题里「收起 CG」那个选项的名字
    cg_off: str = CG_OFF
    thresholds: ThresholdsIn


@router.get("/defaults", response_model=DefaultsOut)
def defaults():
    """默认问法和门槛:插件页显示、「恢复默认」都从这里拿,默认值只在后端存一份"""
    return DefaultsOut(prompts=DEFAULT_PROMPTS, keep=KEEP, thresholds=ThresholdsIn())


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
