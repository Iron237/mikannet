from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.nipaplay import router
from app.config import settings
from app.database import Base, get_db
from app.models import Bangumi, Episode, Subscription, Torrent, VideoFile


def test_shared_library_resolves_saved_bare_and_unavailable_files(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "download_root_local", tmp_path)
    engine = create_engine(f"sqlite:///{tmp_path / 'catalog.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        show = Bangumi(title="番剧", poster_path="posters/番剧.jpg")
        db.add(show)
        db.flush()
        sub = Subscription(bangumi_id=show.id, mikan_subgroup_id="test", save_path="test")
        db.add(sub)
        db.flush()
        torrent = Torrent(subscription_id=sub.id, guid="test", title_raw="test", torrent_url="test")
        db.add(torrent)
        db.flush()
        for number in range(1, 5):
            episode = Episode(bangumi_id=show.id, number=number)
            db.add(episode)
            db.flush()
            name = f"番剧 #{number}.mkv"
            db.add(VideoFile(torrent_id=torrent.id, episode_id=episode.id, relative_path=name,
                             is_active=number != 4))
            if number != 3:
                (tmp_path / name).write_bytes(b"video")
            if number == 1:
                (tmp_path / name).with_suffix(".xml").write_text("<i/>")
        db.commit()

    def isolated_db():
        with Session(engine) as session:
            yield session

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = isolated_db
    with TestClient(app) as client:
        base = "/api/media/local/share/animes"
        catalog = client.get(base).json()["items"]
        assert len(catalog) == 1 and catalog[0]["animeId"] == 1
        assert catalog[0]["imageUrl"].startswith("http://testserver/data/posters/")
        episodes = client.get(base + "/1").json()["data"]["episodes"]
        assert [e["shareId"] for e in episodes] == ["1", "2"]
        assert episodes[0]["streamPath"].startswith("/api/media/local/share/episodes/1/")
        assert episodes[1]["streamPath"].endswith("%232.mkv")
        assert client.get(base + "/900").status_code == 404
