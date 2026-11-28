"""订阅 CRUD(P1:直接传 Mikan ID;P2 升级为搜索向导)。"""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.database import db_session, get_db
from app.models import Bangumi, Subscription, Torrent, TorrentEpisode, VideoFile
from app.schemas import SubscriptionCreate, SubscriptionOut, SubscriptionReleaseFilter
from app.services.download_paths import subscription_save_path

router = APIRouter(prefix="/api/subscriptions", tags=["subscriptions"])

def _poll_in_background(subscription_id: int) -> None:
    from app.services.rss_engine import safe_poll
    with db_session() as db:
        sub = db.get(Subscription, subscription_id)
        if sub:
            safe_poll(db, sub)


@router.post("", response_model=SubscriptionOut, status_code=201)
def create_subscription(payload: SubscriptionCreate, background: BackgroundTasks,
                        db: Session = Depends(get_db)):
    bangumi = db.execute(select(Bangumi).where(
        Bangumi.mikan_bangumi_id == payload.mikan_bangumi_id)).scalar_one_or_none()
    if bangumi is None:
        from app.services.metadata_service import enrich_bangumi
        bangumi = Bangumi(mikan_bangumi_id=payload.mikan_bangumi_id,
                          title=payload.bangumi_title or f"bangumi {payload.mikan_bangumi_id}")
        db.add(bangumi)
        db.flush()
        enrich_bangumi(db, bangumi)   # 三级降级,失败不抛、不阻塞创建
        from app.services.organize import detect_season
        bangumi.season_number = detect_season(bangumi.title)   # 续作季号自动猜,详情页可改

    existing = db.execute(select(Subscription).where(
        Subscription.bangumi_id == bangumi.id,
        Subscription.mikan_subgroup_id == payload.mikan_subgroup_id)).scalar_one_or_none()
    if existing:
        raise HTTPException(409, "该番剧+字幕组的订阅已存在")

    from app.services.follow_archive import enable_for_new_subscription
    enable_for_new_subscription(db, bangumi)
    sub = Subscription(
        bangumi_id=bangumi.id,
        mikan_subgroup_id=payload.mikan_subgroup_id,
        subgroup_name=payload.subgroup_name,
        include_keywords=payload.include_keywords,
        exclude_keywords=payload.exclude_keywords,
        release_filter=payload.release_filter.model_dump() if payload.release_filter else None,
        pinned_guids=payload.pinned_guids,
        blocked_guids=payload.blocked_guids,
        # 默认按连载状态推导:连载中排除合集,完结老番允许合集(场景 C 决议)
        exclude_batch=payload.exclude_batch if payload.exclude_batch is not None
        else bangumi.airing_status.value == "airing",
        backfill=payload.backfill,
        save_path=payload.save_path or subscription_save_path(bangumi.title),
    )
    db.add(sub)
    db.commit()

    background.add_task(_poll_in_background, sub.id)   # 创建后立即首轮轮询(补齐/建基线)
    return _to_out(sub, bangumi.title)


@router.get("", response_model=list[SubscriptionOut])
def list_subscriptions(include_internal: bool = False, db: Session = Depends(get_db)):
    """默认只列用户创建的真实订阅。

    local/auto 是实现用容器,不是用户可编辑的订阅源;仅诊断时显式 include_internal=true。
    """
    q = select(Subscription).options(joinedload(Subscription.bangumi))
    if not include_internal:
        q = q.where(Subscription.mikan_subgroup_id.notin_(("local", "auto")))
    subs = db.execute(q).scalars().all()
    return [_to_out(s, s.bangumi.title) for s in subs]


def _sub_source(sub: Subscription) -> str:
    """订阅来源:rss / local(本地导入)/ auto(智能下载)。"""
    return {"local": "local", "auto": "auto"}.get(sub.mikan_subgroup_id, "rss")


