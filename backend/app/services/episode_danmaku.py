"""Search and explicitly select comments for one local video."""
import math
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from time import time
from typing import Literal, get_args
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException
from lxml import etree as xml
from pydantic import BaseModel, Field, FiniteFloat, model_validator

from app.clients import dandanplay
from app.clients import episode_danmaku as platforms

Source = Literal["dandan_local", "dandan_combined", "bilibili", "bahamut", "local"]


class Pick(BaseModel):
    source: Source
    id: int = Field(ge=0, le=2**63-1)
    shift: FiniteFloat = Field(default=0, ge=-86400, le=86400)

    @model_validator(mode="after")
    def valid_id(self):
        if (self.source == "local") != (self.id == 0):
            raise ValueError("本地 XML 的 ID 为 0，网络分集使用正整数 ID")
        return self


class Selection(BaseModel):
    picks: list[Pick] = Field(min_length=1, max_length=5)

    @model_validator(mode="after")
    def validate_sources(self):
        sources = {p.source for p in self.picks}
        if len(sources) != len(self.picks):
            raise ValueError("每个平台限选一个版本")
        if "dandan_combined" in sources and len(sources - {"local"}) > 1:
            raise ValueError("综合版可能已包含其他网络来源，请单选综合版或改选站内版合并")
        return self


