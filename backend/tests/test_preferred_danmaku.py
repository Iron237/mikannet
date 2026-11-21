from hashlib import md5
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api import files, native_player, nipaplay
from app.clients import episode_danmaku as platforms
from app.config import settings
from app.database import Base, get_db
from app.models import Bangumi, Episode, Subscription, Torrent, VideoFile
from app.services import preferred_danmaku as preferred


@pytest.fixture
def source_fixture(tmp_path, monkeypatch):
    video = tmp_path / "测试 #1.mp4"
    video.write_bytes(b"original test video")
    target = preferred.Target("测试", "", None, "", 1, ("1",), False)
    calls = []
    def catalog(source, title, numbers):
        return [platforms.candidate(source, 10, title, "1", "1", 60)]
    monkeypatch.setattr(platforms, "bili_catalog", lambda *a: catalog("bilibili", *a))
    monkeypatch.setattr(platforms, "baha_catalog", lambda *a: catalog("bahamut", *a))
    monkeypatch.setattr(preferred.tracks, "video_duration", lambda *a: 60)
    monkeypatch.setattr(preferred.dandanplay, "configured", lambda: False)
    monkeypatch.setattr(settings, "download_root_local", tmp_path)
    def contents(source, key, period):
        calls.append(source)
        return (b'<i><d p="1,1,25,16777215">B</d></i>' if source == "bilibili" else
                [{"time": 20, "position": 0, "color": "#ffffff", "text": "H"}])
    monkeypatch.setattr(platforms, "platform_comments", contents)
    return video, target, calls


def test_native_priority_keeps_sidecar_and_stops_after_first_success(source_fixture):
    video, target, calls = source_fixture
    old = b'<i><d p="1,1,25,255">old</d></i>'
    video.with_suffix(".xml").write_bytes(old)
    data, report = preferred.resolve(video, target)
    assert calls == ["bilibili"] and report["source"] == "bilibili" and b">B<" in data
    assert video.with_suffix(".xml").read_bytes() == old


@pytest.mark.parametrize("reason", ["empty", "restricted", "wrong_title", "ambiguous", "offset"])
def test_fallback_reads_bahamut_only_after_unusable_bilibili(source_fixture, monkeypatch, reason):
    video, target, _ = source_fixture
    if reason in ("empty", "restricted"):
        original = platforms.platform_comments
        def contents(source, *args):
            if source != "bilibili":
                return original(source, *args)
            if reason == "restricted":
                raise platforms.SourceError("restricted", "403")
            return b"<i/>"
        monkeypatch.setattr(platforms, "platform_comments", contents)
    else:
        rows = [platforms.candidate("bilibili", 1, "other" if reason == "wrong_title" else target.title,
                                    "1", "1", 92 if reason == "offset" else 60)]
        if reason == "ambiguous":
            rows.append(dict(rows[0], id=2))
        monkeypatch.setattr(platforms, "bili_catalog", lambda *_: rows)
    data, report = preferred.resolve(video, target)
    assert report["source"] == "bahamut" and report["count"] == 1
    assert report["attempts"]["bilibili"]["status"] != "ok" and b">H<" in data


def test_real_client_protocols_share_original_and_native_xml(source_fixture, tmp_path):
    video, target, _ = source_fixture
    engine = create_engine(f"sqlite:///{tmp_path / 'data.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        show = Bangumi(title=target.title)
        db.add(show); db.flush()
        episode = Episode(bangumi_id=show.id, number=1)
        sub = Subscription(bangumi_id=show.id, mikan_subgroup_id="test", save_path="test")
        db.add_all([episode, sub]); db.flush()
        torrent = Torrent(subscription_id=sub.id, guid="g", title_raw="t", torrent_url="url")
        db.add(torrent); db.flush()
        db.add(VideoFile(torrent_id=torrent.id, episode_id=episode.id, relative_path=video.name))
        db.commit()
    app = FastAPI()
    app.include_router(files.router)
    app.include_router(nipaplay.router)
    app.include_router(native_player.router)
    def session():
        with Session(engine) as db:
            yield db
    app.dependency_overrides[get_db] = session
    with TestClient(app) as client:
        base = "/native/api"
        catalog = client.get(base + "/media/local/share/animes").json()["items"]
        show_id = catalog[0]["animeId"]
        e = client.get(f"{base}/media/local/share/animes/{show_id}").json()["data"]["episodes"][0]
        args = {"fileName":video.name,"fileHash":md5(video.read_bytes()).hexdigest(),"fileSize":video.stat().st_size}
        match = client.post(base + "/v2/match", json=args).json()
        assert match["isMatched"] and match["matches"][0]["episodeId"] == e["episodeId"]
        assert not client.post(base + "/v2/match", json=dict(args, fileHash="a"*32)).json()["isMatched"]
        assert client.head(e["streamPath"]).headers["content-length"] == str(video.stat().st_size)
        assert client.get(e["streamPath"], headers={"Range":"bytes=1-2"}).content == b"ri"
        assert client.get(f"{base}/v2/bangumi/{show_id}").json()["bangumi"]["episodes"][0]["episodeId"] == e["episodeId"]
        track = client.get(f"{base}/v2/comment/{e['episodeId']}").json()
        assert track["source"] == "bilibili" and track["comments"][0]["p"] == "1.000,1,16777215,"
        root = client.request("PROPFIND", "/player-dav/", headers={"Depth":"1"})
        assert root.status_code == 207 and quote("1 - 测试") in root.text
        folder = "/player-dav/" + quote("1 - 测试") + "/"
        listed = client.request("PROPFIND", folder, headers={"Depth":"1"})
        xml = quote("1 - " + video.with_suffix(".xml").name)
        assert listed.status_code == 207 and xml in listed.text
        assert client.get(folder + xml).headers["x-danmaku-source"] == "bilibili"
        assert client.get(folder + quote("1 - " + video.name), headers={"Range":"bytes=0-2"}).content == b"ori"
        assert client.get(folder + "99%20-%20bad.xml").status_code == 404
        assert client.request("DELETE", folder).status_code == 405
    assert not video.with_suffix(".xml").exists()
