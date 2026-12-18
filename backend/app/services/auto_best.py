"""智能下载:扫一部番剧的所有字幕组种子,按偏好(BD>Web、严格分辨率/简中)挑最佳源。

- 补全:库里没有的正片集 → 下最佳源。
- 升级:已有 Web 而出现合格 BD(可能在别的字幕组)→ 下 BD,后处理按画质把 is_active 切到 BD。

一次性手动扫(库页勾选/详情页按钮)与定期扫(auto_best 番剧)共用 scan_bangumi。
种子挂到番剧的「auto」容器订阅(enabled=False,不参与 RSS 轮询),复用下载/后处理管线。
"""
from __future__ import annotations

import logging
import re
import threading
from urllib.parse import urljoin
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.clients.mikan import mikan_client
from app.config import settings
from app.services.subgroup_recommendation import matches_release_filter, preferred_release_filter, publication_order
from app.database import db_session
from app.models import (AutoScanLog, Bangumi, Episode, EpisodeType, Subscription, Torrent,
                        TorrentEpisode, TorrentStatus, VideoFile)
from app.parsers.title_parser import detect_subtitle_tags, parse
from app.services import follow_archive
from app.services.cadence import cadence, coverage
from app.services.phase import before_official_air
from app.services.episode_numbers import canonical_episode_number, season_episode_marker
from app.services.download_paths import media_file_exists, subscription_save_path

log = logging.getLogger(__name__)

AUTO_SUBGROUP_ID = "auto"
_SOURCE_RANK = {"BD": 0, "Web": 1}
AUTO_MODES = {
    follow_archive.MODE: "抢先追更，完结换组",
    "fill_upgrade": "补全缺集并升级 Web→BD",
    "fill_only": "仅补全缺集",
    "review": "只生成建议，确认后下载",
}

# 批量/定期扫描进度(前端轮询)
state: dict = {"running": False, "phase": "", "done": 0, "total": 0, "current": "",
               "result": [], "error": None}


_scan_gate = threading.Lock()


def normalize_mode(value: str | None) -> str:
    mode = str(value or "fill_upgrade").strip().lower()
    return mode if mode in AUTO_MODES else "fill_upgrade"


def _source_rank(source: str | None) -> int:
    return _SOURCE_RANK.get(source, 2) if settings.auto_dl_prefer_bd else 0


