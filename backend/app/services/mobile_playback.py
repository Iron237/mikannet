"""Mobile playback of the original media with an on-demand ASS danmaku track."""
import asyncio
import math
import os
import shutil
import tempfile
from pathlib import Path
from unicodedata import east_asian_width
from urllib.parse import quote

import anyio
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from lxml.etree import XMLSyntaxError

from app.clients.episode_danmaku import LIMIT
from app.services.episode_danmaku import xml_rows


def playback_links(file_id: int, video: Path) -> dict:
    sidecar = video.with_suffix(".xml")
    saved = not sidecar.is_symlink() and sidecar.is_file()
    base = f"/api/files/{file_id}"
    return {
        "video_url": f"{base}/media/{quote(video.name, safe='')}",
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

def embedded_stream(video: Path, track: str):
    """Render timed ASS comments into a fragmented MP4 for mobile players needing a single URL."""
    executable = shutil.which("ffmpeg")
    if not executable:
        raise HTTPException(503, "服务器缺少 ffmpeg，可选择播放原片")

    async def chunks():
        with tempfile.TemporaryDirectory(prefix="mikannet-play-") as directory:
            subtitles = Path(directory) / "danmaku.ass"
            subtitles.write_text(track, encoding="utf-8")
            fonts = Path(directory) / "fonts"
            fonts.mkdir()
            fallback = Path(__file__).resolve().parents[1] / "assets/danmaku-font/DroidSansFallback.ttf"
            try:
                os.link(fallback, fonts / fallback.name)
            except OSError:
                shutil.copyfile(fallback, fonts / fallback.name)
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
