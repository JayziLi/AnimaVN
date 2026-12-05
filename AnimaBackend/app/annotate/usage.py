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