_SIZE_RE = re.compile(r"([\d.]+)\s*(TB|GB|MB|KB)", re.I)
_SIZE_UNIT = {"KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}


def _size_bytes(s: str | None) -> int:
    m = _SIZE_RE.search(s or "")
    if not m:
        return 0
    try:
        return int(float(m.group(1)) * _SIZE_UNIT[m.group(2).upper()])
    except (ValueError, KeyError):
        return 0


def _quality_score(title: str) -> int:
    """画质评分(越高越优):满足分辨率/字幕后,据编码/色深判优劣。同分再比体积(码率)。"""
    t = (title or "").lower()
    score = 0
    if re.search(r"10\s*-?\s*bit|ma10p|yuv420p10|hi10p?|x265.*10|10bit", t):
        score += 4                         # 10bit 色深更佳
    if re.search(r"hevc|x265|h\.?\s?265", t):
        score += 2                         # HEVC 同码率画质更好
    elif re.search(r"avc|x264|h\.?\s?264", t):
        score += 1
    if re.search(r"flac|tta|\bpcm\b", t):
        score += 1                         # 无损音轨(BD 常见)
    return score


def _candidate(subgroup_id: str, subgroup_name: str | None, st, work_kind: str | None = None) -> dict | None:
    """把字幕组发布解析为正片候选，交由调用方匹配订阅偏好。"""
    if not st.torrent_url:
        return None
    p = parse(st.title, work_kind=work_kind)
    # SP/OVA/OP·ED/PV 等非正片单发不作为正片候选(否则会被当正片集下载,与真正片撞集号)
    if p.ep_type != "regular":
        return None
    if not p.episodes and not p.is_batch:
        return None
    # 番剧页给的是相对链接(/Download/...torrent)→ 存成绝对 URL
    url = st.torrent_url
    if not url.startswith("http"):
        url = mikan_client.base + "/" + url.lstrip("/")
    return {
        "subgroup_id": subgroup_id, "subgroup_name": subgroup_name,
        "guid": st.episode_url, "torrent_url": url, "title": st.title,
        "episodes": [int(e) for e in p.episodes if float(e).is_integer() and e > 0],
        "preview_label": p.is_preview,
        "is_batch": p.is_batch, "source": p.source, "version": p.version,
        "quality": _quality_score(st.title), "size": _size_bytes(getattr(st, "size", None)),
        "pub": publication_order(getattr(st, "published", None)),
        "published_time": follow_archive.publication_time(getattr(st, "published", None)), "resolution": p.resolution,
    }


def _map_candidate(c: dict, b: Bangumi, offset: int | None, preview: bool) -> bool:
    # 先行版可有独立集数，不能用正式章节的范围裁掉短集。
    marker = season_episode_marker(c["title"])
    if marker and b.season_number and marker[0] != b.season_number:
        return False
    mapping = {}
    for raw in c["episodes"]:
        n = canonical_episode_number(raw, ep_start=1 if preview else b.ep_start,
                                     eps_total=None if preview else b.eps_total,
                                     offset=offset, season_relative=bool(marker))
        if n is None or not float(n).is_integer():
            return False
        mapping[str(float(raw))] = int(n)
    c["episode_number_map"] = mapping
    c["episodes"] = sorted(set(mapping.values()))
    return bool(mapping)


def _candidate_preview(c: dict, bangumi: Bangumi) -> bool:
    label = c.get("preview_label")
    if label is None:  # proposals saved by older versions
        label = parse(c.get("title") or "").is_preview
    try:
        published = datetime.strptime(str(c.get("pub")), "%Y%m%d").date()
    except ValueError:
        published = None
    return bool(label or before_official_air(bangumi.air_date, on=published))


def _reserved_episodes(db: Session, bangumi_id: int, preview: bool) -> set[int]:
    """同阶段已排队/下载/待整理的集号不再交给另一个种子。"""
    rows = db.scalars(select(Episode.number).join(TorrentEpisode).join(Torrent)
                      .where(Episode.bangumi_id == bangumi_id, Episode.type == EpisodeType.REGULAR,
                             Torrent.is_preview.is_(preview), Torrent.status.in_((
                                 TorrentStatus.PENDING, TorrentStatus.DOWNLOADING, TorrentStatus.COMPLETED))))
    return {int(n) for n in rows if n is not None and float(n).is_integer()}


def _current_ranks(db: Session, bangumi_id: int, preview: bool = False) -> dict[int, int]:
    """各正片集当前 is_active 文件的最佳片源等级(用于判断是否值得升级)。"""
    rows = db.execute(
        select(Episode.number, VideoFile.source, VideoFile.relative_path)
        .join(VideoFile, VideoFile.episode_id == Episode.id)
        .join(Torrent, VideoFile.torrent_id == Torrent.id)
        .where(Episode.bangumi_id == bangumi_id, Episode.type == EpisodeType.REGULAR,
               Torrent.is_preview.is_(preview), VideoFile.is_active.is_(True))).all()
    out: dict[int, int] = {}
    for number, source, relative_path in rows:
        if number is None or not float(number).is_integer() or not media_file_exists(relative_path):
            continue
        ep = int(number)
        out[ep] = min(out.get(ep, 99), _source_rank(source))
    return out


def _auto_sub(db: Session, bangumi: Bangumi) -> Subscription:
    expected_path = subscription_save_path(bangumi.title)
    sub = db.execute(select(Subscription).where(
        Subscription.bangumi_id == bangumi.id,
        Subscription.mikan_subgroup_id == AUTO_SUBGROUP_ID)).scalar_one_or_none()
    if sub is None:
        sub = Subscription(
            bangumi_id=bangumi.id, mikan_subgroup_id=AUTO_SUBGROUP_ID,
            subgroup_name="智能下载", enabled=False, backfill=False, exclude_batch=False,
            save_path=expected_path)
        db.add(sub)
        db.flush()
    elif sub.save_path != expected_path:
        # 智能下载订阅是内部容器，路径必须始终跟随当前下载根；否则改根后新集仍落旧目录。
        sub.save_path = expected_path
        db.flush()
    return sub


def _submit_candidate(db: Session, sub: Subscription, c: dict) -> bool:
    """建 Torrent 行 + 关联正片集 + 提交下载器。

    guid 已存在:之前提交失败(SUBMIT_FAILED)的修正 URL 后重试,其余跳过。
    """
    from app.services.events import emit
    from app.services.rss_engine import _submit
    existing = db.execute(select(Torrent).where(
        Torrent.guid == c["guid"])).scalar_one_or_none()
    if existing is not None:
        if existing.subscription.bangumi_id != sub.bangumi_id or existing.is_preview != _candidate_preview(c, sub.bangumi):
            return False
        retry_missing_archive = (
            existing.status == TorrentStatus.ARCHIVED
            and not any(media_file_exists(f.relative_path) for f in existing.files)
        )
        duplicate_upgrade = (c.get("collection_group") and existing.status == TorrentStatus.SKIPPED
                             and (existing.error_message or "").startswith("重复("))
        if existing.status != TorrentStatus.SUBMIT_FAILED and not retry_missing_archive and not duplicate_upgrade:
            return False
        if retry_missing_archive and existing.info_hash:
            from app.clients.downloader import downloader
            try:
                downloader.delete(existing.info_hash, delete_files=False)
            except Exception:  # 不能确认旧任务已解除时保留关联，下次仍可重试。
                log.warning("重提 #%s 前无法解除旧任务", existing.id)
                return False
            existing.info_hash = None
        t = existing
    else:
        t = Torrent(subscription_id=sub.id, guid=c["guid"], title_raw=c["title"])
    p = parse(c["title"], work_kind=sub.bangumi.kind.value)
    parsed_json = p.to_dict()
    if c.get("collection_group"):
        parsed_json["collection_group"] = c["collection_group"]
    if "episode_number_map" in c:
        parsed_json["episode_number_map"] = c["episode_number_map"]
    t.parsed_json = parsed_json
    t.torrent_url = c["torrent_url"]
    t.is_batch = c["is_batch"]
    t.version = c["version"]
    t.is_preview = _candidate_preview(c, sub.bangumi)
    t.status = TorrentStatus.PENDING
    t.error_message = None
    db.add(t)
    db.flush()
    for n in c["episodes"]:
        ep = db.execute(select(Episode).where(
            Episode.bangumi_id == sub.bangumi_id, Episode.type == EpisodeType.REGULAR,
            Episode.number == float(n))).scalar_one_or_none()
        if ep is None:
            ep = Episode(bangumi_id=sub.bangumi_id, number=float(n), type=EpisodeType.REGULAR)
            db.add(ep)
            db.flush()
        if not db.get(TorrentEpisode, (t.id, ep.id)):
            db.add(TorrentEpisode(torrent_id=t.id, episode_id=ep.id))
    db.flush()
    if existing is None:
        emit("on_new", t)
    _submit(db, t.subscription, t)
    return t.status == TorrentStatus.DOWNLOADING


def scan_bangumi(db: Session, bangumi: Bangumi, do_fill: bool = True,
                 do_upgrade: bool = True, submit: bool = True, *, phased: bool = False) -> dict:
    """扫一部番剧:挑最佳源补缺集 + 升级现有源。返回结果摘要。"""
    if not bangumi.mikan_bangumi_id:
        return {"bangumi": bangumi.id, "title": bangumi.title, "reason": "no_catalog", "submitted": 0, "note": "无蜜柑 ID,跳过"}
    if bangumi.auto_download_disabled:
        return {"bangumi": bangumi.id, "title": bangumi.title, "reason": "disabled", "submitted": 0, "note": "已设置停止自动获取,跳过"}
    if settings.storage_mode in ("smb", "nfs"):
        from app.services.storage import is_mounted
        if not is_mounted():
            return {"bangumi": bangumi.id, "title": bangumi.title, "submitted": 0,
                    "reason": "storage_unavailable", "note": "媒体库尚未挂载，暂缓补全"}
    if not bangumi.numbered:
        return {"bangumi": bangumi.id, "title": bangumi.title, "reason": "standalone",
                "submitted": 0, "note": "独立影片或未确认分集的 OVA，请按整部作品选择发布"}
    do_upgrade = do_upgrade and settings.auto_dl_prefer_bd

    finished = phased and bangumi.airing_status.value == "finished"
    subs = [s for s in bangumi.subscriptions if s.enabled and s.poll_mode != "sleep" and s.mikan_subgroup_id not in ("auto", "local")]
    if phased and not subs:
        return {"bangumi": bangumi.id, "submitted": 0, "reason": "no_subscription"}
    detail = mikan_client.get_bangumi(bangumi.mikan_bangumi_id)
    cands: list[dict] = []
    for sg in detail.subgroups:
        for st in sg.torrents:
            c = _candidate(sg.subgroup_id, sg.name, st, bangumi.kind.value)
            if not c or not c["episodes"]:
                continue
            if phased:
                owner = follow_archive.matching_subscription(c, subs, finished)
                if not owner:
                    continue
                c["subscription_id"] = owner.id
            elif not matches_release_filter(c["resolution"], detect_subtitle_tags(c["title"]), preferred_release_filter()):
                continue
            cands.append(c)
    if not cands:
        return {"bangumi": bangumi.id, "title": bangumi.title, "candidates": 0,
                "submitted": 0, "reason": "no_match", "note": "无满足偏好的源(分辨率/字幕严格)"}

    preview = before_official_air(bangumi.air_date)
    if phased and preview:
        return {"bangumi": bangumi.id, "submitted": 0, "reason": "before_broadcast"}
    summary = {"bangumi": bangumi.id, "title": bangumi.title,
               "phase": "preview" if preview else "official", "candidates": len(cands)}
    cands = [c for c in cands if _candidate_preview(c, bangumi) == preview]
    summary["phase_candidates"] = len(cands)
    if not cands:
        return {**summary, "submitted": 0, "reason": "no_phase_match", "note": "没有符合当前阶段和偏好的资源"}
    offsets = dict(db.execute(select(Subscription.mikan_subgroup_id, Subscription.episode_offset)
                              .where(Subscription.bangumi_id == bangumi.id)).all())
    mapped = []
    for c in cands:
        offset = offsets.get(c["subgroup_id"]) or None
        # A season starting at 26 with 12 episodes has two disjoint numbering ranges.
        start = bangumi.ep_start or 1
        if (phased and not preview and offset is None and bangumi.eps_total and start > bangumi.eps_total
                and max(c["episodes"]) <= bangumi.eps_total):
            offset = 1 - start
        if _map_candidate(c, bangumi, offset, preview):
            mapped.append(c)
    summary["unmapped_candidates"] = len(cands) - len(mapped)
    if not mapped:
        return {**summary, "submitted": 0, "reason": "episode_range", "note": "候选集号与本季范围不符，需核对分季和集号偏移"}
    cands = mapped
    handled = db.scalars(select(Torrent).join(Subscription).where(
        Subscription.bangumi_id == bangumi.id)).all()
    have = {t.guid for t in handled if t.status != TorrentStatus.SUBMIT_FAILED and not (t.status == TorrentStatus.ARCHIVED
            and not any(media_file_exists(f.relative_path) for f in t.files))}
    if phased:
        rejected = {follow_archive.release_key(t.guid) for t in handled
                    if t.status in (TorrentStatus.DOWNLOAD_ERROR, TorrentStatus.SKIPPED)
                    and not (finished and t.status == TorrentStatus.SKIPPED and (t.error_message or "").startswith("重复("))}
        cands = [c for c in cands if follow_archive.release_key(c["guid"]) not in rejected]
    archive_needed = None
    if phased:
        summary["stage"] = "collection" if finished else "following"
        target = follow_archive.collection_group(cands, bangumi, settings.auto_dl_prefer_bd) if finished and not preview else None
        if target:
            cands = [c for c in cands if c["subgroup_id"] == target]
            archive_needed = follow_archive.collection_needed(db, bangumi, cands, target, apply=submit)
            summary["collection_group"] = cands[0]["subgroup_name"]
            for c in cands:
                c["collection_group"] = target
        elif not finished:
            cands = [c for c in cands if not c["is_batch"] and len(c["episodes"]) == 1]
    if phased:
        by_key = {follow_archive.release_key(t.guid): t for t in handled}
        eligible = []
        for c in cands:
            old = by_key.get(follow_archive.release_key(c["guid"]))
            if old:
                c["guid"] = old.guid
                if not (finished and old.status == TorrentStatus.SKIPPED and (old.error_message or "").startswith("重复(")):
                    if old.guid in have:
                        continue
            else:
                c["guid"] = urljoin(mikan_client.base, c["guid"])
            eligible.append(c)
        cands = eligible
    else:
        cands = [c for c in cands if c["guid"] not in have]
    if not cands:
        return {**summary, "submitted": 0, "reason": "already_handled", "note": "本阶段合格种子均已有任务或跳过记录"}

    cur = _current_ranks(db, bangumi.id, preview)
    reserved = _reserved_episodes(db, bangumi.id, preview)
    universe = {ep for c in cands for ep in c["episodes"]}
    needed = (universe - cur.keys()) if do_fill else set()
    upgrades = set()
    if do_upgrade:
        upgrades = {ep for c in cands if c["source"] == "BD" for ep in c["episodes"]
                    if ep in cur and cur[ep] > _source_rank("BD")}
    needed = ((archive_needed & universe) if archive_needed is not None else (needed | upgrades)) - reserved
    if not needed:
        queued = sorted(reserved & universe)
        return {**summary, "submitted": 0, "queued_episodes": queued,
                "reason": "in_flight" if queued else "covered",
                "note": ("候选覆盖的集已有同阶段任务或已入库，无需重复提交" if queued
                         else "候选覆盖的集在本阶段已入库，当前策略无可用升级")}

    # 先排除重复过多的合集，再按每一集实际可选的片源和字幕组覆盖选择。
    # 为单集补缺时，不能让不可采用的大 BD 合集挤掉可下载的 Web 单集。
    remaining = set(needed)
    covered = (set(cur) | reserved) - needed
    selected = []
    while remaining:
        usable = []
        best_rank = {}
        for c in cands:
            eps = set(c["episodes"])
            new = eps & remaining
            if c["source"] != "BD":
                new -= upgrades
            if not new or (phased and eps & reserved) or (archive_needed is None and len(eps & covered) > len(new)):
                continue
            rank = 0 if phased and not finished else _source_rank(c["source"])
            usable.append((c, new, rank))
            for ep in new:
                best_rank[ep] = min(best_rank.get(ep, rank), rank)
        if not usable:
            break
        viable = [(c, new) for c, new, rank in usable if all(best_rank[ep] == rank for ep in new)]
        group_coverage = defaultdict(set)
        for c, new in viable:
            group_coverage[c["subgroup_id"]].update(new)
        def priority(option):
            release, new_episodes = option
            if phased and not finished:
                stamp = release["published_time"]
                return (-(stamp if stamp is not None else float("inf")), release["quality"], release["guid"])
            return (len(group_coverage[release["subgroup_id"]]), release["quality"], len(new_episodes),
                    release["version"], release["pub"], release["size"], release["guid"])

        candidate, new = max(viable, key=priority)
        selected.append(candidate)
        covered.update(candidate["episodes"])
        remaining -= new

    submitted = 0
    if submit and selected:
        sub = None if phased else _auto_sub(db, bangumi)
        for c in selected:
            if phased:
                db.refresh(bangumi, ["auto_download_disabled"])
                if bangumi.auto_download_disabled:
                    break
                sub = db.get(Subscription, c["subscription_id"], populate_existing=True)
                if not sub or not sub.enabled or sub.poll_mode == "sleep":
                    continue
            submitted += int(_submit_candidate(db, sub, c))
            if phased:
                db.commit()  # Preserve accepted tasks if a later episode fails.
    db.flush()
    gaps = sorted(remaining)   # 仍缺、但只有「会重复已有集的大合集」能补 → 按去重策略未下,显式留痕
    pending = len(selected) if not submit else 0
    log.info("智能扫描 %s:候选 %s,补/升 %s 集,%s %s 个种子%s",
             bangumi.title, len(cands), len(needed),
             "待确认" if not submit else "提交", pending if not submit else submitted,
             f",留待 {gaps}(仅大合集源,避免重复未下)" if gaps else "")
    result = {**summary,
              "needed": sorted(needed), "submitted": submitted, "pending": pending,
              "gaps": gaps,
            # 进度列表用:本次选中的种子(画质标签 + 集范围),展示「进入下载前」挑了什么
              "picked": [{"title": c["title"][:80], "source": c["source"],
                          "quality": c["quality"], "episodes": sorted(c["episodes"]),
                          "ep_count": len(c["episodes"])} for c in selected]}
    if pending:
        result["reason"] = "awaiting_review"
        result["note"] = f"已生成 {pending} 个待确认建议"
        result["_proposals"] = selected
    elif submitted < len(selected):
        result["reason"] = "not_accepted"
        result["note"] = f"已选 {len(selected)} 个种子，下载器接受 {submitted} 个，其余提交失败或已有任务"
    elif gaps:
        result["reason"] = "overlap"
        result["note"] = "剩余集数只有与现有资源重复过多的合集"
    return result


_busy_titles: set[int] = set()


def _run_one(bid, mode, trigger):
    with _scan_gate:
        if bid in _busy_titles:
            return None
        _busy_titles.add(bid)
    try:
        with db_session() as db:
            b = db.get(Bangumi, bid)
            if not b:
                return None
            if trigger != "follow_tick":
                state["current"] = b.title
            scan_mode = normalize_mode(mode or b.auto_mode)
            do_upgrade = scan_mode in ("fill_upgrade", "review")
            submit = scan_mode != "review"
            try:
                if trigger == "scheduled" and (not b.auto_best or _scan_days(b, {}) is None):
                    return None
                if trigger == "follow_tick" and (not b.auto_best or b.auto_mode != follow_archive.MODE):
                    return None
                if scan_mode == follow_archive.MODE:
                    r = scan_bangumi(db, b, True, False, phased=True)
                else:
                    r = scan_bangumi(db, b, True, do_upgrade, submit=submit)
            except Exception as e:  # noqa: BLE001 — 单部失败不拖垮整批
                db.rollback()
                log.exception("智能扫描 #%s 失败", bid)
                r = {"bangumi": bid, "error": str(e)}
            if scan_mode == follow_archive.MODE:
                r.setdefault("stage", "collection" if b.airing_status.value == "finished" else "following")
            proposals = r.pop("_proposals", [])
            r["mode"] = scan_mode
            r["trigger"] = trigger
            # 摘要落库:详情页「智能下载状态」卡展示上次扫描时间与结果
            changed = b.auto_scan_result != r
            b.auto_scan_at = datetime.now(timezone.utc)
            # picked 体积很小且是用户最需要的解释信息,持久化后重启也能追溯选择结果。
            b.auto_scan_result = r
            log_result = dict(r)
            if proposals:
                log_result["proposals"] = proposals
            if trigger != "follow_tick" or changed or r.get("submitted"):
                db.add(AutoScanLog(bangumi_id=b.id, mode=scan_mode, trigger=trigger, result_json=log_result))
            return r
    finally:
        with _scan_gate:
            _busy_titles.discard(bid)


def run_scan(bangumi_ids: list[int], mode: str | None = None,
             trigger: str = "manual") -> None:
    state.update(running=True, phase="智能扫描", done=0, total=len(bangumi_ids),
                 current="", current_id=None, result=[], error=None)
    try:
        for bid in bangumi_ids:
            state["current_id"] = bid
            r = _run_one(bid, mode, trigger)
            if r:
                state["current"] = r.get("title", "")
                state["result"].append(r)
            state["done"] += 1
    except Exception as e:  # noqa: BLE001
        state["error"] = str(e)
    finally:
        state.update(running=False, phase="完成", current="", current_id=None)


def start_scan(bangumi_ids: list[int], mode: str | None = None,
               trigger: str = "manual") -> bool:
    with _scan_gate:
        if state["running"]:
            return False
        state.update(running=True, current="", current_id=None, error=None, result=[],
                     phase="准备扫描", done=0, total=len(bangumi_ids))
        try:
            threading.Thread(target=run_scan, args=(bangumi_ids, mode, trigger), daemon=True).start()
        except RuntimeError:
            state["running"] = False
            raise
    return True


# The feed is lightweight. Open the full catalogue on a change or a periodic retry.
_feed_signatures = {}


def _scan_days(show, catalog):
    live = [s for s in show.subscriptions if s.enabled and s.mikan_subgroup_id not in ("local", "auto")]
    if not live:
        return 0  # 独立智能补全可不依赖 RSS
    return min((cadence(s, catalog)[1] for s in live if s.poll_mode != "sleep"), default=None)


def scan_following() -> None:
    with db_session() as db:
        shows = db.scalars(select(Bangumi).options(selectinload(Bangumi.subscriptions)).where(
            Bangumi.auto_best.is_(True), Bangumi.auto_mode == follow_archive.MODE,
            Bangumi.auto_download_disabled.is_(False), Bangumi.mikan_bangumi_id.isnot(None),
            Bangumi.subscriptions.any(Subscription.enabled.is_(True) & (Subscription.poll_mode != "sleep") &
                                      Subscription.mikan_subgroup_id.notin_(("auto", "local"))))).all()
        catalog = coverage(db, shows)
        due = []
        signatures = {}
        now = datetime.now(timezone.utc).timestamp()
        for show in shows:
            last = show.auto_scan_result or {}
            age = now - show.auto_scan_at.replace(tzinfo=timezone.utc).timestamp() if show.auto_scan_at else float("inf")
            if show.airing_status.value == "finished":
                days = _scan_days(show, catalog)
                if days is not None and (last.get("stage") != "collection" or
                                         age >= (21600 if last.get("error") else max(21600, days * 86400))):
                    due.append(show.id)
                continue
            try:
                items = mikan_client.fetch_rss_url(f"{mikan_client.base}/RSS/Bangumi?bangumiId={show.mikan_bangumi_id}")
                signature = frozenset(item.guid for item in items)
                if (_feed_signatures.get(show.id) != signature or age >= 900 or last.get("error")
                        or last.get("reason") in ("not_accepted", "storage_unavailable")):
                    due.append(show.id)
                    signatures[show.id] = signature
            except Exception:
                log.warning("全组 RSS 暂不可用 #%s，改查作品页", show.id)
                due.append(show.id)
    for bid in due:
        result = _run_one(bid, follow_archive.MODE, "follow_tick")
        if result and not result.get("error") and bid in signatures:
            _feed_signatures[bid] = signatures[bid]


def scan_auto_all() -> None:
    """定期任务:扫所有开启智能下载的番剧(补全 + 升级)。手动扫描进行中则跳过。"""
    if state["running"]:
        return
    with db_session() as db:
        shows = db.execute(select(Bangumi).options(selectinload(Bangumi.subscriptions)).where(
            Bangumi.auto_best.is_(True), Bangumi.auto_mode != follow_archive.MODE,
            Bangumi.auto_download_disabled.is_(False),
            Bangumi.mikan_bangumi_id.isnot(None))).scalars().all()
        catalog = coverage(db, shows)
        now = datetime.now(timezone.utc)
        ids = []
        for show in shows:
            days = _scan_days(show, catalog)
            if days is None:
                continue
            if days and show.auto_scan_at and not (show.auto_scan_result or {}).get("error"):
                if (now - show.auto_scan_at.replace(tzinfo=timezone.utc)).days < days:
                    continue
            ids.append(show.id)
    if ids:
        log.info("定期智能扫描:%s 部番剧", len(ids))
        start_scan(list(ids), mode=None, trigger="scheduled")
