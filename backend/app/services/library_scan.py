"""番剧库扫描:就地识别已整理到 NAS(/downloads)里的视频,登记进库(不移动文件)。

场景:用户的成片已经按 `番剧名/…` 摆在下载根目录(本地导入移动过去的、或历史下载),
但库里没有对应的 VideoFile 记录(DB 被清过)。本扫描遍历 download_root 下每个顶层
文件夹 → 按标题匹配已有 Bangumi(匹配不到则 Mikan 搜索创建)→ 把夹内每个视频就地登记:
解析集数/分辨率/字幕组/片源 + ffprobe + 映射剧集,挂在该番剧的「本地导入」容器订阅下。

增量同步(每次扫描都与磁盘比对,保持库与磁盘一致):
- 新增:磁盘有、库没有 → 登记 + 探测 + 映射。
- 变更:同一路径但文件大小变了(换源/重压)→ 重探测更新。
- 删除:库里(容器登记的)有、磁盘已不在 → 移除记录并重算该集 is_active。
qB 种子下载的文件由后处理管,本扫描只比对「容器」(库扫描/本地导入)登记的文件。
"""
from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from sqlalchemy import select

from app.config import settings
from app.database import db_session
from app.models import (Bangumi, BdRelease, Episode, EpisodeType, Kind, Subscription,
                        Torrent, TorrentEpisode, TorrentStatus, VideoFile)
from app.parsers.title_parser import detect_source, parse
from app.services import media_probe
from app.services.bd_scan import (bd_is_extra_video, bd_subfolders, is_bd_release_dir,
                                  is_extra_dir)
from app.services.episode_numbers import canonical_episode_number, season_episode_marker
from app.services.local_import import LOCAL_SUBGROUP_ID

log = logging.getLogger(__name__)

state = {"running": False, "phase": "", "done": 0, "total": 0,
         "current": "", "registered": 0, "updated": 0, "removed": 0,
         "matched": [], "unmatched": [], "skipped": 0, "error": None}

_ILLEGAL = re.compile(r'[<>:"/\\|?*]')
_NORM = re.compile(r"[\s·:：!！?？,，.。\-—_~、]+")
_BRACKET = re.compile(r"\[[^\]]*\]")
# 裸盘结构(蓝光 BDMV/STREAM、DVD VIDEO_TS):整盘,不逐文件当集登记
_RAW_DISC_DIRS = {"BDMV", "STREAM", "VIDEO_TS"}


def _safe(name: str) -> str:
    return _ILLEGAL.sub(" ", name or "").strip()


def _norm(name: str) -> str:
    """归一化标题用于模糊匹配:去空白/标点,小写。"""
    return _NORM.sub("", (name or "").strip()).lower()


def _clean(name: str) -> str:
    """去掉 [字幕组]/[Ma10p_1080p] 等方括号段,取核心标题(VCB 式发行夹名才匹配得到番剧)。"""
    return _BRACKET.sub(" ", name or "").strip()


def _build_index(db) -> tuple[dict, dict]:
    """已有番剧的标题索引:精确(净化标题)+ 归一化(含原名,便于罗马音/英文夹名匹配)。"""
    bs = db.execute(select(Bangumi)).scalars().all()
    exact, norm = {}, {}
    for b in bs:
        exact.setdefault(_safe(b.title), b)
        norm.setdefault(_norm(b.title), b)
        if b.title_original:
            norm.setdefault(_norm(b.title_original), b)
    return exact, norm


def _match_or_create(db, folder: str, create: bool = True) -> Bangumi | None:
    """文件夹名 → Bangumi:先精确/归一化匹配已有(夹名原样 + 去方括号核心标题两种)。
    create=False(容器下的 BD 发行)→ 只本地匹配,匹配不到返回 None,不按发行夹名误搜/误建番剧。"""
    from app.clients.mikan import mikan_client
    from app.services.metadata_service import enrich_bangumi
    from app.services.organize import detect_season

    exact, norm = _build_index(db)
    core = _clean(folder)
    b = exact.get(_safe(folder)) or norm.get(_norm(folder)) or (norm.get(_norm(core)) if core else None)
    if b is not None or not create:
        return b
    # 匹配不到 → Mikan 容错搜索创建(用核心标题,让库自动补全这部番剧)
    try:
        hit = mikan_client.search_best(core or folder)
    except Exception as e:  # noqa: BLE001
        log.warning("库扫描:Mikan 搜索 %s 失败: %s", folder, e)
        return None
    if not hit:
        return None
    mid = hit.mikan_bangumi_id
    b = db.execute(select(Bangumi).where(Bangumi.mikan_bangumi_id == mid)).scalar_one_or_none()
    if b is None:
        b = Bangumi(mikan_bangumi_id=mid, title=hit.title or folder)
        db.add(b)
        db.flush()
        enrich_bangumi(db, b)
        b.season_number = detect_season(b.title)
    return b


