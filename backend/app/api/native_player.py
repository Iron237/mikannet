"""Read-only native playback protocols for NipaPlay and Android DanDanPlay."""
import hashlib
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, unquote
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.files import _safe_path, preferred_track, preferred_xml
from app.api.nipaplay import shared_animes, shared_episodes
from app.database import get_db
from app.models import Bangumi, Episode, Subscription, Torrent, VideoFile
from app.services.episode_danmaku import xml_rows

router = APIRouter(tags=["native-player"])
DDP = "/native/api/v2"
DAV = "/player-dav/"
# Mobile clients may cache across providers. Keep library identifiers away from official IDs.
SHOW_BASE = 1_500_000_000
FILE_BASE = 2_000_000_000


def media_rows():
    return (select(VideoFile, Bangumi, Episode)
            .join(Torrent, VideoFile.torrent_id == Torrent.id)
            .join(Subscription, Torrent.subscription_id == Subscription.id)
            .join(Bangumi, Subscription.bangumi_id == Bangumi.id)
            .outerjoin(Episode, VideoFile.episode_id == Episode.id)
            .where(VideoFile.is_active.is_(True)))


def item(file, show, episode):
    name = Path(file.relative_path).name
    number = episode.number if episode else None
    title = f"第 {number:g} 话 · {episode.title or name}" if number is not None else name
    return {"animeId": SHOW_BASE + show.id, "animeTitle": show.title, "episodeId": FILE_BASE + file.id,
            "episodeTitle": title, "episodeNumber": number, "type": "tv", "shift": 0}


class MatchRequest(BaseModel):
    fileName: str = Field(default="", max_length=1024)
    fileSize: int = Field(default=0, ge=0)
    fileHash: str = Field(default="", max_length=128)


@lru_cache(maxsize=128)
def head_hash(path, size, mtime):
    with path.open("rb") as stream:
        return hashlib.md5(stream.read(16 * 1024 * 1024)).hexdigest()


@router.post(DDP + "/match")
def match_file(body: MatchRequest, db: Session = Depends(get_db)):
    name = Path(unquote(body.fileName).replace("\\", "/")).name.casefold()
    digest = body.fileHash.lower()
    has_hash = bool(re.fullmatch(r"[a-f0-9]{32}", digest)) and digest != "0" * 32
    rows = media_rows()
    if body.fileSize:
        rows = rows.where(or_(VideoFile.size == body.fileSize, VideoFile.size.is_(None)))
    matches = []
    for file, show, ep in db.execute(rows):
        filenames = [Path(path.replace("\\", "/")) for path in (file.original_name, file.relative_path) if path]
        if not name or all(name not in (p.name.casefold(), p.stem.casefold()) for p in filenames):
            continue
        try:
            path, _ = _safe_path(file.relative_path)
            stat = path.stat()
            if body.fileSize and stat.st_size != body.fileSize:
                continue
            if has_hash and head_hash(path, stat.st_size, stat.st_mtime_ns) != digest:
                continue
        except (HTTPException, OSError):
            continue
        matches.append(item(file, show, ep))
    return {"success": True, "isMatched": len(matches) == 1, "matches": matches}


def titles(db, keyword):
    return db.scalars(select(Bangumi).where(or_(Bangumi.title.contains(keyword, autoescape=True),
                      Bangumi.title_original.contains(keyword, autoescape=True))).order_by(Bangumi.title).limit(60))


@router.get(DDP + "/search/anime")
def search_titles(keyword: str, db: Session = Depends(get_db)):
    return {"success": True, "animes": [{"animeId": SHOW_BASE + s.id, "animeTitle": s.title, "type": "tv"}
            for s in titles(db, keyword.strip()) if keyword.strip()]}


@router.get(DDP + "/search/episodes")
def search_episodes(anime: str = "", episode: str = "", db: Session = Depends(get_db)):
    results = []
    for show in titles(db, anime.strip()) if anime.strip() else ():
        matches = [item(*row) for row in db.execute(media_rows().where(Bangumi.id == show.id))
                   if not episode or (row[2] and row[2].number is not None and f"{row[2].number:g}" == episode)]
        if matches:
            results.append({"animeId": SHOW_BASE + show.id, "animeTitle": show.title, "episodes": matches})
    return {"success": True, "animes": results}


@router.get(DDP + "/bangumi/{anime_id}")
def show_detail(anime_id: int, db: Session = Depends(get_db)):
    show = db.get(Bangumi, anime_id - SHOW_BASE)
    if not show:
        raise HTTPException(404, "番剧不存在")
    episodes = [item(*row) for row in db.execute(media_rows().where(Bangumi.id == show.id)
                .order_by(Episode.number, VideoFile.id))]
    return {"success": True, "bangumi": {"animeId": SHOW_BASE + show.id, "animeTitle": show.title,
            "titles": [{"language": "zh-Hans", "title": show.title}], "summary": show.summary or "",
            "episodes": episodes, "totalEpisodes": len(episodes)}}


