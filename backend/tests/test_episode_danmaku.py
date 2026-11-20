from types import SimpleNamespace
from xml.etree import ElementTree as ET

from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from app.api import files
from app.clients import dandanplay, episode_danmaku as platforms
from app.config import settings
from app.models import EpisodeType
from app.services import episode_danmaku as service


def choose(*sources):
    return service.Selection(picks=[service.Pick(source=s, id=i, shift=t) for s, i, t in sources])


@pytest.mark.parametrize("picks", [
    [("dandan_combined", 1, 0), ("bilibili", 2, 0)],
    [("bilibili", 1, 0), ("bilibili", 2, 0)],
    [("local", 7, 0)], [("bahamut", 0, 0)], [("local", 0, float("nan"))],
])
def test_selection_constraints(picks):
    with pytest.raises(ValidationError):
        choose(*picks)


def test_merge_timeline_duplicates_and_atomic_save(monkeypatch, tmp_path):
    video = tmp_path / "孤独摇滚！.mkv"
    video.touch()
    monkeypatch.setattr(settings, "download_root_local", tmp_path)
    monkeypatch.setattr(files, "_video_file", lambda *args: (None, video))
    def comments(source, *args):
        if source == "bahamut":
            return [{"time": 12, "position": 0, "color": "#ffffff", "text": "same"},
                    {"time": 24, "position": 1, "color": "#ffaa00", "text": "different<&"}]
        return b'<i><d p="1.2,1,25,16777215,0,0,u,1">same</d><d p="1.2,1,25,16777215,0,0,v,2">same</d><d p="0.1,1,25,2,0,0,v,3">early</d></i>'
    monkeypatch.setattr(platforms, "platform_comments", comments)
    picks = choose(("bilibili", 1, -0.2), ("bahamut", 2, -0.2))
    preview = files.preview_selection(1, picks, None)
    assert [r["added"] for r in preview["sources"]] == [2, 1]
    assert preview["sources"][0]["clipped"] == 1
    assert not video.with_suffix(".xml").exists()
    result = files.save_selection(1, picks, False, None)
    assert result["count"] == 3
    saved = video.with_suffix(".xml").read_bytes()
    nodes = ET.fromstring(saved).findall("d")
    assert [(r.get("p").split(",")[0], r.text) for r in nodes] == [
        ("1.000", "same"), ("1.000", "same"), ("2.200", "different<&")]
    assert nodes[-1].get("p").split(",")[1] == "5"
    assert [node.get("source") for node in nodes] == ["bilibili", "bilibili", "bahamut"]
    with pytest.raises(HTTPException) as exc:
        files.save_selection(1, picks, False, None)
    assert exc.value.status_code == 409
    local = choose(("local", 0, 1))
    browser_xml = files.save_selection(1, local, True, None).body
    assert b"2.000,1" in browser_xml and ET.fromstring(browser_xml).findall("d")[-1].get("source") == "bahamut"
    assert saved == video.with_suffix(".xml").read_bytes()


def test_combined_and_internal_use_distinct_caches(monkeypatch, tmp_path):
    monkeypatch.setattr(dandanplay, "configured", lambda: True)
    called = []
    def request(method, path, params):
        called.append(params["withRelated"])
        return {"comments": [{"p": "2,1,0,u", "m": params["withRelated"]}]}
    monkeypatch.setattr(dandanplay, "_request", request)
    dandanplay._download_xml.cache_clear()
    try:
        for source in ("dandan_local", "dandan_combined"):
            _, report = service.assemble(tmp_path / "video.mkv", choose((source, 12, 2)))
            assert report["sample"][0]["time"] == 4
        assert b"true" in dandanplay.download(12, 0)[0]
        assert called == ["false", "true"]
    finally:
        dandanplay._download_xml.cache_clear()


