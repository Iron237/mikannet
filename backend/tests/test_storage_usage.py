import os
import threading
import time

from app.config import settings
from app.services import storage_usage as usage


def test_video_sizes_count_versions_and_hardlinks_once(tmp_path):
    season = tmp_path / "Season 1"
    season.mkdir()
    first = season / "第 1 话.MKV"
    first.write_bytes(b"123")
    os.link(first, tmp_path / "alias.mkv")
    (season / "第 1 话 BD.mp4").write_bytes(b"12345")
    (season / "特典.m4v").write_bytes(b"6")
    (season / "字幕.ass").write_bytes(b"subtitle")
    (season / "未完成.mkv.part").write_bytes(b"partial")
    assert usage._measure(tmp_path, tmp_path.stat().st_dev) == {
        "status": "ready", "errors": 0, "video_count": 3, "video_bytes": 9}


def test_unreadable_subdirectory_is_partial(tmp_path, monkeypatch):
    denied = tmp_path / "unreadable"
    denied.mkdir()
    real_scandir = os.scandir

    def scandir(path):
        if path == denied:
            raise PermissionError
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir)
    assert usage._measure(tmp_path, tmp_path.stat().st_dev)["status"] == "partial"


def test_concurrent_reads_share_one_scan_and_recheck_volume(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "download_root_local", tmp_path)
    key = (tmp_path, "local", None, tmp_path.stat().st_dev, tmp_path.stat().st_ino)
    monkeypatch.setattr(usage, "_volume_key", lambda root, mode: key)
    started, release = threading.Event(), threading.Event()
    calls = []

    def measure(root, device):
        calls.append(root)
        started.set()
        assert release.wait(5)
        return {"status": "ready", "video_bytes": 0, "video_count": 0, "errors": 0}

    monkeypatch.setattr(usage, "_measure", measure)
    assert usage.storage_usage()["status"] == "scanning"
    assert started.wait(5)
    assert usage.storage_usage()["status"] == "scanning"
    release.set()
    for _ in range(100):
        result = usage.storage_usage()
        if result["status"] == "ready":
            break
        time.sleep(0.01)
    assert result["video_bytes"] == 0 and result["measured_at"] > 0
    assert calls == [tmp_path]

    def offline(root, mode):
        raise OSError
    monkeypatch.setattr(usage, "_volume_key", offline)
    assert usage.storage_usage() == {"status": "unavailable"}
