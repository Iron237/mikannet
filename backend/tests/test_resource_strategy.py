"""资源策略 P0/P1:覆盖语义、内部来源边界、原子换源与自动获取门控。"""
import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.api import bangumi as bangumi_api
from app.api import files as files_api
from app.api import subscriptions as subscriptions_api
from app.database import Base
from app.config import settings
from app.models import (AutoScanLog, Bangumi, BdRelease, Episode, EpisodeType,
                        Subscription, Torrent, TorrentStatus, VideoFile)
from app.models import TorrentEpisode
from app.services import auto_best


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


def _sub(db, b, group="100", name="字幕组"):
    s = Subscription(bangumi_id=b.id, mikan_subgroup_id=group, subgroup_name=name,
                     include_keywords=["1080"], exclude_keywords=["720"],
                     pinned_guids=["old-pin"], blocked_guids=["old-block"],
                     enabled=True, save_path="/downloads/番")
    db.add(s)
    db.flush()
    return s


def _torrent(db, sub, guid):
    t = Torrent(subscription_id=sub.id, guid=guid, title_raw=guid, torrent_url="u",
                status=TorrentStatus.ARCHIVED, is_preview=False)
    db.add(t)
    db.flush()
    return t


def _ep(db, b, number):
    ep = Episode(bangumi_id=b.id, number=float(number), type=EpisodeType.REGULAR)
    db.add(ep)
    db.flush()
    return ep


def test_coverage_distinguishes_release_partial_complete_and_fallback(db):
    b = Bangumi(mikan_bangumi_id=1, title="番", eps_total=3, ep_start=1)
    db.add(b)
    db.flush()
    db.add(BdRelease(bangumi_id=b.id, title="BD", source_kind="bdrip",
                     root_path="番/BD", owned=False))
    sub = _sub(db, b)
    e1, e2 = _ep(db, b, 1), _ep(db, b, 2)
    web = _torrent(db, sub, "web")
    bd = _torrent(db, sub, "bd")
    # 同一 Web 合集:第1集被 BD 顶替,第2集仍生效 → 不能整包清理。
    db.add_all([
        VideoFile(torrent_id=web.id, episode_id=e1.id, relative_path="web/01.mkv",
                  source="Web", is_active=False),
        VideoFile(torrent_id=web.id, episode_id=e2.id, relative_path="web/02.mkv",
                  source="Web", is_active=True),
        VideoFile(torrent_id=bd.id, episode_id=e1.id, relative_path="bd/01.mkv",
                  source="BD", is_active=True),
    ])
    db.flush()

    c = bangumi_api._resource_coverage(db, b, include_cleanup=True)
    assert c["bd_status"] == "partial"
    assert c["bd"] == [1] and c["web"] == [2] and c["missing"] == [3]
    assert c["fallback_count"] == 1
    assert c["cleanup_blocked_torrents"] == 1
    assert [x["active_source"] for x in c["episodes"]] == ["BD", "Web", None]

    # 只有发行、没有 BD 文件时不能声称 BDrip 已替换。
    db.delete(db.get(VideoFile, 3))
    db.flush()
    c = bangumi_api._resource_coverage(db, b)
    assert c["bd_status"] == "release_only"


def test_library_returns_precise_bd_badge_fields(db, monkeypatch):
    monkeypatch.setattr(bangumi_api, "_file_exists", lambda _path: True)
    b = Bangumi(mikan_bangumi_id=2, title="番", eps_total=2)
    db.add(b)
    db.flush()
    sub = _sub(db, b)
    e1 = _ep(db, b, 1)
    t = _torrent(db, sub, "bd-one")
    db.add(VideoFile(torrent_id=t.id, episode_id=e1.id, relative_path="bd/01.mkv",
                     source="BD", is_active=True))
    db.flush()
    row = bangumi_api.library(db)[0]
    assert row["bd_status"] == "partial"
    assert row["bd_active_eps"] == 1
    assert row["bd_rip"] is True


def test_library_query_count_does_not_scale_with_bangumi_count(db, monkeypatch):
    """封面墙必须批量取数；不能随番剧数量增加成百上千次 SQLite 查询。"""
    monkeypatch.setattr(bangumi_api, "_file_exists", lambda _path: True)
    for index in range(12):
        b = Bangumi(mikan_bangumi_id=1000 + index, title=f"番{index}", eps_total=1)
        db.add(b)
        db.flush()
        sub = _sub(db, b, group=f"g{index}")
        ep = _ep(db, b, 1)
        torrent = _torrent(db, sub, f"bulk-{index}")
        db.add(VideoFile(
            torrent_id=torrent.id, episode_id=ep.id,
            relative_path=f"bulk/{index}.mkv", source="Web", is_active=True))
    db.flush()

    statements = 0

    def count_query(*_args):
        nonlocal statements
        statements += 1

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", count_query)
    try:
        rows = bangumi_api.library(db)
    finally:
        event.remove(engine, "before_cursor_execute", count_query)

    assert len(rows) == 12
    assert statements <= 5