def test_cross_season_and_editions(monkeypatch, tmp_path):
    video = tmp_path / "葬送的芙莉莲 S02E01.mp4"
    video.touch()
    show = SimpleNamespace(ep_start=29, season_number=2, title="葬送的芙莉莲")
    file = SimpleNamespace(torrent=SimpleNamespace(is_preview=False, subscription=SimpleNamespace(bangumi=show, episode_offset=0)),
                           episode_id=1, original_name=None)
    monkeypatch.setattr(files, "_video_file", lambda *args: (file, video))
    monkeypatch.setattr(dandanplay, "configured", lambda: False)
    monkeypatch.setattr(service, "video_duration", lambda *args: 1450)
    def api(source, path, **args):
        if source == "bilibili":
            raise platforms.SourceError("restricted", "HTTP 412")
        if "search" in path:
            return {"anime": [{"title": "葬送的芙莉蓮 第二季", "video_sn": 20}]}
        return {"data": {"anime": {"title": "葬送的芙莉蓮 第二季", "episodes": {
            "0": [{"videoSn": 20, "episode": "29"}], "3": [{"videoSn": 30, "episode": "1"}]}},
            "video": {"videoSn": 20, "duration": 25}}}
    monkeypatch.setattr(platforms, "api", api)
    db = SimpleNamespace(get=lambda *args: SimpleNamespace(number=29, type=EpisodeType.REGULAR))
    result = files.danmaku_sources(1, "", "", "", db)
    assert result["target"] == {"season": 2, "episode_numbers": ["1", "29"], "duration": 1450, "phase": "regular"}
    assert result["sources"]["bilibili"]["status"] == "restricted"
    assert result["sources"]["dandan_combined"]["status"] == "unconfigured"
    assert [(c["id"], c["season"], c["number"], c["duration"]) for c in result["choices"]] == [
        (20, 2, "29", 1500), (30, 2, "1", None)]
    result = files.danmaku_sources(1, "", "", "https://ani.gamer.com.tw/animeVideo.php?sn=30", db)
    assert [c["id"] for c in result["choices"]] == [30]
    db.get = lambda *args: SimpleNamespace(number=30, type=EpisodeType.REGULAR)
    result = files.danmaku_sources(1, "", "29", "https://ani.gamer.com.tw/animeVideo.php?sn=20", db)
    assert result["target"]["episode_numbers"] == ["2", "30"]
    candidate = result["choices"][0]
    assert candidate["warnings"] == ["episode_mismatch", "duration_mismatch"] and candidate["duration_delta"] == 50
    with pytest.raises(HTTPException) as exc:
        files.danmaku_sources(1, "", "", "https://unrelated.example/play/ep1", db)
    assert exc.value.status_code == 422


def test_preview_clip_does_not_infer_tv_episode_or_write_sidecar(monkeypatch, tmp_path):
    video = tmp_path / "preview-07.mp4"
    video.touch()
    show = SimpleNamespace(ep_start=1, season_number=1, title="番剧")
    file = SimpleNamespace(torrent=SimpleNamespace(is_preview=True, subscription=SimpleNamespace(bangumi=show, episode_offset=0)),
                           episode_id=1, original_name=None)
    monkeypatch.setattr(settings, "download_root_local", tmp_path)
    monkeypatch.setattr(settings, "danmaku_auto_download", True)
    monkeypatch.setattr(files, "_video_file", lambda *args: (file, video))
    monkeypatch.setattr(dandanplay, "configured", lambda: True)
    monkeypatch.setattr(service, "video_duration", lambda *args: 480)
    monkeypatch.setattr(dandanplay, "match", lambda *args: {"exact": False, "choices": [{"episode_id": 7}]})
    monkeypatch.setattr(dandanplay, "search", lambda *args: pytest.fail("不得使用先行集号自动检索"))
    called = []

    def catalog(title, numbers, direct):
        called.append(numbers)
        return [platforms.candidate("bilibili", 42, title, "第4话", "4", seconds=1440)]

    monkeypatch.setattr(platforms, "bili_catalog", catalog)
    monkeypatch.setattr(platforms, "baha_catalog", lambda *args: [])
    db = SimpleNamespace(get=lambda *args: SimpleNamespace(number=7, type=EpisodeType.REGULAR))
    initial = files.danmaku_sources(1, "", "", "", db)
    assert initial["target"]["phase"] == "preview"
    assert initial["target"]["episode_numbers"] == ["7"]
    assert not initial["choices"] and not called
    assert initial["sources"]["bilibili"]["status"] == "manual"
    assert files.auto_danmaku(1, db) == {"status": "needs_selection", "phase": "preview"}
    assert not video.with_suffix(".xml").exists()
    explicit = files.danmaku_sources(1, "", "", "https://www.bilibili.com/bangumi/play/ep42", db)
    assert explicit["choices"][0]["warnings"] == ["preview_phase", "duration_mismatch"]


