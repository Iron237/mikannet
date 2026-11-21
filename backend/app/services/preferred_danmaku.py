"""Resolve one native comment track without changing the user's media files."""
import json
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from time import time

from app.clients import dandanplay
from app.clients import episode_danmaku as platforms
from app.models import EpisodeType
from app.services import episode_danmaku as tracks

PRIORITY = ("bilibili", "bahamut", "local", "dandan_combined")


@dataclass(frozen=True)
class Target:
    title: str
    original: str
    subject: int | None
    air_date: str
    season: int
    numbers: tuple[str, ...]
    preview: bool


def target_for(file, episode):
    show = file.torrent.subscription.bangumi
    numbers = ()
    if episode and episode.type == EpisodeType.REGULAR and episode.number and episode.number > 0:
        absolute = episode.number
        local = absolute - (show.ep_start or 1) + 1
        numbers = tuple(dict.fromkeys(f"{n:g}" for n in (local, absolute) if n > 0))
    return Target(show.title, show.title_original or "", show.bgmtv_subject_id, show.air_date or "",
                  show.season_number or 1, numbers, bool(file.torrent.is_preview))


@lru_cache(maxsize=48)
def month_catalog(month, day):
    year, month_no = month.split("-")
    url = f"https://raw.githubusercontent.com/bangumi-data/bangumi-data/master/data/items/{year}/{month_no}.json"
    return json.loads(platforms.read("bgmtv", url))


def broadcast_record(target):
    if not target.subject or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", target.air_date):
        return {}
    try:
        records = month_catalog(target.air_date[:7], int(time()) // 86400)
        return next((r for r in records if any(s.get("site") == "bangumi" and
                    str(s.get("id")) == str(target.subject) for s in r.get("sites", []))), {})
    except (ValueError, TypeError, KeyError):
        return {}


def normal(title):
    return "".join(c for c in unicodedata.normalize("NFKC", title).casefold() if c.isalnum())


def platform_track(video, target, source, record, duration):
    translations = record.get("titleTranslate", {})
    aliases = {normal(t) for t in (target.title, target.original, record.get("title", ""),
               *translations.get("zh-Hans", []), *translations.get("zh-Hant", [])) if t}
    query = target.title
    verified_season = False
    if source == "bilibili":
        key = next((s["id"] for s in record.get("sites", []) if s.get("site") == "bilibili"
                    and str(s.get("id", "")).isdigit()), None)
        if key:
            media = platforms.api(source, "/pgc/review/user", media_id=key)["result"]["media"]
            season = platforms.bili_season("season_id", int(media["season_id"]), int(time()) // 600)
            verified_season = True
            rows = platforms.bili_episodes(season, target.numbers)
        else:
            rows = platforms.bili_catalog(query, target.numbers)
    else:
        query = next(iter(translations.get("zh-Hant", [])), query)
        rows = platforms.baha_catalog(query, target.numbers)
    by_id = {}
    for row in rows:
        if row["number"] not in target.numbers or normal(row["anime"]) not in aliases:
            continue
        if row["season"] is not None and row["season"] != target.season:
            continue
        platform_bound = verified_season or (source == "bahamut" and any(
            s.get("site") == "gamer" and str(s.get("id")) == str(row.get("acg_sn"))
            for s in record.get("sites", [])))
        if target.season > 1 and not platform_bound and row["season"] is None:
            continue
        # Bahamut's duration is in whole minutes. Prefer its primary edition.
        if source == "bahamut" and row.get("edition") not in (None, "0"):
            continue
        by_id[row["id"]] = row
    if len(by_id) != 1:
        return None, {"status": "needs_selection" if by_id else "empty"}
    row = next(iter(by_id.values()))
    if duration and row["duration"] and abs(duration - row["duration"]) > (60 if source == "bahamut" else 15):
        return None, {"status": "needs_selection", "reason": "duration_mismatch"}
    selection = tracks.Selection(picks=[tracks.Pick(source=source, id=row["id"])])
    entries, report = tracks.assemble(video, selection)
    return (tracks.export(entries) if entries else None,
            {**report["sources"][0], "id": row["id"], "url": row["url"]})


def resolve(video: Path, target: Target, original_name=None):
    stat = video.stat()
    sidecar = video.with_suffix(".xml")
    xml_stamp = None
    if not sidecar.is_symlink() and sidecar.is_file():
        st = sidecar.stat()
        xml_stamp = (st.st_size, st.st_mtime_ns)
    return _resolve(video, target, original_name, stat.st_size, stat.st_mtime_ns, xml_stamp,
                    dandanplay.configured(), int(time()) // 600)


@lru_cache(maxsize=8)
def _resolve(video, target, original_name, size, mtime, xml_stamp, configured, period):
    attempts = {}
    def selected(source, data, count):
        return data, {"status": "ok", "source": source, "count": count, "attempts": attempts}
    if target.numbers and not target.preview:
        record = broadcast_record(target)
        duration = tracks.video_duration(video, size, mtime)
        for source in PRIORITY[:2]:
            try:
                data, report = platform_track(video, target, source, record, duration)
                attempts[source] = report
                if data:
                    return selected(source, data, report["count"])
            except Exception as exc:
                attempts[source] = tracks.source_error(exc)
    if xml_stamp:
        try:
            entries, report = tracks.assemble(video, tracks.Selection(picks=[tracks.Pick(source="local", id=0)]))
            attempts["local"] = report["sources"][0]
            if entries:
                return selected("local", tracks.export(entries), len(entries))
        except Exception as exc:
            attempts["local"] = tracks.source_error(exc)
    if configured and not target.preview:
        try:
            match = dandanplay.match(video, original_name)
            if match["exact"] and len(match["choices"]) == 1:
                choice = match["choices"][0]
                data, count = dandanplay.download(choice["episode_id"], choice["shift"])
                if count:
                    attempts["dandan_combined"] = {"status": "ok", "count": count}
                    return selected("dandan_combined", data, count)
            attempts["dandan_combined"] = {"status": "needs_selection"}
        except Exception as exc:
            attempts["dandan_combined"] = tracks.source_error(exc)
    elif not configured:
        attempts["dandan_combined"] = {"status": "unconfigured"}
    status = "needs_selection" if target.preview or any(
        a["status"] == "needs_selection" for a in attempts.values()) else "empty"
    return None, {"status": status, "source": None, "count": 0, "attempts": attempts}
