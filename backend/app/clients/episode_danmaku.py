"""Independent platform catalogs. Only fixed official endpoints are contacted."""
import json
from functools import lru_cache
from time import time

import httpx

from app.clients.http import make_client
from app.services.organize import explicit_season

BILI = "https://api.bilibili.com"
BAHA = "https://api.gamer.com.tw"
LIMIT = 12 * 1024 * 1024


class SourceError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def read(service, url, params=None, *, form=None):
    try:
        with make_client(service, timeout=8) as client:
            with client.stream("POST" if form else "GET", url, params=params, data=form,
                               follow_redirects=False) as response:
                if response.status_code in (401, 403, 412, 429, 451):
                    raise SourceError("restricted", f"平台限制访问（HTTP {response.status_code}）")
                response.raise_for_status()
                payload = bytearray()
                for chunk in response.iter_bytes(65536):
                    payload.extend(chunk)
                    if len(payload) > LIMIT:
                        raise SourceError("unavailable", "上游响应超过单集大小限制")
                return bytes(payload)
    except httpx.HTTPError as exc:
        raise SourceError("unavailable", "上游请求失败或超时") from exc


def api(service, path, **params):
    host = BILI if service == "bilibili" else BAHA
    data = json.loads(read(service, host + path, params))
    error = data.get("error")
    code = data.get("code", 0)
    if error or code:
        message = (error.get("message") if isinstance(error, dict) else error) or data.get("message") or "平台返回错误"
        restricted = code in {-403, -412, -352, -101} or any(w in str(message) for w in ("地區", "地区", "權限", "授权", "登入", "登录", "風控", "风控"))
        raise SourceError("restricted" if restricted else "unavailable", str(message)[:120])
    return data


def candidate(source, key, anime, label, number=None, seconds=None, page=None, shift=0):
    return {"source": source, "id": int(key), "anime": anime, "episode": str(label),
            "number": str(number) if number is not None else None,
            "season": explicit_season(anime),
            "duration": seconds, "url": page, "shift": shift}


@lru_cache(maxsize=24)
def bili_season(key, identifier, period):
    return api("bilibili", "/pgc/view/web/season", **{key: identifier})["result"]


def bili_catalog(title, numbers, direct=None):
    period = int(time()) // 600
    if direct:
        seasons = [bili_season("ep_id", direct, period)]
    else:
        results = api("bilibili", "/x/web-interface/search/type", search_type="media_bangumi",
                      keyword=title)["data"].get("result") or []
        seasons = [bili_season("season_id", sid, period)
                   for sid in list(dict.fromkeys(r["season_id"] for r in results if r.get("season_id")))[:4]]
    return [row for season in seasons for row in bili_episodes(season, numbers, direct)]


def bili_episodes(season, numbers, direct=None):
    out = []
    for ep in season.get("episodes", []):
        key, number = ep["id"], str(ep["title"])
        if (direct and key != direct) or (not direct and numbers and number not in numbers):
            continue
        out.append(candidate("bilibili", key, season["title"], f'{number} {ep.get("long_title") or ""}',
                             number, (ep.get("duration") or 0)/1000 or None,
                             f"https://www.bilibili.com/bangumi/play/ep{key}"))
    return out


def baha_catalog(title, numbers, direct=None):
    hits = [{"video_sn": direct}] if direct else api("bahamut", "/mobile_app/anime/v1/search.php", kw=title).get("anime", [])
    out = []
    for hit in hits[:4]:
        data = api("bahamut", "/anime/v1/video.php", videoSn=hit["video_sn"])["data"]
        anime, video = data["anime"], data["video"]
        for edition, episodes in anime["episodes"].items():
            for ep in episodes:
                key, number = int(ep["videoSn"]), str(ep["episode"])
                if (direct and key != direct) or (not direct and numbers and number not in numbers):
                    continue
                # API duration is in whole minutes and belongs only to the requested videoSn.
                minutes = video.get("duration") if key == video.get("videoSn") else None
                out.append(candidate("bahamut", key, hit.get("title") or anime["title"],
                                     f"第 {number} 集 · 版本 {edition}", number,
                                     float(minutes)*60 if minutes else None,
                                     f"https://ani.gamer.com.tw/animeVideo.php?sn={key}"))
                out[-1].update(edition=str(edition), acg_sn=anime.get("acgSn"))
    return out


@lru_cache(maxsize=8)
def platform_comments(source, identifier, period):
    if source == "bilibili":
        season = bili_season("ep_id", identifier, period)
        ep = next((ep for ep in season["episodes"] if ep["id"] == identifier), None)
        if not ep or not ep.get("cid"):
            raise SourceError("unavailable", "找不到该分集 cid")
        return read(source, f'https://comment.bilibili.com/{int(ep["cid"])}.xml')
    raw = json.loads(read("bahamut", "https://ani.gamer.com.tw/ajax/danmuGet.php", form={"sn": identifier}))
    if not isinstance(raw, list):
        raise SourceError("restricted", "巴哈未返回弹幕清单，请核对地区或登录权限")
    return raw
