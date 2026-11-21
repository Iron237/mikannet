"""Read-only shared-library endpoints consumed by NipaPlay's mobile clients."""
from pathlib import PurePosixPath
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.files import _safe_path, named_media
from app.database import get_db
from app.models import Bangumi, Episode, Subscription, Torrent, VideoFile

router = APIRouter(prefix="/api/media/local/share", tags=["nipaplay"])


@router.get("/animes")
def shared_animes(request: Request, db: Session = Depends(get_db)):
    rows = db.execute(select(Bangumi, func.count(VideoFile.id))
                      .join(Subscription, Subscription.bangumi_id == Bangumi.id)
                      .join(Torrent).join(VideoFile).where(VideoFile.is_active.is_(True))
                      .group_by(Bangumi.id).order_by(Bangumi.title))
    base = str(request.base_url).rstrip("/")
    return {"items": [{"animeId": show.id, "name": show.title, "nameCn": show.title,
                       "episodeCount": count, "imageUrl": (
                           base + "/data/" + quote(show.poster_path) if show.poster_path else None)}
                      for show, count in rows]}


@router.get("/animes/{anime_id}")
def shared_episodes(anime_id: int, db: Session = Depends(get_db)):
    if not db.get(Bangumi, anime_id):
        raise HTTPException(404, "番剧不存在")
    rows = db.execute(select(VideoFile, Episode, Torrent.is_preview)
                      .join(Torrent, VideoFile.torrent_id == Torrent.id)
                      .join(Subscription, Torrent.subscription_id == Subscription.id)
                      .outerjoin(Episode, VideoFile.episode_id == Episode.id)
                      .where(Subscription.bangumi_id == anime_id, VideoFile.is_active.is_(True))
                      .order_by(Torrent.is_preview, Episode.type, Episode.number, VideoFile.relative_path))
    episodes = []
    for file, ep, preview in rows:
        try:
            path, _ = _safe_path(file.relative_path)
            if not path.is_file():
                continue
        except (OSError, HTTPException):
            continue
        name = PurePosixPath(file.relative_path).name
        title = name
        if ep and ep.type.value == "regular" and ep.number is not None:
            title = f"第 {ep.number:g} 话 · {ep.title or name}"
        episodes.append({"shareId": str(file.id), "fileName": name,
                         "title": ("先行版 · " if preview else "") + title,
                         "fileExists": True, "fileSize": file.size or 0,
                         "streamPath": f"/api/media/local/share/episodes/{file.id}/{quote(path.name, safe='')}"})
    return {"data": {"episodes": episodes}}


@router.head("/episodes/{file_id}/{filename}")
@router.get("/episodes/{file_id}/{filename}")
def stream_episode(file_id: int, filename: str, db: Session = Depends(get_db)):
    return named_media(file_id, filename, db)
