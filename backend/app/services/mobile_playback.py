"""Mobile playback of the original media with an on-demand ASS danmaku track."""
import asyncio
import math
import os
import shutil
import tempfile
import subprocess
from functools import lru_cache
from threading import BoundedSemaphore
from pathlib import Path
from unicodedata import east_asian_width
from urllib.parse import quote

import anyio
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from lxml.etree import XMLSyntaxError

from app.clients.episode_danmaku import LIMIT
from app.services.preferred_danmaku import PRIORITY
from app.services.episode_danmaku import video_duration, xml_rows


def playback_links(file_id: int, video: Path) -> dict:
    sidecar = video.with_suffix(".xml")
    saved = not sidecar.is_symlink() and sidecar.is_file()
    base = f"/api/files/{file_id}"
    return {
        "native_source_order": list(PRIORITY),
        "player_api_url": "/native",
        "player_webdav_url": "/player-dav/",
        "preferred_xml_url": f"{base}/danmaku/preferred.xml",
        "video_url": f"{base}/media/{quote(video.name, safe='')}",
        "danmaku_hls_url": f"{base}/danmaku/hls/index.m3u8" if saved else None,
        "danmaku_stream_url": f"{base}/danmaku/playback.mp4" if saved else None,
        "ass_url": f"{base}/danmaku/playback.ass" if saved else None,
        "xml_url": f"{base}/danmaku/playback.xml" if saved else None,
    }