@router.patch("/{sub_id}", response_model=SubscriptionOut)
def update_subscription(sub_id: int, payload: dict, background: BackgroundTasks,
                        db: Session = Depends(get_db)):
    sub = db.get(Subscription, sub_id)
    if not sub:
        raise HTTPException(404)
    allowed = {"include_keywords", "exclude_keywords", "pinned_guids", "blocked_guids",
               "exclude_batch", "backfill", "save_path", "enabled", "subgroup_name",
               "episode_offset", "release_filter"}
    if payload.get("release_filter") is not None:
        try:
            payload["release_filter"] = SubscriptionReleaseFilter.model_validate(payload["release_filter"]).model_dump()
        except ValidationError as exc:
            raise HTTPException(422, "请同时填写有效的分辨率和字幕语言") from exc
    for k, v in payload.items():
        if k in allowed:
            if k == "backfill" and v != sub.backfill:
                sub.follow_baseline_guids = None
                sub.last_checked_at = None
                sub.last_poll_summary = None
            setattr(sub, k, v)
    db.commit()
    background.add_task(_poll_in_background, sub.id)   # 规则变更立即重新评估
    return _to_out(sub, sub.bangumi.title)


@router.post("/{sub_id}/poll")
def poll_subscription_now(sub_id: int, db: Session = Depends(get_db)):
    """立即检查一个真实订阅,返回本次过滤/提交结果。"""
    from app.services.rss_engine import safe_poll
    sub = db.get(Subscription, sub_id)
    if not sub:
        raise HTTPException(404)
    if sub.mikan_subgroup_id in ("local", "auto"):
        raise HTTPException(400, "系统内部来源不能执行订阅检查")
    if sub.bangumi.auto_download_disabled:
        raise HTTPException(409, "该番剧已设置停止自动获取")
    result = safe_poll(db, sub)
    db.commit()
    return result


@router.post("/{sub_id}/replace-source", response_model=SubscriptionOut)
def replace_subscription_source(sub_id: int, payload: dict, background: BackgroundTasks,
                                db: Session = Depends(get_db)):
    """原子更换字幕组:保留规则、路径和历史任务,清除只属于旧源的 GUID 偏差。"""
    sub = db.get(Subscription, sub_id)
    if not sub:
        raise HTTPException(404)
    if sub.mikan_subgroup_id in ("local", "auto"):
        raise HTTPException(400, "系统内部来源不能更换")
    subgroup_id = str(payload.get("mikan_subgroup_id") or "").strip()
    if not subgroup_id or subgroup_id in ("local", "auto"):
        raise HTTPException(400, "字幕组 ID 非法")
    conflict = db.execute(select(Subscription.id).where(
        Subscription.bangumi_id == sub.bangumi_id,
        Subscription.mikan_subgroup_id == subgroup_id,
        Subscription.id != sub.id)).scalar_one_or_none()
    if conflict:
        raise HTTPException(409, "该番剧已经订阅这个字幕组")
    if subgroup_id != sub.mikan_subgroup_id:
        sub.mikan_subgroup_id = subgroup_id
        sub.subgroup_name = payload.get("subgroup_name") or f"字幕组 #{subgroup_id}"
        sub.pinned_guids = []
        sub.blocked_guids = []
        sub.last_checked_at = None
        sub.follow_baseline_guids = None
        sub.last_poll_summary = None
        sub.last_poll_ok = True
        sub.last_poll_error = None
        db.commit()
        if sub.enabled and not sub.bangumi.auto_download_disabled:
            background.add_task(_poll_in_background, sub.id)
    return _to_out(sub, sub.bangumi.title)