@router.get(DDP + "/comment/{file_id}")
def comments(file_id: int, db: Session = Depends(get_db)):
    data, report = preferred_track(file_id - FILE_BASE, db)
    result = []
    for fields, message, _ in xml_rows(data) if data else []:
        sender = fields[6] if len(fields) > 6 else ""
        result.append({"cid": len(result) + 1, "p": ",".join((fields[0], fields[1], fields[3], sender)), "m": message})
    return {"count": len(result), "comments": result, "source": report["source"], "success": True}


@router.get("/native/api/media/local/share/animes")
def app_catalog(request: Request, db: Session = Depends(get_db)):
    catalog = shared_animes(request, db)
    for show in catalog["items"]:
        show["animeId"] += SHOW_BASE
    return catalog


@router.get("/native/api/media/local/share/animes/{anime_id}")
def app_episodes(anime_id: int, request: Request, db: Session = Depends(get_db)):
    result = shared_episodes(anime_id - SHOW_BASE, db)
    for row in result["data"]["episodes"]:
        row.update(animeId=anime_id, episodeId=FILE_BASE + int(row["shareId"]),
                   streamPath=str(request.base_url).rstrip("/") + row["streamPath"])
    return result


def segment_name(identifier, title):
    name = re.sub(r"[\\/\x00-\x1f]", "_", title)
    return f"{identifier} - {name}"


def dav_property(multistatus, path, name, is_dir=False, size=None):
    def add(parent, tag):
        return ET.SubElement(parent, "{DAV:}" + tag)
    entry = add(multistatus, "response")
    add(entry, "href").text = quote(DAV + path, safe="/")
    status = add(entry, "propstat")
    prop = add(status, "prop")
    add(prop, "displayname").text = name
    kind = add(prop, "resourcetype")
    if is_dir:
        add(kind, "collection")
    elif size is not None:
        add(prop, "getcontentlength").text = str(size)
    add(status, "status").text = "HTTP/1.1 200 OK"


@router.api_route("/player-dav", methods=["OPTIONS", "PROPFIND", "GET", "HEAD"], include_in_schema=False)
@router.api_route("/player-dav/{path:path}", methods=["OPTIONS", "PROPFIND", "GET", "HEAD"], include_in_schema=False)
def dav(request: Request, path: str = "", db: Session = Depends(get_db)):
    if request.method == "OPTIONS":
        return Response(headers={"DAV": "1", "Allow": "OPTIONS, PROPFIND, GET, HEAD"})
    parts = path.strip("/").split("/") if path.strip("/") else []
    if len(parts) > 2:
        raise HTTPException(404)
    expand = request.headers.get("depth", "1") == "1"
    if request.method == "PROPFIND" and request.headers.get("depth", "1") not in ("0", "1"):
        raise HTTPException(403, "只支持 Depth 0 或 1")
    root = ET.Element("{DAV:}multistatus")
    if not parts:
        dav_property(root, "", "Mikannet", True)
        if expand and request.method == "PROPFIND":
            shows = db.execute(media_rows().with_only_columns(Bangumi.id, Bangumi.title).distinct().order_by(Bangumi.title))
            for identifier, title in shows:
                name = segment_name(identifier, title)
                dav_property(root, name + "/", name, True)
    else:
        prefix = re.match(r"^(\d{1,18}) - ", parts[0])
        show = db.get(Bangumi, int(prefix[1])) if prefix else None
        if not show or segment_name(show.id, show.title) != parts[0]:
            raise HTTPException(404)
        folder = parts[0] + "/"
        dav_property(root, folder, parts[0], True)
        rows = media_rows().where(Bangumi.id == show.id)
        if len(parts) == 2:
            prefix = re.match(r"^(\d{1,18}) - ", parts[1])
            if not prefix:
                raise HTTPException(404)
            rows = rows.where(VideoFile.id == int(prefix[1]))
            root.clear()
        if len(parts) == 2 or (expand and request.method == "PROPFIND"):
            for file, _, _ in db.execute(rows.order_by(Episode.number, VideoFile.id)):
                name = segment_name(file.id, Path(file.relative_path).name)
                sidecar = str(Path(name).with_suffix(".xml"))
                if len(parts) == 2:
                    if parts[1] not in (name, sidecar):
                        raise HTTPException(404)
                    if request.method != "PROPFIND":
                        if parts[1] == sidecar:
                            return preferred_xml(file.id, db)
                        local, _ = _safe_path(file.relative_path)
                        return FileResponse(local, filename=local.name, content_disposition_type="inline")
                for child, size in ((name, file.size), (sidecar, None)):
                    if len(parts) == 1 or child == parts[1]:
                        dav_property(root, folder + child, child, size=size)
            if len(parts) == 2 and not len(root):
                raise HTTPException(404)
    if request.method != "PROPFIND":
        raise HTTPException(405)
    return Response(ET.tostring(root, encoding="utf-8", xml_declaration=True),
                    status_code=207, media_type="application/xml", headers={"DAV": "1"})