def test_user_can_select_fallback_and_restore_automatic_choice(db):
    b = Bangumi(mikan_bangumi_id=20, title="版本", eps_total=1)
    db.add(b)
    db.flush()
    sub = _sub(db, b)
    ep = _ep(db, b, 1)
    web_t, bd_t = _torrent(db, sub, "web-v"), _torrent(db, sub, "bd-v")
    web = VideoFile(torrent_id=web_t.id, episode_id=ep.id, relative_path="web.mkv",
                    source="Web", is_active=False)
    bd = VideoFile(torrent_id=bd_t.id, episode_id=ep.id, relative_path="bd.mkv",
                   source="BD", is_active=True)
    db.add_all([web, bd])
    db.flush()
    files_api.activate_version(web.id, {"preferred": True}, db)
    db.refresh(web)
    db.refresh(bd)
    assert web.is_active is True and web.is_preferred is True and bd.is_active is False

    files_api.activate_version(web.id, {"preferred": False}, db)
    db.refresh(web)
    db.refresh(bd)
    assert bd.is_active is True and web.is_active is False
    assert not web.is_preferred and not bd.is_preferred


def test_subscription_list_hides_internal_by_default(db):
    b = Bangumi(mikan_bangumi_id=3, title="番")
    db.add(b)
    db.flush()
    _sub(db, b)
    db.add_all([
        Subscription(bangumi_id=b.id, mikan_subgroup_id="local", subgroup_name="本地",
                     enabled=False, save_path="/d"),
        Subscription(bangumi_id=b.id, mikan_subgroup_id="auto", subgroup_name="自动",
                     enabled=False, save_path="/d"),
    ])
    db.flush()
    assert len(subscriptions_api.list_subscriptions(False, db)) == 1
    assert len(subscriptions_api.list_subscriptions(True, db)) == 3


def test_replace_source_preserves_rules_and_history_container(db):
    b = Bangumi(mikan_bangumi_id=4, title="番")
    db.add(b)
    db.flush()
    sub = _sub(db, b, group="10", name="旧组")
    old_torrent = _torrent(db, sub, "history")
    out = subscriptions_api.replace_subscription_source(
        sub.id, {"mikan_subgroup_id": "20", "subgroup_name": "新组"},
        BackgroundTasks(), db)
    assert out.mikan_subgroup_id == "20" and out.subgroup_name == "新组"
    assert out.include_keywords == ["1080"] and out.exclude_keywords == ["720"]
    assert out.save_path == "/downloads/番"
    assert out.pinned_guids == [] and out.blocked_guids == []
    assert db.get(Torrent, old_torrent.id).subscription_id == sub.id


def test_internal_subscription_cannot_be_deleted_directly(db):
    b = Bangumi(title="本地")
    db.add(b)
    db.flush()
    sub = Subscription(bangumi_id=b.id, mikan_subgroup_id="local",
                       enabled=False, save_path="/d")
    db.add(sub)
    db.flush()
    with pytest.raises(HTTPException) as exc:
        subscriptions_api.delete_subscription(sub.id, False, db)
    assert exc.value.status_code == 400


def test_stop_automatic_is_independent_from_owned_and_blocks_auto_scan(db):
    b = Bangumi(mikan_bangumi_id=9, title="原盘番", bd_owned=True,
                auto_download_disabled=False)
    db.add(b)
    db.flush()
    # 拥有原盘不再自动跳过;显式策略才是门控。先测试门控分支避免访问网络。
    b.auto_download_disabled = True
    result = auto_best.scan_bangumi(db, b)
    assert result["note"] == "已设置停止自动获取,跳过"