_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Danmaku,{font_family},34,&H00FFFFFF,&H00FFFFFF,&H00101010,&H70000000,0,0,0,0,100,100,0,0,1,2,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _timestamp(seconds: float) -> str:
    minutes, ticks = divmod(round(seconds * 100), 6000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{ticks // 100:02}.{ticks % 100:02}"


def render_ass(video: Path, *, server_rendered: bool = False) -> str:
    path = video.with_suffix(".xml")
    if path.is_symlink() or not path.is_file():
        raise HTTPException(404, "没有可播放的同名 XML 弹幕")
    try:
        with path.open("rb") as stream:
            rows = xml_rows(stream.read(LIMIT + 1))
    except (OSError, ValueError, XMLSyntaxError) as exc:
        raise HTTPException(422, "弹幕 XML 无法读取、格式有误或超过大小限制") from exc

    events = []
    for fields, message, _ in rows:
        if len(fields) < 4 or not message.strip():
            continue
        try:
            at, mode, color = float(fields[0]), int(fields[1]), int(fields[3])
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(at) or not 0 <= at < 360000 or mode not in (1, 2, 3, 4, 5, 6):
            continue
        # Keep arbitrary comment text outside the ASS override language.
        message = " ".join(message.split())[:240].translate(str.maketrans({"\\": "＼", "{": "｛", "}": "｝"}))
        events.append((at, mode, color & 0xFFFFFF, message))

    # Fontconfig on minimal images cannot discover fontsdir fonts as CJK fallbacks.
    # Select the bundled face by family; external players use their own fonts.
    family = "Droid Sans Fallback" if server_rendered else "sans-serif"
    lines = [_HEADER.format(font_family=family)]
    # Scroll at a constant speed. A lane becomes free when the previous tail has entered.
    # Fixed rows and reverse scrolling have separate space to avoid crossing comments.
    pools = {1: [0.0] * 8, 4: [0.0] * 2, 5: [0.0] * 2, 6: [0.0] * 2}
    for at, mode, color, message in sorted(events, key=lambda event: event[0]):
        mode = 1 if mode <= 3 else mode
        lanes = pools[mode]
        lane = min(range(len(lanes)), key=lanes.__getitem__)
        if lanes[lane] > at:
            continue
        if mode in (4, 5):
            y = 600 - lane * 42 if mode == 4 else 10 + lane * 42
            position = rf"\an8\pos(640,{y})"
            duration = 4
            lanes[lane] = at + duration
        else:
            width = math.ceil(sum(1 if east_asian_width(c) in "WFA" else 0.65 for c in message) * 34) + 12
            start, end = (1280, -width) if mode == 1 else (-width, 1280)
            y = (100 if mode == 1 else 442) + lane * 42
            position = rf"\move({start},{y},{end},{y})"
            duration = (1280 + width) / 185
            lanes[lane] = at + (width + 14) / 185
        bgr = f"{color & 255:02X}{(color >> 8) & 255:02X}{color >> 16:02X}"
        tags = "{" + position + rf"\c&H{bgr}&" + "}"
        lines.append(f"Dialogue: 0,{_timestamp(at)},{_timestamp(at + duration)},Danmaku,,0,0,0,,{tags}{message}\n")
    return "".join(lines)


def _prepare_track(directory: str, track: str) -> None:
    subtitles = Path(directory) / "danmaku.ass"
    subtitles.write_text(track, encoding="utf-8")
    fonts = Path(directory) / "fonts"
    fonts.mkdir()
    fallback = Path(__file__).resolve().parents[1] / "assets/danmaku-font/DroidSansFallback.ttf"
    try:
        os.link(fallback, fonts / fallback.name)
    except OSError:
        shutil.copyfile(fallback, fonts / fallback.name)


def embedded_stream(video: Path, track: str):
    """Render timed ASS comments into a fragmented MP4 for mobile players needing a single URL."""
    executable = shutil.which("ffmpeg")
    if not executable:
        raise HTTPException(503, "服务器缺少 ffmpeg，可选择播放原片")

    async def chunks():
        with tempfile.TemporaryDirectory(prefix="mikannet-play-") as directory:
            _prepare_track(directory, track)
            proc = await asyncio.create_subprocess_exec(
                executable, "-nostdin", "-hide_banner", "-loglevel", "error",
                "-i", str(video), "-map", "0:v:0", "-map", "0:a:0?", "-sn",
                "-vf", "scale=w='min(1280,iw)':h=-2,ass=danmaku.ass:fontsdir=fonts",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-threads", "4",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
                "-movflags", "frag_keyframe+empty_moov+default_base_moof",
                "-force_key_frames", "expr:gte(t,n_forced*2)", "-f", "mp4", "pipe:1",
                cwd=directory, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                while chunk := await proc.stdout.read(128 * 1024):
                    yield chunk
            finally:
                with anyio.CancelScope(shield=True):
                    if proc.returncode is None:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                    await proc.communicate()

    return StreamingResponse(chunks(), media_type="video/mp4", headers={
        "Cache-Control": "no-store", "Accept-Ranges": "none", "X-Accel-Buffering": "no",
    })

# Each segment can be requested independently, including the first request after a seek.
_SEGMENT_SECONDS = 4
_ENCODERS = BoundedSemaphore(2)


def _timeline(video: Path):
    sidecar = video.with_suffix(".xml")
    if sidecar.is_symlink() or not sidecar.is_file():
        raise HTTPException(404, "本集没有可用弹幕")
    v, x = video.stat(), sidecar.stat()
    seconds = video_duration(video, v.st_size, v.st_mtime_ns)
    if not seconds or math.ceil(seconds / _SEGMENT_SECONDS) > 100000:
        raise HTTPException(422, "无法读取视频时长，请使用兼容播放")
    return seconds, (v.st_size, v.st_mtime_ns, x.st_size, x.st_mtime_ns)


def hls_playlist(video: Path) -> str:
    seconds, _ = _timeline(video)
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-PLAYLIST-TYPE:VOD",
             f"#EXT-X-TARGETDURATION:{_SEGMENT_SECONDS}", "#EXT-X-MEDIA-SEQUENCE:0"]
    for index in range(math.ceil(seconds / _SEGMENT_SECONDS)):
        length = min(_SEGMENT_SECONDS, seconds - index * _SEGMENT_SECONDS)
        lines.extend((f"#EXTINF:{length:.6f},", f"{index}.ts"))
    return "\n".join([*lines, "#EXT-X-ENDLIST", ""])


@lru_cache(maxsize=4)
def _segment_track(video, xml_size, xml_mtime):
    return render_ass(video, server_rendered=True)


@lru_cache(maxsize=12)
def _encode_segment(video, stamp, start, length):
    executable = shutil.which("ffmpeg")
    if not executable:
        raise HTTPException(503, "服务器缺少 ffmpeg")
    track = _segment_track(video, *stamp[2:])
    with tempfile.TemporaryDirectory(prefix="mikannet-segment-") as directory:
        _prepare_track(directory, track)
        # ASS uses the absolute episode clock, even when the decoder starts at a later keyframe.
        filters = ("scale=w='min(1280,iw)':h=-2,fps=60,"
                   f"setpts=PTS-STARTPTS+{start}/TB,ass=danmaku.ass:fontsdir=fonts,setpts=PTS-STARTPTS")
        command = [executable, "-nostdin", "-hide_banner", "-loglevel", "error", "-ss", str(start),
                   "-i", str(video), "-t", str(length), "-map", "0:v:0", "-map", "0:a:0?", "-sn",
                   "-vf", filters, "-filter_threads", "2", "-c:v", "libx264", "-preset", "ultrafast",
                   "-crf", "22", "-maxrate", "6M", "-bufsize", "6M", "-threads", "4",
                   "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-muxdelay", "0",
                   "-mpegts_flags", "+initial_discontinuity", "-output_ts_offset", str(start), "-f", "mpegts", "pipe:1"]
        try:
            result = subprocess.run(command, cwd=directory, capture_output=True, timeout=30, check=True)
        except (OSError, subprocess.SubprocessError) as exc:
            raise HTTPException(503, "弹幕分段编码失败，可使用原片或兼容播放") from exc
        if not result.stdout:
            raise HTTPException(422, "该时段没有可播放的视频")
        return result.stdout


def hls_segment(video: Path, index: int) -> bytes:
    seconds, stamp = _timeline(video)
    start = index * _SEGMENT_SECONDS
    if index < 0 or start >= seconds:
        raise HTTPException(404, "视频分段超出范围")
    if not _ENCODERS.acquire(timeout=6):
        raise HTTPException(503, "分段编码繁忙", headers={"Retry-After": "1"})
    try:
        return _encode_segment(video, stamp, start, min(_SEGMENT_SECONDS, seconds - start))
    finally:
        _ENCODERS.release()