def test_failed_source_never_silently_saves_partial(monkeypatch, tmp_path):
    video = tmp_path / "video.mkv"
    video.touch()
    monkeypatch.setattr(files, "_video_file", lambda *args: (None, video))
    def fetch(source, *args):
        if source == "bahamut":
            raise platforms.SourceError("restricted", "地区受限")
        return b'<i><d p="1,1,25,0">sample</d></i>'
    monkeypatch.setattr(platforms, "platform_comments", fetch)
    picks = choose(("bilibili", 1, 0), ("bahamut", 2, 0))
    report = files.preview_selection(1, picks, None)
    assert report["count"] == 1 and report["sources"][1]["status"] == "restricted"
    for browser in (False, True):
        with pytest.raises(HTTPException) as exc:
            files.save_selection(1, picks, browser, None)
        assert exc.value.status_code == 409
    assert not video.with_suffix(".xml").exists()


def test_inventory_cursor_and_unavailable(monkeypatch, tmp_path):
    rows = [SimpleNamespace(id=i, relative_path=f"{i}.mkv") for i in range(1, 5)]
    monkeypatch.setattr(settings, "download_root_local", tmp_path)
    for name in ("1.mkv", "2.mkv", "2.xml"):
        (tmp_path / name).touch()
    class DB:
        def scalars(self, query):
            return SimpleNamespace(all=lambda: rows[:3])
        def get(self, model, identifier):
            return rows[identifier - 1]
    assert files.danmaku_inventory(1, 0, 2, DB()) == {
        "items": [{"file_id": 1, "name": "1.mkv", "status": "missing"},
                  {"file_id": 2, "name": "2.mkv", "status": "existing"}], "next_after_id": 2}
    assert files.danmaku_inventory(1, 0, 3, DB())["items"][-1]["status"] == "unavailable"


def test_bili_direct_ep_preserves_edition_and_comment_cid(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "video_duration", lambda *args: 1415)
    def api(source, path, **params):
        assert source == "bilibili" and params == {"ep_id": 693247}
        return {"result": {"title": "孤独摇滚！", "episodes": [
            {"id": 693247, "cid": 875212290, "title": "1", "long_title": "孤独的转机", "duration": 1415000},
            {"id": 693248, "cid": 10, "title": "2"}]}}
    def read(source, url):
        assert source == "bilibili" and url == "https://comment.bilibili.com/875212290.xml"
        return b'<i><d p="1413.726,1,25,0,0,0,0,0">sample</d></i>'
    monkeypatch.setattr(platforms, "api", api)
    monkeypatch.setattr(platforms, "read", read)
    video = tmp_path / "test.mkv"
    video.touch()
    platforms.bili_season.cache_clear()
    platforms.platform_comments.cache_clear()
    try:
        link = "https://www.bilibili.com/bangumi/play/ep693247"
        result = service.search(video, None, "", ["1"], 1, link + "?from=search", False)
        candidate, = result["choices"]
        assert candidate["url"] == link and candidate["warnings"] == [] and candidate["duration_delta"] == 0
        entries, report = service.assemble(video, choose(("bilibili", candidate["id"], 0)))
        assert report["sample"] == [{"time": 1413.726, "text": "sample"}]
        assert ET.fromstring(service.export(entries)).find("d").get("source") == "bilibili"
    finally:
        platforms.bili_season.cache_clear()
        platforms.platform_comments.cache_clear()