def test_auto_mode_validation_and_review_approval_is_auditable(db, monkeypatch):
    b = Bangumi(mikan_bangumi_id=30, title="审核番", auto_best=True)
    db.add(b)
    db.flush()
    out = bangumi_api.update_bangumi(b.id, {"auto_mode": "review"}, db)
    assert out["auto_mode"] == "review"

    row = AutoScanLog(
        bangumi_id=b.id, mode="review", trigger="manual",
        result_json={"pending": 1, "submitted": 0,
                     "proposals": [{"guid": "proposal-1", "episodes": [1], "source": "Web", "title": "测试 01"}]})
    db.add(row)
    db.commit()
    monkeypatch.setattr(auto_best, "_submit_candidate", lambda *_args: True)

    before = bangumi_api.auto_history(b.id, 20, db)
    assert before[0]["pending"] == 1
    result = bangumi_api.approve_auto_review(b.id, row.id, db)
    assert result["submitted"] == 1
    after = bangumi_api.auto_history(b.id, 20, db)
    assert after[0]["pending"] == 0
    assert after[0]["approved_at"]


def test_resource_issue_center_finds_stale_records_failed_tasks_and_bad_sources(db):
    b = Bangumi(mikan_bangumi_id=31, title="异常番")
    db.add(b)
    db.flush()
    sub = _sub(db, b)
    sub.last_poll_ok = False
    stale = _torrent(db, sub, "stale-archive")  # ARCHIVED 且无生效文件
    ep = _ep(db, b, 1)
    db.add(TorrentEpisode(torrent_id=stale.id, episode_id=ep.id))
    failed = Torrent(subscription_id=sub.id, guid="failed", title_raw="failed",
                     torrent_url="u", status=TorrentStatus.SUBMIT_FAILED)
    db.add(failed)
    db.flush()

    result = bangumi_api.resource_issues(verify_files=False, db=db)
    keys = {group["key"] for group in result["groups"]}
    assert {"missing_files", "failed_tasks", "subscription_errors"} <= keys
    assert result["summary"]["error"] >= 2


def test_static_batch_routes_are_declared_before_dynamic_bangumi_route():
    paths = [route.path for route in bangumi_api.router.routes]
    dynamic = paths.index("/api/bangumi/{bangumi_id}")
    assert paths.index("/api/bangumi/auto-scan") < dynamic
    assert paths.index("/api/bangumi/resource-issues") < dynamic


def test_downloaded_status_requires_the_physical_file(db, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "download_root_local", tmp_path)
    b = Bangumi(mikan_bangumi_id=32, title="尼古喵喵", eps_total=3)
    db.add(b)
    db.flush()
    sub = _sub(db, b)
    for number in (1, 2, 3):
        ep = _ep(db, b, number)
        torrent = _torrent(db, sub, f"episode-{number}")
        path = f"尼古喵喵/Season 01/S01E{number:02}.mkv"
        db.add(VideoFile(torrent_id=torrent.id, episode_id=ep.id,
                         relative_path=path, source="Web", is_active=True))
        if number == 1:
            real = tmp_path / path
            real.parent.mkdir(parents=True)
            real.write_bytes(b"episode one")
    db.flush()

    row = bangumi_api.library(db)[0]
    assert row["eps_downloaded"] == 1
    detail = bangumi_api.detail(b.id, None, db)
    by_number = {ep["number"]: ep for ep in detail["episodes"]}
    assert by_number[1.0]["status"] == "archived"
    assert by_number[2.0]["status"] == "missing"
    assert by_number[2.0]["files"] == []
    coverage = bangumi_api._resource_coverage(db, b, verify_files=True)
    assert coverage["web"] == [1]
    assert coverage["missing"] == [2, 3]


