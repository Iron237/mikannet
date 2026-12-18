"""Scheduled checks use indexed library coverage, never a filesystem walk."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import AiringStatus, Episode, EpisodeType, Torrent, VideoFile


def coverage(db, shows):
    ids = {b.id for b in shows if b.airing_status == AiringStatus.FINISHED}
    result = {}
    if not ids:
        return result
    rows = db.execute(select(Episode.bangumi_id, Episode.number, VideoFile.source)
                      .join(VideoFile, VideoFile.episode_id == Episode.id)
                      .join(Torrent, Torrent.id == VideoFile.torrent_id)
                      .where(Episode.bangumi_id.in_(ids), Episode.type == EpisodeType.REGULAR,
                             VideoFile.is_active, ~Torrent.is_preview))
    for bid, number, source in rows:
        if number is None or not float(number).is_integer():
            continue
        regular, bd = result.setdefault(bid, (set(), set()))
        regular.add(number)
        if (source or "").upper() == "BD":
            bd.add(number)
    return result


def cadence(sub, catalog):
    b = sub.bangumi
    if sub.poll_mode == "sleep":
        return "手动休眠", None
    if sub.poll_mode == "normal" or b.airing_status != AiringStatus.FINISHED:
        return "常规", 0
    regular, bd = catalog.get(b.id, (set(), set()))
    start = b.ep_start or 1
    total = b.eps_total or 0
    if total <= 0 or len(regular) < total or not all(i in regular for i in range(start, start + total)):
        return "每天", 1
    if all(i in bd for i in range(start, start + total)):
        return "BD 休眠 · 30 天", 30
    return "每周", 7


def due(sub, catalog):
    _, days = cadence(sub, catalog)
    if days is None:
        return False
    if not days or not sub.last_checked_at or not sub.last_poll_ok or (sub.last_poll_summary or {}).get("failed"):
        return True
    return sub.last_checked_at.replace(tzinfo=timezone.utc) + timedelta(days=days) <= datetime.now(timezone.utc)
