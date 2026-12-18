from datetime import datetime, timedelta, timezone
from threading import Event

import pytest
from fastapi import BackgroundTasks, HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api import journal, subscriptions
from app.api.removal import BatchDelete, TaskBatch
from app.clients.downloader import Downloader
from app.database import Base
from app.models import AiringStatus, Bangumi, Episode, Subscription, Torrent, VideoFile
from app.services import cadence, rss_engine


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def add(db, group="1", show=None):
    b = show or Bangumi(title="Test", year=2024, eps_total=2, ep_start=13)
    s = Subscription(bangumi=b, mikan_subgroup_id=group, save_path="test",
                     created_at=datetime(2023, 12, 31, 16))
    db.add(s)
    db.flush()
    return s


def test_annual_local_year_unique_and_private_ratings(db):
    s = add(db)
    b = s.bangumi
    b.air_date = "2024-04-01"
    add(db, "2", b)
    add(db, "auto")
    other = add(db, "local").bangumi
    journal.save_record(other.id, journal.Record(status="看完", finished_at="2024-03-12",
                        user_score=9, genres=["音乐", "音乐"]), db)
    assert other.score is None
    assert journal.annual(2023, db)["subscribed"] == 0
    r = journal.annual(2024, db)
    assert r["subscribed"] == r["new"] == r["finished"] == 1
    assert [i["air_date"] for i in r["items"] if i["subscribed"]] == ["2024-04-01"]
    assert r["quarters"] == [1, 0, 0, 0]
    assert r["favorites"]["genres"] == [("音乐", 1)]
    assert len(r["items"]) == r["library_new"] == 3
    assert r["library_quarters"] == [0, 1, 0, 0]
    journal.nominate(2024, journal.Ballot(picks={"最佳原创": b.id}), db)
    assert journal.annual(2024, db)["picks"] == {"最佳原创": b.id}
    with pytest.raises(HTTPException):
        journal.nominate(2024, journal.Ballot(picks={"最佳原创": 9999}), db)
    with pytest.raises(ValidationError):
        journal.Record(user_score=11)
    with pytest.raises(HTTPException):
        journal.save_record(b.id, journal.Record(status="看完", finished_at="2999-01-01"), db)


def test_indexed_coverage_and_manual_override(db):
    sub = add(db)
    b = sub.bangumi
    sub.last_checked_at = datetime.now(timezone.utc)
    assert cadence.due(sub, {})
    b.airing_status = AiringStatus.FINISHED
    assert not cadence.due(sub, {})
    sub.last_checked_at -= timedelta(days=2)
    assert cadence.due(sub, {})
    for n in (13, 14):
        t = Torrent(subscription_id=sub.id, guid=str(n), title_raw="x", torrent_url="x", is_preview=n == 14)
        e = Episode(bangumi_id=b.id, number=n)
        db.add_all([t, e])
        db.flush()
        vf = VideoFile(episode_id=e.id, torrent_id=t.id, relative_path="x", source="BD")
        db.add(vf)
    assert cadence.due(sub, cadence.coverage(db, [b]))
    t.is_preview = False
    assert cadence.cadence(sub, cadence.coverage(db, [b]))[1] == 30
    vf.source = "Web"
    assert cadence.cadence(sub, cadence.coverage(db, [b]))[1] == 7
    sub.poll_mode = "normal"
    assert cadence.due(sub, cadence.coverage(db, [b]))
    sub.poll_mode = "sleep"
    assert not cadence.due(sub, {})
    assert rss_engine.safe_poll(db, sub, items=[])["seen"] == 0


def test_fast_feed_commits_before_slow_feed_finishes(db, monkeypatch):
    slow = add(db, "slow")
    fast = add(db, "fast")
    sleeping = add(db, "sleep")
    sleeping.poll_mode = "sleep"
    db.commit()
    committed = Event()
    original = db.commit

    def commit():
        original()
        if fast.last_checked_at:
            committed.set()

    def fetch(bid, gid):
        if gid == "slow" and not committed.wait(3):
            raise RuntimeError("slow feed blocked fast one")
        return []

    monkeypatch.setattr(db, "commit", commit)
    monkeypatch.setattr(rss_engine.mikan_client, "fetch_rss", fetch)
    result = rss_engine.poll_all(db)
    assert [r["subscription"] for r in result] == [fast.id, slow.id]
    assert all(r["seen"] == 0 for r in result)
    assert sleeping.last_checked_at is None
    assert len(rss_engine.poll_all(db, force=True)) == 3
    assert sleeping.last_checked_at is not None