def _container_torrent(db, b: Bangumi) -> Torrent:
    """该番剧的「本地导入」容器:停用订阅 + 一个 ARCHIVED 合成 Torrent(挂载就地视频)。复用,不重复建。"""
    sub = db.execute(select(Subscription).where(
        Subscription.bangumi_id == b.id,
        Subscription.mikan_subgroup_id == LOCAL_SUBGROUP_ID)).scalar_one_or_none()
    safe = _safe(b.title) or f"bangumi {b.mikan_bangumi_id}"
    if sub is None:
        sub = Subscription(bangumi_id=b.id, mikan_subgroup_id=LOCAL_SUBGROUP_ID,
                           subgroup_name="本地导入", enabled=False, backfill=False,
                           save_path=f"{settings.download_root}/{safe}")
        db.add(sub)
        db.flush()
    # mikan-less 番剧(BD 自动绑定从 bgm.tv 建,无蜜柑 ID)用 b<id> 兜底,避免多部都成 "library:None" 撞唯一键
    key = b.mikan_bangumi_id or ("b" + str(b.id))
    # 官方开播日之前扫到的内容必然是先行 → 独立的先行容器(is_preview),与开播后的
    # 正式容器并存,两阶段互不置灰(_apply_version_switch 每阶段各留 active)
    from app.services.phase import before_official_air
    preview = before_official_air(b.air_date)
    guid = f"library-preview:{key}" if preview else f"library:{key}"
    t = db.execute(select(Torrent).where(Torrent.guid == guid)).scalar_one_or_none()
    if t is None:
        t = Torrent(subscription_id=sub.id, guid=guid,
                    title_raw=f"[番剧库{'·先行' if preview else ''}] {b.title}",
                    parsed_json={}, torrent_url="",
                    is_batch=True, is_preview=preview, status=TorrentStatus.ARCHIVED,
                    completed_at=datetime.now(timezone.utc))
        db.add(t)
        db.flush()
    return t


def _map_episode(db, b: Bangumi, t: Torrent, p, filename: str) -> int | None:
    """解析结果 → episode_id(+ TorrentEpisode)。按 ep_type 归类,非正片不占正片集号。"""
    ep_type = EpisodeType(p.chapter_role or p.ep_type)
    if not b.numbered and (p.ep_type == "regular" or
                           (b.kind == Kind.MOVIE and ep_type == EpisodeType.BONUS_MOVIE)):
        return None
    if ep_type == EpisodeType.REGULAR:
        marker = season_episode_marker(filename)
        offset = None
        if marker is not None:
            season, raw = marker
            if season != (b.season_number or 1):
                return None
        elif len(p.episodes) == 1:
            raw = p.episodes[0]
            if p.group and not t.is_preview:
                offsets = {sub.episode_offset or None for sub in b.subscriptions
                           if _norm(sub.subgroup_name or "") == _norm(p.group)}
                if len(offsets) == 1:
                    offset = offsets.pop()
        else:
            return None
        number = canonical_episode_number(raw, ep_start=1 if t.is_preview else b.ep_start,
                                          eps_total=None if t.is_preview else b.eps_total,
                                          offset=offset, season_relative=marker is not None)
        if number is None:
            return None
    else:
        number = p.episodes[0] if len(p.episodes) == 1 else None
    q = select(Episode).where(Episode.bangumi_id == b.id, Episode.type == ep_type)
    q = q.where(Episode.number == number) if number is not None else q.where(Episode.number.is_(None))
    ep = db.execute(q).scalars().first()
    if ep is None:
        ep = Episode(bangumi_id=b.id, number=number, type=ep_type)
        db.add(ep)
        db.flush()
    if not db.get(TorrentEpisode, (t.id, ep.id)):
        db.add(TorrentEpisode(torrent_id=t.id, episode_id=ep.id))
    return ep.id


