from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import files
from app.config import settings


def test_external_player_resources(tmp_path, monkeypatch):
    video = tmp_path / "第 1 集 #1&2%.mkv"
    video.write_bytes(b"video file")
    monkeypatch.setattr(settings, "download_root_local", tmp_path)
    monkeypatch.setattr(files, "_video_file", lambda *args: (None, video))
    app = FastAPI()
    app.include_router(files.router)
    app.dependency_overrides[files.get_db] = lambda: None
    client = TestClient(app)
    info = "/api/files/1/mobile-playback"
    first = client.get(info).json()
    assert first["ass_url"] is first["xml_url"] is None
    assert client.get("/api/files/1/danmaku/playback.ass").status_code == 404
    assert client.get("/api/files/1/media/other.mkv").status_code == 404
    stream = client.get(first["video_url"], headers={"Range": "bytes=2-4"})
    assert (stream.status_code, stream.content) == (206, b"deo")

    sample = r'<i><d p="2.35,1,25,16711680">{\pos(1,2)}你好</d><d p="4,5,25,255">顶部</d><d p="4,4,25,1">底部</d><d p="6,6,25,0">逆向</d><d p="NaN,1,25,0">bad</d></i>'
    xml = video.with_suffix(".xml")
    xml.write_bytes(sample.encode())
    links = client.get(info).json()
    assert client.get(links["xml_url"]).content == sample.encode()
    track = client.get(links["ass_url"]).text
    assert track.count("Dialogue:") == 4
    assert r"0:00:02.35" in track and r"\move(1280,100," in track
    assert r"\c&H0000FF&}｛＼pos(1,2)｝你好" in track
    assert r"\pos(640,10)" in track and r"\pos(640,600)" in track
    assert set(tmp_path.iterdir()) == {video, xml}
    xml.write_text('<!DOCTYPE i><i/>', 'utf-8')
    assert client.get(links["ass_url"]).status_code == 422