def test_separate_preview_coverage_enables_official_fill_and_history(db, monkeypatch, tmp_path):
    from types import SimpleNamespace
    monkeypatch.setattr(settings, "download_root_local", tmp_path)
    monkeypatch.setattr(settings, "storage_mode", "local")
    monkeypatch.setattr(settings, "auto_dl_sub_lang", "简中")
    monkeypatch.setattr(settings, "auto_dl_resolution", "1080p")
    b = Bangumi(mikan_bangumi_id=3970, title="分剪版", eps_total=2, air_date="2020-07-09")
    db.add(b)
    db.flush()
    sub = _sub(db, b)
    t = _torrent(db, sub, "old-preview")
    t.is_preview = True
    for number in (1, 2):
        ep = _ep(db, b, number)
        ep.title, ep.air_date = f"正式标题 {number}", "2020-07-16"
        name = f"preview-{number}.mkv"
        (tmp_path / name).touch()
        db.add(VideoFile(torrent_id=t.id, episode_id=ep.id, relative_path=name, source="Web"))
    def release(guid, when):
        return SimpleNamespace(title="[LoliHouse] Test [01-02 合集][WebRip 1080p HEVC-10bit][简繁内封字幕]",
                               episode_url=guid, torrent_url="/download/test", published=when)
    group = SimpleNamespace(subgroup_id="group", name="group",
                            torrents=[release("early", "2020/06/13"), release("tv", "2020/08/01")])
    monkeypatch.setattr(auto_best.mikan_client, "get_bangumi", lambda _: SimpleNamespace(subgroups=[group]))
    db.flush()
    card, = bangumi_api.library(db)
    assert (card["eps_downloaded"], card["eps_preview"], card["eps_official"], card["airing_status"]) == (2, 2, 0, "finished")
    calendar = bangumi_api.calendar(db)
    assert not any(calendar["days"]) and not calendar["unknown"]
    strategy = bangumi_api.resource_strategy(b.id, db)
    assert strategy["coverage"]["missing"] == strategy["auto"]["missing"] == [1, 2]
    assert strategy["coverage"]["preview_numbers"] == [1, 2]
    assert all(not x["title"] and not x["air_date"] for x in bangumi_api.detail(b.id, "preview", db)["episodes"])
    review = auto_best.scan_bangumi(db, b, submit=False)
    assert review["phase_candidates"] == 1 and review["needed"] == [1, 2]
    assert review["reason"] == "awaiting_review" and [p["guid"] for p in review["_proposals"]] == ["tv"]
    # A different torrent can already be in flight for these official episodes.
    other = _torrent(db, sub, "another-tv")
    other.status = TorrentStatus.DOWNLOADING
    for ep in db.query(Episode).filter_by(bangumi_id=b.id).all():
        db.add(TorrentEpisode(torrent_id=other.id, episode_id=ep.id))
    db.flush()
    blocked = auto_best.scan_bangumi(db, b, submit=False)
    assert blocked["reason"] == "in_flight" and blocked["queued_episodes"] == [1, 2]
    log = AutoScanLog(bangumi_id=b.id, mode="review", trigger="manual", result_json={"proposals": review["_proposals"]})
    db.add(log)
    db.flush()
    assert bangumi_api.approve_auto_review(b.id, log.id, db)["submitted"] == 0
    assert log.result_json["reason"] == "no_longer_needed"
    original = {"note": "已是最佳,无需下载", "candidates": 45, "submitted": 0}
    assert bangumi_api._history_result(original)["reason"] == "legacy_combined"
    assert "reason" not in original


def test_outside_regular_range_is_reported_without_masking_real_gap(db, monkeypatch):
    monkeypatch.setattr(bangumi_api, "_file_exists", lambda _: True)
    b = Bangumi(title="续作", ep_start=13, eps_total=2)
    db.add(b)
    db.flush()
    sub = _sub(db, b)
    t = _torrent(db, sub, "web")
    for number in (1, 11.5, 13):
        db.add(VideoFile(torrent_id=t.id, episode_id=_ep(db, b, number).id,
                         relative_path=f"{number}.mp4", source="Web"))
    db.flush()
    card, = bangumi_api.library(db)
    assert card["eps_official"] == card["web_active_eps"] == 1
    coverage = bangumi_api._resource_coverage(db, b, verify_files=True)
    assert coverage["web"] == [13] and coverage["missing"] == [14]
    assert [x["number"] for x in coverage["outside_range"]] == [1, 11.5]
    issues = bangumi_api.resource_issues(False, db)
    assert any(group["key"] == "episode_range" for group in issues["groups"])


def test_auto_mapping_preserves_per_release_season_numbering():
    b = Bangumi(title="分季", ep_start=29, eps_total=10, season_number=2)
    c = {"title": "series S02E05", "episodes": [5]}
    assert auto_best._map_candidate(c, b, None, False)
    assert c["episodes"] == [33] and c["episode_number_map"] == {"5.0": 33}
    assert not auto_best._map_candidate({"title": "series S03E05", "episodes": [5]}, b, None, False)
    assert not auto_best._map_candidate({"title": "series", "episodes": [64]}, b, None, False)


