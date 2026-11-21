"""Measure video files on the configured download volume without reading their contents."""
import os
from pathlib import Path
import stat
import sys
import threading
import time

from app.config import settings
from app.services.media_probe import is_video


def _volume_key(root, mode):
    # Pin the directory while reading the mount identity. An unmount
    # between two path lookups must never surface the container's fallback volume.
    if sys.platform == "linux":
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            info = Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines()
            mount_id = next((line.split()[1] for line in info if line.startswith("mnt_id:")), None)
            with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as mounts:
                row = next((line for line in mounts if line.split(" ", 1)[0] == mount_id), None)
            if not row:
                raise OSError("无法识别下载目录所在卷")
            fs = row.split(" - ", 1)[1].split()[0]
            allowed = {"smb": {"cifs", "smb3"}, "nfs": {"nfs", "nfs4"}}
            if mode in allowed and fs not in allowed[mode]:
                raise OSError("网络卷未挂载")
            if Path("/.dockerenv").exists() and row.split()[4] == "/":
                raise OSError("下载目录尚未挂载独立存储")
            st = os.fstat(fd)
        finally:
            os.close(fd)
    else:
        st = root.stat()
        if not stat.S_ISDIR(st.st_mode):
            raise NotADirectoryError(root)
        mount_id = None
    return root, mode, mount_id, st.st_dev, st.st_ino


def _measure(root, device):
    """Count logical lengths once per identifiable file; never read media contents."""
    totals = dict(video_count=0, video_bytes=0, errors=0)
    pending = [root]
    hardlinks = set()
    visited_dirs = set()
    while pending:
        directory = pending.pop()
        try:
            directory_stat = directory.stat(follow_symlinks=False)
            if not stat.S_ISDIR(directory_stat.st_mode) or directory_stat.st_dev != device:
                continue
            if directory_stat.st_ino:
                if directory_stat.st_ino in visited_dirs:
                    continue
                visited_dirs.add(directory_stat.st_ino)
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if not entry.is_dir(follow_symlinks=False) and not (
                                is_video(entry.name) or entry.name.lower().endswith(".m4v")):
                            continue
                        st = (os.stat(entry.path, follow_symlinks=False) if os.name == "nt"
                              else entry.stat(follow_symlinks=False))
                    except OSError:
                        totals["errors"] += 1
                        continue
                    if st.st_dev != device or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        pending.append(Path(entry.path))
                    elif stat.S_ISREG(st.st_mode):
                        linked = st.st_nlink > 1 and st.st_ino != 0
                        if linked and st.st_ino in hardlinks:
                            continue
                        if linked:
                            hardlinks.add(st.st_ino)
                        totals["video_count"] += 1
                        totals["video_bytes"] += st.st_size
        except OSError:
            if directory == root:
                raise
            totals["errors"] += 1
    return dict(status="partial" if totals["errors"] else "ready", **totals)


_lock = threading.Lock()
_running = False
_cached_key = None
_cached = None
_expires = 0.0


def _collect(key):
    global _cached_key, _cached, _expires, _running
    root, mode, _, device, _ = key
    result = {"status": "unavailable"}
    try:
        measured = _measure(root, device)
        if _volume_key(root, mode) != key:
            raise OSError("存储卷已切换")
        result = measured
    except OSError:
        pass
    finally:
        with _lock:
            _cached_key = key
            _cached = dict(result, measured_at=int(time.time()))
            _expires = time.monotonic() + (300 if result["status"] == "ready" else 30)
            _running = False


def storage_usage():
    global _running
    mode = settings.storage_mode or "compose"
    try:
        key = _volume_key(settings.download_root_local.resolve(strict=True), mode)
    except OSError:
        return {"status": "unavailable"}
    with _lock:
        if key == _cached_key and time.monotonic() < _expires:
            directory = _cached
        else:
            directory = {"status": "scanning"}
            if not _running:
                _running = True
                threading.Thread(target=_collect, args=(key,), name="storage-usage", daemon=True).start()
    return directory