@lru_cache(maxsize=128)
def video_duration(path, size, mtime):
    try:
        r = subprocess.run(["ffprobe", "-protocol_whitelist", "file", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", str(path)], capture_output=True, timeout=5, check=True)
        seconds = float(r.stdout.strip())
        return seconds if math.isfinite(seconds) and seconds > 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def source_error(exc):
    if isinstance(exc, platforms.SourceError):
        return {"status": exc.status, "message": str(exc)}
    if isinstance(exc, HTTPException):
        status = "restricted" if "鉴权" in str(exc.detail) or exc.status_code in (401,403,429) else "unavailable"
        return {"status": "empty" if exc.status_code == 404 else status, "message": str(exc.detail)}
    return {"status": "unavailable", "message": "服务不可达或返回的数据格式异常"}


def dandan_catalog(path, name, title, numbers, fingerprint, is_preview=False):
    if not dandanplay.configured():
        raise platforms.SourceError("unconfigured", "弹弹play应用凭据未配置")
    choices = []
    if fingerprint:
        match = dandanplay.match(path, name)
        if not is_preview or match["exact"]:
            choices = match["choices"]
    if not choices and (numbers or not is_preview):
        for number in numbers or [""]:
            choices.extend(dandanplay.search(title, number))
    unique = {c["episode_id"]: c for c in choices}
    rows = []
    for choice in unique.values():
        label = choice["episode"]
        number = re.match(r"^(?:第\s*)?([CSO]?\d+(?:\.\d+)?)\s*(?:[话話集回]|\s|$)", label)
        rows.append(platforms.candidate("dandan_local", choice["episode_id"], choice["anime"], label,
                                       number[1] if number else None, shift=choice["shift"]))
    return rows


def search(video, original_name, title, numbers, season, reference, fingerprint, *, local_numbers=None,
           is_preview=False):
    stat = video.stat()
    direct = {}
    if reference:
        try:
            link = urlsplit(reference)
            if link.scheme == "https" and link.netloc == "www.bilibili.com":
                match = re.fullmatch(r"/bangumi/play/ep([1-9]\d{0,15})/?", link.path)
                if match:
                    direct["bilibili"] = int(match[1])
            if link.scheme == "https" and link.netloc == "ani.gamer.com.tw" and link.path == "/animeVideo.php":
                sn = parse_qs(link.query).get("sn", [])
                if len(sn) == 1 and re.fullmatch(r"[1-9]\d{0,15}", sn[0]):
                    direct["bahamut"] = int(sn[0])
        except ValueError:
            pass
        if not direct:
            raise HTTPException(422, "请填写 B 站 ep 分集页或动画疯 sn 分集页")
    with ThreadPoolExecutor(max_workers=4) as pool:
        duration = pool.submit(video_duration, video, stat.st_size, stat.st_mtime_ns)
        jobs, statuses, choices = {}, {}, []
        if not direct and (fingerprint or numbers or not is_preview):
            jobs["dandan_local"] = pool.submit(dandan_catalog, video, original_name, title, numbers, fingerprint, is_preview)
        elif not direct:
            statuses.update(dandan_local={"status": "manual"}, dandan_combined={"status": "manual"})
        for source, fn in (("bilibili", platforms.bili_catalog), ("bahamut", platforms.baha_catalog)):
            if source in direct or (not direct and (numbers or not is_preview)):
                jobs[source] = pool.submit(fn, title, numbers, direct.get(source))
            elif not direct:
                statuses[source] = {"status": "manual"}
        for source, job in jobs.items():
            try:
                rows = list({row["id"]: row for row in job.result()}.values())
                statuses[source] = {"status": "ok" if rows else "empty", "count": len(rows)}
                choices.extend(rows)
                if source == "dandan_local":
                    choices.extend({**row, "source": "dandan_combined"} for row in rows)
            except Exception as exc:
                statuses[source] = source_error(exc)
            if source == "dandan_local":
                statuses["dandan_combined"] = statuses[source]
        seconds = duration.result()
    sidecar = video.with_suffix(".xml")
    existing = sidecar.is_file() and not sidecar.is_symlink()
    blocked = sidecar.is_symlink() or (sidecar.exists() and not sidecar.is_file())
    statuses["local"] = ({"status": "unavailable", "message": "同名 XML 路径不是普通文件"}
                         if blocked else {"status": "ok" if existing else "empty"})
    if existing:
        choices.append(platforms.candidate("local", 0, video.name, sidecar.name, seconds=seconds))
    local_numbers = numbers if local_numbers is None else local_numbers
    target_numbers = {n.lstrip("0") for n in local_numbers} if not is_preview else set()
    for row in choices:
        warnings = []
        if is_preview and row["source"] != "local":
            warnings.append("preview_phase")
        if row["season"] is not None and season is not None and row["season"] != season:
            warnings.append("season_mismatch")
        if row["number"] and target_numbers and row["number"].lstrip("0") not in target_numbers:
            warnings.append("episode_mismatch")
        delta = row["duration"] - seconds if row["duration"] and seconds else None
        if delta is not None and abs(delta) > 15:
            warnings.append("duration_mismatch")
        row.update(warnings=warnings, duration_delta=round(delta, 3) if delta is not None else None)
    return {"target": {"season": season, "episode_numbers": local_numbers, "duration": seconds,
                       "phase": "preview" if is_preview else "regular"},
            "sources": statuses, "choices": choices, "existing": existing}


def xml_rows(data):
    if len(data) > platforms.LIMIT:
        raise ValueError("XML too large")
    root = xml.fromstring(data, xml.XMLParser(resolve_entities=False, load_dtd=False, no_network=True))
    if root.tag != "i" or root.getroottree().docinfo.doctype:
        raise ValueError("Invalid XML")
    return [(node.get("p", "").split(","), node.text or "", node.get("source")) for node in root.iterchildren("d")]


def rows_for(video, pick):
    if pick.source == "local":
        sidecar = video.with_suffix(".xml")
        if sidecar.is_symlink() or not sidecar.is_file():
            raise platforms.SourceError("unavailable", "同名 XML 不存在或不是普通文件")
        with sidecar.open("rb") as file:
            return xml_rows(file.read(platforms.LIMIT + 1))
    if pick.source.startswith("dandan_"):
        if not dandanplay.configured():
            raise platforms.SourceError("unconfigured", "弹弹play应用凭据未配置")
        data, _ = dandanplay.download(pick.id, 0, related=pick.source == "dandan_combined")
        return xml_rows(data)
    data = platforms.platform_comments(pick.source, pick.id, int(time()) // 600)
    if pick.source == "bilibili":
        return xml_rows(data)
    rows = []
    for item in data:
        try:
            mode = {0: 1, 1: 5, 2: 4}[int(item["position"])]
            color = int(item["color"].lstrip("#"), 16)
            rows.append(([str(float(item["time"])/10), str(mode), "25", str(color), "0", "0", "", "0"],
                         dandanplay._INVALID_XML.sub("", item["text"]), None))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return rows


def assemble(video, selection):
    entries, reports, prior = [], [], set()
    for pick in selection.picks:
        keys = set()
        valid = added = clipped = 0
        try:
            for fields, message, original_source in rows_for(video, pick):
                if len(fields) < 4 or not message.strip():
                    continue
                try:
                    at = float(fields[0]) + pick.shift
                    mode, color = int(fields[1]), int(fields[3])
                except ValueError:
                    continue
                if not math.isfinite(at):
                    continue
                valid += 1
                if at < 0:
                    clipped += 1
                    continue
                key = (round(at, 3), mode, color, message.strip())
                keys.add(key)
                if key in prior:
                    continue
                fields[0] = f"{at:.3f}"
                origin = original_source if pick.source == "local" and original_source in get_args(Source) else pick.source
                entries.append((at, ",".join(fields), message, origin))
                added += 1
            reports.append({"source": pick.source, "status": "ok" if valid else "empty",
                            "count": valid, "added": added, "clipped": clipped})
            prior.update(keys)
        except Exception as exc:
            reports.append({"source": pick.source, **source_error(exc)})
    entries.sort(key=lambda row: row[0])
    preview = entries if len(entries) <= 5 else [entries[i * (len(entries) - 1) // 4] for i in range(5)]
    return entries, {"sources": reports, "count": len(entries),
                     "sample": [{"time": at, "text": msg[:120]} for at, _, msg, _ in preview]}


def export(entries):
    root = xml.Element("i")
    for _, params, message, source in entries:
        xml.SubElement(root, "d", p=params, source=source).text = message
    return xml.tostring(root, encoding="UTF-8", xml_declaration=True)