def _probe_into(vf: VideoFile, abspath: Path, fallback_res: str | None = None) -> None:
    """ffprobe 写入 VideoFile;失败留行可重探,分辨率退化用文件名解析值。"""
    try:
        r = media_probe.probe(abspath)
        vf.resolution = r.resolution or fallback_res
        vf.video_codec = r.video_codec
        vf.color_depth = r.color_depth
        vf.hdr = r.hdr
        vf.bitrate = r.bitrate
        vf.audio_tracks = r.audio_tracks
        vf.subtitle_tracks = r.subtitle_tracks
        vf.probed_at = datetime.now(timezone.utc)
    except Exception as e:  # noqa: BLE001 — SMB 抖动
        vf.resolution = vf.resolution or fallback_res
        log.warning("库扫描 ffprobe 失败 %s: %s", abspath, e)


def _register_file(db, b: Bangumi, t: Torrent, rel: str, abspath: Path,
                   folder_source: str | None) -> str:
    """就地登记/比对一个视频文件。返回 "added" | "updated" | "unchanged"。

    片源:文件名优先,判不出则继承文件夹上下文(夹名含 BDRip → 内部成片标 BD)。
    已登记:仅本容器登记的文件,若大小变了(换源/重压)→ 重探测;qB 种子文件不动。
    """
    existing = db.execute(select(VideoFile).where(
        VideoFile.relative_path == rel)).scalar_one_or_none()
    if existing is not None:
        if existing.torrent_id == t.id:
            if existing.episode_id is None and b.kind == Kind.OVA and b.numbered:
                parsed = parse(abspath.name, work_kind=b.kind.value)
                existing.episode_id = _map_episode(db, b, t, parsed, abspath.name)
                if existing.episode_id is not None:
                    db.flush()
                    return "updated"
            try:
                cur = abspath.stat().st_size
            except OSError:
                cur = None
            if cur and existing.size and cur != existing.size:
                existing.size = cur
                _probe_into(existing, abspath, parse(abspath.name).resolution)
                db.flush()
                return "updated"
        return "unchanged"
    p = parse(abspath.name, work_kind=b.kind.value)
    vf = VideoFile(torrent_id=t.id, relative_path=rel, subgroup=p.group,
                   source=p.source or folder_source)
    try:
        vf.size = abspath.stat().st_size
    except OSError:
        pass
    db.add(vf)
    db.flush()
    vf.episode_id = _map_episode(db, b, t, p, abspath.name)
    _probe_into(vf, abspath, p.resolution)
    db.flush()
    return "added"


def _reconcile_removed(db) -> int:
    """反向比对:所有库记录里磁盘已不在的文件 → 移除并重算 is_active。

    安全:下载根不可访问或 App 管理的 SMB 未挂载时整轮跳过，避免断线时清空库。
    根健康时父目录整体消失也属于真实缺失（正是旧下载根漂移留下幽灵记录的场景）。
    """
    from app.services.postprocess import _apply_version_switch
    root = Path(settings.download_root_local)
    if not root.is_dir():
        log.warning("库扫描反向比对跳过：下载根不可访问 %s", root)
        return 0
    if settings.storage_mode == "smb":
        from app.services import storage
        if not storage.is_mounted(str(root)):
            log.warning("库扫描反向比对跳过：SMB 未挂载 %s", root)
            return 0
    rows = db.execute(select(VideoFile)).scalars().all()
    removed = 0
    touched: set[int] = set()
    for vf in rows:
        fp = root / vf.relative_path
        if not fp.is_file():
            if vf.episode_id:
                touched.add(vf.episode_id)
            db.delete(vf)
            removed += 1
    if removed:
        db.flush()
        for ep_id in touched:
            _apply_version_switch(db, ep_id)
    return removed