def _purge_subscription(db: Session, sub: Subscription, delete_files: bool) -> None:
    """删除订阅及其下载任务/库记录(下载器任务一并移除,可选删文件)。番剧/剧集保留(可能被其它订阅共用)。"""
    import os

    from app.clients.downloader import downloader
    from app.services.postprocess import _apply_version_switch
    torrents = db.execute(select(Torrent).where(
        Torrent.subscription_id == sub.id)).scalars().all()
    no_dl = {t.id for t in torrents if not t.info_hash}   # 本地导入/智能下载容器:不在下载器里
    for t in torrents:
        if t.info_hash:
            try:
                downloader.delete(t.info_hash, delete_files=delete_files)
            except Exception:  # noqa: BLE001 — 下载器里可能已不存在
                pass
    t_ids = [t.id for t in torrents]
    touched_eps: set[int] = set()
    if t_ids:
        for vf in db.execute(select(VideoFile).where(VideoFile.torrent_id.in_(t_ids))).scalars():
            if vf.episode_id:
                touched_eps.add(vf.episode_id)   # 番剧/剧集保留:该集少了文件,删后要重算 active
            # 容器文件下载器删不到 → 勾选删文件时直接删盘(限下载根内)
            if delete_files and vf.torrent_id in no_dl:
                try:
                    os.remove(settings.download_root_local / vf.relative_path)
                except OSError:
                    pass
            db.delete(vf)
        for te in db.execute(select(TorrentEpisode).where(
                TorrentEpisode.torrent_id.in_(t_ids))).scalars():
            db.delete(te)
        db.flush()             # 文件/集关联先落删,解开对 torrent 的引用,再删 torrent / 订阅
        for t in torrents:
            db.delete(t)
    db.flush()
    db.delete(sub)
    db.flush()
    # 番剧未删(剧集可能被其它订阅共用)→ 把失去 active 文件的集重算到次优源
    for ep_id in touched_eps:
        _apply_version_switch(db, ep_id)


@router.delete("/{sub_id}", status_code=204)
def delete_subscription(sub_id: int, delete_files: bool = False, db: Session = Depends(get_db)):
    sub = db.get(Subscription, sub_id)
    if not sub:
        raise HTTPException(404)
    if sub.mikan_subgroup_id in ("local", "auto"):
        raise HTTPException(400, "系统内部来源不能单独删除;请在番剧页管理对应资源")
    _purge_subscription(db, sub, delete_files)
    db.commit()


@router.post("/batch-delete")
def batch_delete(payload: dict, db: Session = Depends(get_db)):
    """批量删除订阅。payload: {ids:[...], delete_files?:bool}。"""
    ids = payload.get("ids") or []
    delete_files = bool(payload.get("delete_files"))
    done: list[int] = []
    failed: list[int] = []
    for sid in ids:
        sub = db.get(Subscription, sid)
        if not sub or sub.mikan_subgroup_id in ("local", "auto"):
            failed.append(sid)
            continue
        _purge_subscription(db, sub, delete_files)
        done.append(sid)
    db.commit()
    return {"done": done, "failed": failed}


def _to_out(sub: Subscription, title: str) -> SubscriptionOut:
    return SubscriptionOut(
        id=sub.id, bangumi_id=sub.bangumi_id,
        mikan_bangumi_id=sub.bangumi.mikan_bangumi_id, bangumi_title=title,
        mikan_subgroup_id=sub.mikan_subgroup_id, subgroup_name=sub.subgroup_name,
        include_keywords=sub.include_keywords or [], exclude_keywords=sub.exclude_keywords or [],
        release_filter=sub.release_filter,
        pinned_guids=sub.pinned_guids or [], blocked_guids=sub.blocked_guids or [],
        bangumi_eps_total=sub.bangumi.eps_total,
        episode_offset=sub.episode_offset or 0,
        last_poll_ok=sub.last_poll_ok if sub.last_poll_ok is not None else True,
        last_poll_error=sub.last_poll_error, last_poll_summary=sub.last_poll_summary,
        exclude_batch=sub.exclude_batch, backfill=sub.backfill, save_path=sub.save_path,
        enabled=sub.enabled, last_checked_at=sub.last_checked_at, source=_sub_source(sub))
