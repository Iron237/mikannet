"""Personal journal and annual nominations for the shared local library."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Bangumi, Setting, Subscription
from app.services.library_period import library_period

router = APIRouter(prefix="/api/journal", tags=["journal"])
Year = Annotated[int, Path(ge=1900, le=9998)]
CST = timezone(timedelta(hours=8))
AWARDS = "最佳动画 最佳原创 最佳改编 最佳剧情 最佳画面 最想安利 最失望 最治愈 最好嗑 最烧心 最抽象 最炒作".split()


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["想看", "在看", "看完", "搁置", "弃番"] = "想看"
    watched_episodes: int = Field(default=0, ge=0, le=100000, strict=True)
    user_score: float | None = Field(default=None, ge=0, le=10)
    finished_at: date | None = None
    favorite_characters: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=50)
    genres: list[Annotated[str, Field(max_length=50)]] = Field(default_factory=list, max_length=30)
    voice_actors: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=50)
    personal_review: str = Field(default="", max_length=4000)


class Ballot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    picks: dict[str, PositiveInt]


def show(db, bid):
    b = db.get(Bangumi, bid)
    if not b:
        raise HTTPException(404, "番剧不存在")
    return b


@router.get("/{bangumi_id}", response_model=Record)
def get_record(bangumi_id: int, db: Session = Depends(get_db)):
    return show(db, bangumi_id).watch_record or Record()


@router.put("/{bangumi_id}", response_model=Record)
def save_record(bangumi_id: int, payload: Record, db: Session = Depends(get_db)):
    b = show(db, bangumi_id)
    today = datetime.now(CST).date()
    if payload.status == "看完":
        payload.finished_at = payload.finished_at or today
        if payload.finished_at > today:
            raise HTTPException(422, "看完日期不能晚于今天")
        if not payload.watched_episodes:
            payload.watched_episodes = b.eps_total or 1
    else:
        payload.finished_at = None
    b.watch_record = payload.model_dump(mode="json")
    db.commit()
    return payload


def annual_rows(db, year):
    start = datetime(year, 1, 1) - timedelta(hours=8)
    end = datetime(year + 1, 1, 1) - timedelta(hours=8)
    subs = (select(Subscription.bangumi_id, func.min(Subscription.created_at).label("since"))
            .where(Subscription.created_at >= start, Subscription.created_at < end,
                   Subscription.mikan_subgroup_id.notin_(("auto", "local")))
            .group_by(Subscription.bangumi_id).subquery())
    # Use the library's premiere rule even when no RSS subscription exists.
    metadata = db.execute(select(Bangumi.id, Bangumi.year, Bangumi.season_str, Bangumi.air_date))
    new_ids = [bid for bid, y, season, day in metadata if library_period(y, season, day)[0] == year]
    stmt = (select(Bangumi.id, Bangumi.title, Bangumi.year, Bangumi.air_date, Bangumi.poster_path,
                   Bangumi.season_str,
                   Bangumi.studio, Bangumi.watch_record, Bangumi.created_at, subs.c.since)
            .outerjoin(subs, subs.c.bangumi_id == Bangumi.id)
            .where(Bangumi.id.in_(new_ids) | subs.c.since.isnot(None) |
                   Bangumi.watch_record["finished_at"].as_string().startswith(f"{year}-"))
            .order_by(Bangumi.title))
    return db.execute(stmt).all()


@router.get("/annual/{year}")
def annual(year: Year, db: Session = Depends(get_db)):
    rows = annual_rows(db, year)
    ballot = db.get(Setting, f"awards_{year}")
    saved = ballot.value if ballot else {}
    stamps = {r.id: r.created_at.isoformat() for r in rows}
    picks = {key: bid for key, (bid, stamp) in saved.items() if stamps.get(bid) == stamp}
    quarters = [0] * 4
    library_quarters = [0] * 4
    counts = {key: Counter() for key in ("studio", "genres", "voice_actors", "favorite_characters")}
    items = []
    for r in rows:
        record = r.watch_record or {}
        finished = (record.get("finished_at") or "").startswith(f"{year}-")
        if r.studio:
            counts["studio"][r.studio] += 1
        for key in ("genres", "voice_actors", "favorite_characters"):
            counts[key].update(sorted({v.strip() for v in record.get(key, []) if v.strip()}))
        if r.since:
            quarters[((r.since + timedelta(hours=8)).month - 1) // 3] += 1
        period_year, quarter = library_period(r.year, r.season_str, r.air_date)
        if period_year == year and quarter:
            library_quarters[quarter - 1] += 1
        items.append(dict(period_year=period_year, period_quarter=quarter,
                          id=r.id, title=r.title, year=r.year, air_date=r.air_date, subscribed=bool(r.since),
                          poster=f"/data/{r.poster_path}" if r.poster_path else None,
                          finished=finished, user_score=record.get("user_score"),
                          status=record.get("status"), watched_episodes=record.get("watched_episodes", 0)))
    favorites = {key: counter.most_common(3) for key, counter in counts.items()}
    return dict(year=year, favorites=favorites, awards=AWARDS, picks=picks, quarters=quarters, subscribed=sum(quarters),
                library_new=sum(i["period_year"] == year for i in items),
                library_quarters=library_quarters,
                new=sum(bool(r.since) and r.year == year for r in rows),
                older=sum(bool(r.since and r.year and r.year < year) for r in rows),
                finished=sum(i["finished"] for i in items), items=items)


@router.put("/annual/{year}")
def nominate(year: Year, payload: Ballot, db: Session = Depends(get_db)):
    stamps = {r.id: r.created_at.isoformat() for r in annual_rows(db, year)}
    if set(payload.picks) - set(AWARDS) or set(payload.picks.values()) - stamps.keys():
        raise HTTPException(422, "奖项或年度候选无效")
    db.merge(Setting(key=f"awards_{year}", value={k: [v, stamps[v]] for k, v in payload.picks.items()}))
    db.commit()
    return payload