def _heal_bd_extras(db) -> int:
    """全局自愈:有 BD 发行的番剧里、被误登记成正片的 BD 特典 → 移出剧集网格(不动磁盘文件)。

    覆盖任意来源(qB 下载 / 库扫描 / 本地导入)与任意嵌套结构(如 .../短剧/…),与扫描顺序、
    per-file source 无关。判据 = 该番剧有 BD 发行 且 文件名判为 BD 特典(纯集号正片不命中)。
    只从剧集网格摘除文件记录,不动磁盘文件——特典留在发行目录里,经「打开目录」浏览。
    """
    from app.services.postprocess import _apply_version_switch
    bd_bangumi = set(db.execute(select(BdRelease.bangumi_id).where(
        BdRelease.bangumi_id.isnot(None))).scalars())
    if not bd_bangumi:
        return 0
    # 手动导入的发行:正片由向导权威指定(可能特意纳入名字像特典的正片)→ 自愈不得插手
    manual_roots = [r.root_path for r in db.execute(select(BdRelease).where(
        BdRelease.manual_import.is_(True))).scalars()]
    rows = db.execute(select(VideoFile).join(Torrent).join(Subscription).where(
        Subscription.bangumi_id.in_(bd_bangumi), VideoFile.episode_id.isnot(None))).scalars().all()
    removed = 0
    touched: set[int] = set()
    for vf in rows:
        rp = vf.relative_path
        if any(rp == mr or rp.startswith(mr + "/") for mr in manual_roots):
            continue   # 手动导入发行内的文件,尊重手动指定
        if bd_is_extra_video(PurePosixPath(rp).name):
            touched.add(vf.episode_id)
            db.delete(vf)
            removed += 1
    if removed:
        db.flush()
        for ep_id in touched:
            _apply_version_switch(db, ep_id)
        log.info("库扫描:全局自愈移出 %s 个误登记为正片的 BD 特典", removed)
    return removed


def _scan_work(work_dir: Path, root: Path, create: bool = True) -> None:
    """扫描一部作品目录:就地登记其视频、映射剧集、重算 active。
    - 裸盘结构(BDMV/STREAM/VIDEO_TS)跳过;
    - 若该目录是 BD 发行(夹名判为 BD),其特典子目录(NCOP/menu/SPs/CDs/扫描)里的视频交 BD
      扫描归类为特典,不在此当剧集登记(避免重复 + 误顶正片);普通作品夹不跳,保留 Specials 等;
    - create=False(容器下的 BD 发行)→ 只本地匹配番剧,匹配不到记为未匹配、不误建。"""
    # BD 发行:夹名带 BD 标记 或 内容多数是 BD(中文作品名夹放 VCB 发行)
    is_bd = detect_source(work_dir.name) == "BD" or is_bd_release_dir(work_dir)
    vids, skipped = [], 0
    for vp in work_dir.rglob("*"):
        if not (vp.is_file() and media_probe.is_video(vp)):
            continue
        segs = vp.relative_to(work_dir).parts
        if {seg.upper() for seg in segs} & _RAW_DISC_DIRS:
            skipped += 1
        elif is_bd and (any(is_extra_dir(seg) for seg in segs[:-1]) or bd_is_extra_video(vp.name)):
            # BD 特典(子目录命名 或 文件名带描述标签)→ 交 BD 扫描,绝不当正片登记
            skipped += 1
        else:
            vids.append(vp)
    state["skipped"] += skipped
    if skipped:
        log.info("库扫描:%s 内跳过 %s 个裸盘/BD特典视频", work_dir.name, skipped)
    if not vids:
        return
    folder_source = detect_source(work_dir.name)
    with db_session() as db:
        b = _match_or_create(db, work_dir.name, create=create)
        if b is None and not create:
            # BD 容器发行:本地标题匹配不到 → 认 BD 扫描里手动/自动绑定的番剧(两扫描器共认绑定)
            rel_root = str(work_dir.relative_to(root)).replace("\\", "/")
            rb = db.execute(select(BdRelease).where(
                BdRelease.root_path == rel_root)).scalar_one_or_none()
            if rb and rb.bangumi_id:
                b = db.get(Bangumi, rb.bangumi_id)
        if b is None:
            state["unmatched"].append(work_dir.name)
            return
        # 已手动导入正片的 BD 发行:尊重导入向导的权威映射,库扫描不再自动登记其正片
        if is_bd:
            rel_root = str(work_dir.relative_to(root)).replace("\\", "/")
            rb = db.execute(select(BdRelease).where(
                BdRelease.root_path == rel_root)).scalar_one_or_none()
            if rb and rb.manual_import:
                log.info("库扫描:%s 已手动导入正片,跳过自动登记", work_dir.name)
                return
        t = _container_torrent(db, b)
        n = upd = 0
        touched_eps: set[int] = set()
        # (误登记成正片的 BD 特典由扫描末尾 _heal_bd_extras 全局自愈,覆盖 qB/库/本地各来源)
        for vp in vids:
            rel = str(vp.relative_to(root)).replace("\\", "/")
            # 逐文件再看其所在子目录(如 .../SPs/、.../BDRip/)叠加上下文片源
            sub_source = detect_source("/".join(vp.relative_to(work_dir).parts[:-1]))
            try:
                r = _register_file(db, b, t, rel, vp, sub_source or folder_source)
                if r == "added":
                    n += 1
                elif r == "updated":
                    upd += 1
                if r in ("added", "updated"):   # 仅本轮变动的集需重算 active
                    eid = db.execute(select(VideoFile.episode_id).where(
                        VideoFile.torrent_id == t.id,
                        VideoFile.relative_path == rel)).scalar()
                    if eid:
                        touched_eps.add(eid)
            except Exception as e:  # noqa: BLE001 — 单文件失败不拖垮整夹
                log.warning("库扫描登记失败 %s: %s", vp, e)
        state["registered"] += n
        state["updated"] += upd
        if n or upd or touched_eps:
            if n or upd:
                state["matched"].append(f"{b.title}: +{n}" + (f" ~{upd}" if upd else ""))
            # 新增/更新/自愈移除后重算受影响集的 active,保证每集唯一最优(防多 active)
            from app.services.postprocess import _apply_version_switch
            for ep_id in touched_eps:
                _apply_version_switch(db, ep_id)
            # 生命周期:BD 正片就地登记可能令该番全 BD → 即时收尾(停扫/停订阅/删冗余 web)
            from app.services.lifecycle import on_torrent_processed
            on_torrent_processed(db, b.id)