@pytest.mark.parametrize("model", [TaskBatch, BatchDelete])
def test_strict_deletion(model):
    data = {"ids": [1]}
    if model is TaskBatch:
        data["action"] = "delete"
    with pytest.raises(ValidationError):
        model(**data, delete_files="false")
    assert model(**data).delete_files is False


def test_failed_downloader_keeps_records_and_batch_continues(db, monkeypatch):
    bad = add(db)
    good = add(db, "ok")
    db.add(Torrent(subscription_id=bad.id, title_raw="x", torrent_url="x", guid="x", info_hash="a"))
    db.commit()
    calls = []

    class Backend:
        def delete(self, info_hash, delete_files):
            calls.append((info_hash, delete_files))

        def has_task(self, info_hash):
            return True

    monkeypatch.setattr(Downloader, "_backend", property(lambda self: Backend()))
    result = subscriptions.batch_delete(BatchDelete(ids=[bad.id, good.id]), db)
    assert result == {"done": [good.id], "failed": [bad.id]}
    assert db.get(Subscription, bad.id).torrents[0].info_hash == "a"
    assert calls == [("a", False)] * 3


def test_summary_search_and_sleep(db):
    s = add(db)
    s.pinned_guids = ["full-only"]
    add(db, "local")
    bg = BackgroundTasks()
    subscriptions.update_subscription(s.id, {"poll_mode": "sleep"}, bg, db)
    assert not bg.tasks
    page = subscriptions.subscription_page(q="test", size=1, state="sleep", db=db)
    assert page["total"] == 1 and "pinned_guids" not in page["items"][0]
    assert subscriptions.subscription_detail(s.id, db).pinned_guids == ["full-only"]
    assert subscriptions.subscription_page(q="%", db=db)["total"] == 0
    s.last_poll_summary = {"failed": 1}
    assert subscriptions.subscription_page(state="attention", db=db)["total"] == 1


def test_scheduled_scans_respect_sleep_and_multiple_sources(db):
    from app.services.auto_best import _scan_days

    first = add(db)
    b = first.bangumi
    first.poll_mode = "sleep"
    assert _scan_days(b, {}) is None
    second = add(db, "2", b)
    b.airing_status = AiringStatus.FINISHED
    assert _scan_days(b, {}) == 1
    second.poll_mode = "normal"
    assert _scan_days(b, {}) == 0
    second.enabled = False
    assert _scan_days(b, {}) is None


def test_local_deletion_stays_inside_root(tmp_path, monkeypatch):
    from app.api.removal import remove_local
    from app.config import settings

    root = tmp_path / "media"
    root.mkdir()
    outside = tmp_path / "keep"
    outside.write_text("keep")
    monkeypatch.setattr(settings, "download_root_local", root)
    with pytest.raises(HTTPException):
        remove_local("../keep")
    assert outside.exists()


def test_library_includes_imports_and_uses_same_period_for_nominations(db):
    b = Bangumi(title="Local", season_str="2026冬", year=2025)
    db.add(b)
    db.flush()
    add(db, "local", b)
    add(db, "auto", b)
    db.add_all([Bangumi(title="BD", air_date="2026/01/05"),
                Bangumi(title="Older", year=2026, air_date="2025-11-01")])
    db.flush()
    report = journal.annual(2026, db)
    assert report["subscribed"] == 0
    assert report["library_new"] == 2
    assert report["library_quarters"] == [2, 0, 0, 0]
    assert {i["title"] for i in report["items"]} == {"Local", "BD"}
    journal.nominate(2026, journal.Ballot(picks={"最治愈": b.id}), db)
    assert journal.annual(2026, db)["picks"] == {"最治愈": b.id}