def test_large_overlapping_bd_batch_leaves_room_for_web_single(db, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(settings, "storage_mode", "local")
    monkeypatch.setattr(settings, "auto_dl_prefer_bd", True)
    monkeypatch.setattr(auto_best, "_current_ranks", lambda *args: {1: 0, 2: 0, 3: 0})
    b = Bangumi(mikan_bangumi_id=7, title="补单集", eps_total=4)
    db.add(b)
    db.flush()
    def candidate(guid, source, episodes):
        return dict(guid=guid, source=source, episodes=episodes, subgroup_id=source,
                    preview_label=False, title=guid+" [简中]", resolution="1080p", pub=20260101, quality=0, version=1, size=0)
    releases = [candidate("BD-pack", "BD", [1, 2, 3, 4]), candidate("web-single", "Web", [4])]
    group = SimpleNamespace(subgroup_id="test", name="test", torrents=releases)
    monkeypatch.setattr(auto_best.mikan_client, "get_bangumi", lambda _: SimpleNamespace(subgroups=[group]))
    monkeypatch.setattr(auto_best, "_candidate", lambda _group, _name, value, _kind: value.copy())
    result = auto_best.scan_bangumi(db, b, submit=False)
    assert [c["guid"] for c in result["_proposals"]] == ["web-single"] and not result["gaps"]


def test_old_review_does_not_submit_a_special_batch(db, monkeypatch):
    from app.services import auto_best
    show = Bangumi(title="编号回放", eps_total=12)
    db.add(show)
    db.flush()
    proposal = {"guid": "old-sp", "episodes": [1, 2], "source": "BD", "title": "Show SP01-SP02"}
    row = AutoScanLog(bangumi_id=show.id, mode="review", trigger="manual",
                      result_json={"proposals": [proposal]})
    db.add(row)
    db.flush()
    monkeypatch.setattr(auto_best, "_submit_candidate", lambda *_: pytest.fail("特典被提交为正片"))
    assert bangumi_api.approve_auto_review(show.id, row.id, db)["submitted"] == 0


def test_follow_then_archive_with_season_relative_releases(db, tmp_path, monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace
    from app.models import AiringStatus
    from app.services import postprocess, rss_engine, follow_archive

    monkeypatch.setattr(settings, "download_root_local", tmp_path)
    monkeypatch.setattr(settings, "storage_mode", "local")
    show = Bangumi(title="测试 第二季", mikan_bangumi_id=411, ep_start=26, eps_total=2,
                   air_date="2026-01-01", airing_status=AiringStatus.AIRING)
    db.add(show)
    db.flush()
    follow_archive.enable_for_new_subscription(db, show)
    assert show.auto_best and show.auto_mode == "follow_archive"
    owner = _sub(db, show)
    owner.release_filter = {"resolution": "1080p", "subtitle_language": "简中"}
    monkeypatch.setattr(settings, "auto_dl_resolution", "720p")
    groups = []
    def group(name, day, encoding, nums):
        releases = [SimpleNamespace(title=f"[{name}] 测试 [0{ep}][WebRip 1080p {encoding}][简繁内封]",
                                    torrent_url=f"/{name}{ep}.torrent", episode_url=f"/Home/Episode/{name}{ep}",
                                    size="1 GB", published=f"2026/01/{day:02} 12:30") for ep in nums]
        return SimpleNamespace(name=name, subgroup_id=name, torrents=releases)
    groups.extend([group("fast", 15, "AVC", [1,2]), group("collection", 18, "HEVC 10bit", [1,2])])
    monkeypatch.setattr(auto_best.mikan_client, "get_bangumi", lambda _: SimpleNamespace(subgroups=groups))
    monkeypatch.setattr(rss_engine, "_submit", lambda db, sub, torrent: setattr(torrent, "status", TorrentStatus.DOWNLOADING))
    def scan():
        return auto_best.scan_bangumi(db, show, do_upgrade=False, phased=True)

    result = scan()
    assert result["submitted"] == 2 and result["needed"] == [26, 27], result
    assert all("fast" in pick["title"] for pick in result["picked"])
    assert scan()["submitted"] == 0
    def archive(t, size):
        t.status = TorrentStatus.ARCHIVED
        ep = db.query(TorrentEpisode).filter_by(torrent_id=t.id).one()
        filename = f"{t.id}.mkv"
        (tmp_path / filename).write_bytes(b"video")
        vf = VideoFile(torrent_id=t.id, episode_id=ep.episode_id, relative_path=filename,
                       size=size, source="Web", probed_at=datetime.now(), is_active=True)
        db.add(vf)
        db.flush()
        postprocess._apply_version_switch(db, ep.episode_id)
        return vf
    assert all(t.subscription_id == owner.id for t in db.query(Torrent).all())
    originals = [archive(t, 1000) for t in db.query(Torrent).all()]
    originals[0].is_preferred = True
    db.flush()
    assert scan()["submitted"] == 0
    show.airing_status = AiringStatus.FINISHED
    result = scan()
    assert result["collection_group"] == "collection" and result["submitted"] == 1
    assert all(f.is_active for f in originals)
    replacement = archive(db.query(Torrent).filter_by(status=TorrentStatus.DOWNLOADING).one(), 300)
    assert replacement.is_active and originals[0].is_active
    assert not next(f for f in originals if f.episode_id == replacement.episode_id).is_active
    assert scan()["submitted"] == 0