def _run() -> None:
    root = Path(settings.download_root_local)
    state.update(running=True, phase="扫描下载根目录", done=0, total=0, current="",
                 registered=0, updated=0, removed=0, matched=[], unmatched=[],
                 skipped=0, error=None)
    try:
        if not root.is_dir():
            raise FileNotFoundError(f"下载根目录不可访问: {root}")
        folders = sorted([d for d in root.iterdir() if d.is_dir()], key=lambda d: d.name)
        state["total"] = len(folders)
        for idx, folder in enumerate(folders, 1):
            state.update(done=idx, current=folder.name)
            try:
                # 容器感知(与 BD 扫描同粒度):夹下有 BD 命名子目录 → 它是容器(BD 库目录/作品夹),
                # 逐子目录当独立作品、仅本地匹配(不按发行夹名误建番剧);否则该夹本身就是一部作品。
                subs = bd_subfolders(folder)
                if subs:
                    for sub in subs:
                        _scan_work(sub, root, create=False)
                else:
                    _scan_work(folder, root, create=True)
            except Exception as e:  # noqa: BLE001
                log.warning("库扫描处理 %s 失败: %s", folder.name, e)
                state["unmatched"].append(f"{folder.name}(出错)")
        # 反向比对:移除磁盘已删的容器文件,保持库与磁盘一致
        state["phase"] = "比对已删文件"
        try:
            with db_session() as db:
                state["removed"] = _reconcile_removed(db) + _heal_bd_extras(db)
        except Exception as e:  # noqa: BLE001
            log.warning("库扫描反向比对失败: %s", e)
        log.info("番剧库扫描完成:新增 %s 更新 %s 移除 %s,匹配 %s 部,未匹配 %s",
                 state["registered"], state["updated"], state["removed"],
                 len(state["matched"]), len(state["unmatched"]))
    except Exception as e:  # noqa: BLE001
        state["error"] = str(e)
        log.exception("番剧库扫描失败")
    finally:
        state.update(running=False, phase="完成", current="")


def start() -> None:
    if state["running"]:
        return
    threading.Thread(target=_run, daemon=True).start()
