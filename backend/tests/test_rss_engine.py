"""状态机单元测试:过滤/去重/v2/合集/规则复活(内存 SQLite + mock 外部依赖)。"""
from datetime import datetime

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.clients.mikan import RssItem
from app.database import Base
from app.models import Bangumi, Subscription, Torrent, TorrentStatus, VideoFile
from app.services import rss_engine
from app.services.postprocess import _apply_version_switch


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture()
def sub(db):
    b = Bangumi(mikan_bangumi_id=999, title="测试番剧")
    db.add(b)
    db.flush()
    s = Subscription(bangumi_id=b.id, mikan_subgroup_id="1", save_path="/downloads/测试番剧",
                     include_keywords=[], exclude_keywords=[], exclude_batch=True)
    db.add(s)
    db.flush()
    return s


@pytest.fixture(autouse=True)
def mock_submit(monkeypatch):
    """提交下载器一律成功,info_hash 用计数器凑。"""
    monkeypatch.setattr(rss_engine.mikan_client, "download_torrent", lambda url: b"fake")
    counter = iter(range(10000))
    monkeypatch.setattr(rss_engine.downloader, "add_torrent",
                        lambda data, save_path: f"hash{next(counter):04d}")


def item(guid, title):
    return RssItem(guid=guid, title=title, torrent_url=f"http://x/{guid}.torrent",
                   size=100, published_at=datetime(2026, 1, 1))


def test_release_filter_matches_preview_and_persists_for_poll(db, sub, monkeypatch):
    from app.api import search, subscriptions
    from app.schemas import SubscriptionCreate

    entries = [
        item("wanted", "[组] 测试 - 01 [1920x1080][CHS&CHT]"),
        item("wrong-res", "[组] 测试 - 02 [720p][CHS]"),
        item("wrong-lang", "[组] 测试 - 03 [1080p][CHT]"),
    ]
    monkeypatch.setattr(rss_engine.mikan_client, "fetch_rss", lambda *_: entries)
    wanted = {"resolution": "1080p", "subtitle_language": "简中"}
    preview = search.preview(999, "2", **wanted, db=db)
    assert [r["guid"] for r in preview if r["pass"]] == ["wanted"]
    assert all(r["pass"] for r in search.preview(999, "2", db=db))
    out = subscriptions.create_subscription(
        SubscriptionCreate(mikan_bangumi_id=999, mikan_subgroup_id="2", release_filter=wanted),
        BackgroundTasks(),
        db,
    )
    assert out.release_filter.model_dump() == wanted
    db.expunge_all()
    saved = db.get(Subscription, out.id)
    assert rss_engine.safe_poll(db, saved, items=entries)["submitted"] == 1
    assert {t.guid for t in db.query(Torrent) if t.status == TorrentStatus.SKIPPED} == {"wrong-res", "wrong-lang"}
    updated = subscriptions.update_subscription(out.id, {"release_filter": None}, BackgroundTasks(), db)
    assert updated.release_filter is None
    assert rss_engine.safe_poll(db, saved, items=entries)["submitted"] == 2


def test_rule_preview_coverage_uses_canonical_range_and_release_phase(db, sub, monkeypatch):
    from app.api.search import preview

    sub.bangumi.ep_start = 13
    sub.bangumi.eps_total = 12
    sub.bangumi.air_date = "2026-02-01"
    official = item("official", "[组] 测试 - 13-24 [1080p][CHS]")
    official.published_at = datetime(2026, 4, 1)
    inferred_preview = item("early", "[组] 测试 - 13 [1080p][CHS]")
    titled_preview = item("marked", "[组] 测试 - 先行版 14 [1080p][CHS]")
    titled_preview.published_at = None
    special = item("special", "[组] 测试 - SP01 [1080p][CHS]")
    special.published_at = official.published_at
    reset = item("season-local", "[组] 测试 - 01 [1080p][CHS]")
    reset.published_at = official.published_at
    monkeypatch.setattr(rss_engine.mikan_client, "fetch_rss", lambda *_: [
        official, inferred_preview, titled_preview, special, reset])

    rows = {r["guid"]: r for r in preview(999, "1", db=db)}
    assert rows["official"]["episode_coverage"] == {
        "expected_start": 13, "expected_count": 12, "canonical_numbers": list(range(13, 25)),
    }
    assert rows["early"]["phase"] == rows["marked"]["phase"] == "preview"
    for guid in ("early", "marked", "special", "season-local"):
        assert rows[guid]["episode_coverage"]["canonical_numbers"] is None
    assert rows["season-local"]["episodes_full"] == [1]

    sub.episode_offset = -12
    rows = {r["guid"]: r for r in preview(999, "1", db=db)}
    assert rows["season-local"]["episode_coverage"]["canonical_numbers"] == [13]
    rows = {r["guid"]: r for r in preview(999, "1", episode_offset=0, db=db)}
    assert rows["season-local"]["episode_coverage"]["canonical_numbers"] is None
    rows = {r["guid"]: r for r in preview(1000, "1", db=db)}
    assert rows["official"]["episode_coverage"] == {
        "expected_start": None, "expected_count": None, "canonical_numbers": None,
    }


def test_follow_only_remembers_entries_across_sessions(db, sub):
    sub.backfill = False
    old = item("old", "[组] 测试 - 01")
    old.published_at = None
    fresh = item("new", "[组] 测试 - 02")
    fresh.published_at = None
    sid = sub.id
    assert rss_engine.safe_poll(db, sub, items=[old])["history"] == 1
    db.commit()
    db.expunge_all()
    sub = db.get(Subscription, sid)
    result = rss_engine.safe_poll(db, sub, items=[fresh, old])
    assert (result["history"], result["submitted"]) == (1, 1)
    assert rss_engine.safe_poll(db, sub, items=[old, fresh])["submitted"] == 0
    assert [t.guid for t in db.query(Torrent)] == ["new"]
    # 用户显式改为补齐历史时，首轮已有的条目也可下载。
    sub.backfill = True
    assert rss_engine.safe_poll(db, sub, items=[old, fresh])["submitted"] == 1


def test_legacy_follow_only_preserves_new_arrivals(db, sub):
    sub.backfill = False
    sub.last_checked_at = datetime(2026, 1, 2)
    old = item("old", "[组] 测试 - 01")
    new = item("new", "[组] 测试 - 02")
    new.published_at = datetime(2026, 1, 3)
    result = rss_engine.safe_poll(db, sub, items=[new, old])
    assert (result["history"], result["submitted"]) == (1, 1)
    assert sub.follow_baseline_guids == ["old"]


def test_bad_feed_then_valid_empty_baseline(db, sub, monkeypatch):
    sub.backfill = False
    client = rss_engine.mikan_client
    def invalid(*args):
        return client._parse_feed("<html><body>unavailable</body></html>")
    monkeypatch.setattr(client, "fetch_rss", invalid)
    assert "error" in rss_engine.safe_poll(db, sub)
    assert sub.last_checked_at is None and sub.follow_baseline_guids is None
    empty = client._parse_feed('<rss version="2.0"><channel><title>T</title></channel></rss>')
    assert rss_engine.safe_poll(db, sub, items=empty)["seen"] == 0
    assert sub.follow_baseline_guids == []
    assert rss_engine.safe_poll(db, sub, items=[item("new", "[组] 测试 - 01")])["submitted"] == 1


def test_poll_reports_submit_failure_and_keeps_last_successful_check(db, sub, monkeypatch):
    def offline(*args, **kwargs):
        raise ConnectionError("offline")
    monkeypatch.setattr(rss_engine.downloader, "add_torrent", offline)
    result = rss_engine.safe_poll(db, sub, items=[item("new", "[组] 测试 - 01")])
    assert (result["submitted"], result["failed"]) == (0, 1)
    assert sub.last_poll_ok and sub.last_poll_summary["failed"] == 1
    monkeypatch.setattr(rss_engine.mikan_client, "fetch_rss", offline)
    assert "error" in rss_engine.safe_poll(db, sub)
    assert not sub.last_poll_ok and sub.last_poll_summary["failed"] == 1


def test_poll_respects_global_pause_and_outer_transaction(db, sub, monkeypatch):
    sub.bangumi.auto_download_disabled = True
    sub.last_poll_ok = False
    db.commit()
    monkeypatch.setattr(rss_engine.mikan_client, "fetch_rss",
                        lambda *_: pytest.fail("暂停时不应该拉取 RSS"))
    assert "note" in rss_engine.safe_poll(db, sub)
    assert not sub.last_poll_ok and sub.last_poll_summary is None
    sub.bangumi.auto_download_disabled = False
    db.commit()
    rss_engine.safe_poll(db, sub, items=[])
    db.rollback()
    assert sub.last_poll_summary is None


def test_repeat_poll_batches_guid_lookups(db, sub):
    from sqlalchemy import event

    entries = [item(f"known-{i}", f"测试番剧 - {i}") for i in range(80)]
    db.add_all(Torrent(subscription=sub, guid=it.guid, title_raw=it.title,
                       torrent_url=it.torrent_url, status=TorrentStatus.ARCHIVED)
               for it in entries)
    db.commit()
    lookups = []
    def observe(conn, cursor, statement, params, ctx, many):
        if "WHERE torrent.guid" in statement:
            lookups.append(statement)
    event.listen(db.bind, "before_cursor_execute", observe)
    try:
        result = rss_engine.poll_subscription(db, sub, items=entries)
    finally:
        event.remove(db.bind, "before_cursor_execute", observe)
    assert result["submitted"] == 0
    assert len(lookups) == 1


def test_overlapping_checks_submit_once_and_discard_replaced_source(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    engine = create_engine(f"sqlite:///{tmp_path / 'poll.sqlite'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as db:
        sub = Subscription(bangumi=Bangumi(title="并发验收", mikan_bangumi_id=5),
                           mikan_subgroup_id="1", save_path="/downloads")
        db.add(sub)
        db.flush()
        sid = sub.id
    ready = Barrier(2)
    sends = []
    def fetch(*args):
        ready.wait(timeout=10)
        return [item("same", "[组] 测试 - 01")]
    def submit(data, save_path):
        sends.append(save_path)
        return "hash-1"
    monkeypatch.setattr(rss_engine.mikan_client, "fetch_rss", fetch)
    monkeypatch.setattr(rss_engine.downloader, "add_torrent", submit)
    monkeypatch.setattr("app.services.events.emit", lambda *_: None)
    def check():
        with sessions.begin() as db:
            return rss_engine.safe_poll(db, db.get(Subscription, sid))
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(check), pool.submit(check)
            assert sorted([first.result()["submitted"], second.result()["submitted"]]) == [0, 1]
        assert sends == ["/downloads"]
        def replace_while_fetching(*args):
            with sessions.begin() as db:
                db.get(Subscription, sid).mikan_subgroup_id = "2"
            return [item("stale", "[组] 测试 - 02")]
        monkeypatch.setattr(rss_engine.mikan_client, "fetch_rss", replace_while_fetching)
        assert "跳过旧结果" in check()["note"]
        assert sends == ["/downloads"]
    finally:
        engine.dispose()


def test_accept_and_dedup(db, sub):
    t1 = rss_engine.process_item(db, sub, item("g1", "[字幕组] 测试番剧 - 08 [1080p]"))
    assert t1.status == TorrentStatus.DOWNLOADING
    # 同集另一来源(同订阅)→ 跳过
    t2 = rss_engine.process_item(db, sub, item("g2", "[字幕组] 测试番剧 - 08 [720p]"))
    assert t2.status == TorrentStatus.SKIPPED
    # 同 guid → 不入库
    assert rss_engine.process_item(db, sub, item("g1", "随便")) is None


def test_v2_accepted_and_file_switch(db, sub):
    t1 = rss_engine.process_item(db, sub, item("g1", "[字幕组] 测试番剧 - 08 [1080p]"))
    t2 = rss_engine.process_item(db, sub, item("g2", "[字幕组] 测试番剧 - 08v2 [1080p]"))
    assert t2.status == TorrentStatus.DOWNLOADING and t2.version == 2
    # v3 之后 v2 再来 → 跳过
    t3 = rss_engine.process_item(db, sub, item("g3", "[字幕组] 测试番剧 - 08v2 [1080p]"))
    assert t3.status == TorrentStatus.SKIPPED

    # 文件层 is_active 切换
    ep_id = t1.episodes[0].id
    f1 = VideoFile(torrent_id=t1.id, episode_id=ep_id, relative_path="a/08.mkv")
    f2 = VideoFile(torrent_id=t2.id, episode_id=ep_id, relative_path="a/08v2.mkv")
    db.add_all([f1, f2])
    db.flush()
    _apply_version_switch(db, ep_id)
    assert f1.is_active is False and f2.is_active is True


def test_batch_excluded_then_allowed(db, sub):
    t = rss_engine.process_item(db, sub, item("g1", "[字幕组] 测试番剧 [01-12 合集][1080p]"))
    assert t.status == TorrentStatus.SKIPPED and t.is_batch

    sub.exclude_batch = False
    revived = rss_engine.reevaluate_skipped(db, sub)
    assert revived == 1
    db.refresh(t)
    assert t.status == TorrentStatus.DOWNLOADING
    assert len(t.episodes) == 12   # 合集展开 01-12


def test_batch_deduped_by_union_of_singles(db, sub):
    """逐集下完后来合集:多个单集的并集已覆盖 → 跳过(曾因只查单种子覆盖被判「新」整季重下)。"""
    for i in (1, 2, 3):
        t = rss_engine.process_item(db, sub, item(f"s{i}", f"[字幕组] 测试番剧 - 0{i} [1080p]"))
        assert t.status == TorrentStatus.DOWNLOADING
    sub.exclude_batch = False   # 完结后 lifecycle 自动放开合集
    batch = rss_engine.process_item(db, sub, item("b1", "[字幕组] 测试番剧 [01-03 合集][1080p]"))
    assert batch.status == TorrentStatus.SKIPPED
    # 合集含未覆盖的集(04)→ 仍接受
    batch2 = rss_engine.process_item(db, sub, item("b2", "[字幕组] 测试番剧 [01-04 合集][1080p]"))
    assert batch2.status == TorrentStatus.DOWNLOADING


def test_filter_keywords(db, sub):
    sub.include_keywords = ["1080"]
    sub.exclude_keywords = ["720"]
    ok = rss_engine.process_item(db, sub, item("g1", "[组] 测试 - 01 [1080p]"))
    no_inc = rss_engine.process_item(db, sub, item("g2", "[组] 测试 - 02 [480p]"))
    assert ok.status == TorrentStatus.DOWNLOADING
    assert no_inc.status == TorrentStatus.SKIPPED


def test_episode_offset_autodetect(db, sub):
    """跨季连续编号:总集数 24、来 25 话 → 自动偏移 24,剧集落在第 1 话。"""
    sub.bangumi.eps_total = 24
    db.flush()
    t = rss_engine.process_item(db, sub, item("g1", "[字幕组] 测试番剧 - 25 [1080p]"))
    assert sub.episode_offset == 24
    assert t.episodes[0].number == 1.0
    # 后续 26 话 → 第 2 话
    t2 = rss_engine.process_item(db, sub, item("g2", "[字幕组] 测试番剧 - 26 [1080p]"))
    assert t2.episodes[0].number == 2.0


def test_ep_start_continuous_numbering(db, sub):
    """bangumi 连续编号续作(第2期章节 13-25,ep_start=13):
    字幕组随 bangumi 编号 13 → 原样落第 13 话(不误偏移);
    另一订阅按季内 01 计数 → 负偏移抬到 13,与前者同集去重。"""
    b = sub.bangumi
    b.eps_total = 13
    b.ep_start = 13
    db.flush()
    t = rss_engine.process_item(db, sub, item("g1", "[字幕组] 测试番剧 - 13 [1080p]"))
    assert t.status == TorrentStatus.DOWNLOADING
    assert sub.episode_offset == 0
    assert t.episodes[0].number == 13.0

    s2 = Subscription(bangumi_id=b.id, mikan_subgroup_id="2", save_path="/downloads/测试番剧",
                      include_keywords=[], exclude_keywords=[], exclude_batch=True)
    db.add(s2); db.flush()
    t2 = rss_engine.process_item(db, s2, item("g2", "[季内组] 测试番剧 - 01 [1080p]"))
    assert s2.episode_offset == -12
    assert t2.episodes[0].number == 13.0   # 映射到同一话(bangumi 编号)


def test_preview_and_official_separate_streams(db, sub):
    """先行 ep8 与正式 ep8 是两条独立流:互不去重,各自入库;同阶段内仍去重。"""
    prev = rss_engine.process_item(db, sub, item("p1", "[字幕组] 测试番剧 - 08 [先行版][1080p]"))
    assert prev.status == TorrentStatus.DOWNLOADING and prev.is_preview
    off = rss_engine.process_item(db, sub, item("o1", "[字幕组] 测试番剧 - 08 [1080p]"))
    assert off.status == TorrentStatus.DOWNLOADING and not off.is_preview
    # 同为先行的另一 ep8 → 与先行流去重 → 跳过
    prev2 = rss_engine.process_item(db, sub, item("p2", "[字幕组] 测试番剧 - 08 [先行版][720p]"))
    assert prev2.status == TorrentStatus.SKIPPED


def test_preview_by_air_date_fallback(db, sub):
    """无先行标记但发布明显早于官方开播日(bgm.tv air_date)→ 兜底判先行;开播后 → 正式。"""
    sub.bangumi.air_date = "2026-07-09"
    db.flush()
    early = RssItem(guid="e1", title="[字幕组] 测试番剧 - 01 [1080p]",
                    torrent_url="http://x/e1.torrent", size=100,
                    published_at=datetime(2026, 6, 1))
    assert rss_engine.process_item(db, sub, early).is_preview
    late = RssItem(guid="l1", title="[字幕组] 测试番剧 - 01 [1080p]",
                   torrent_url="http://x/l1.torrent", size=100,
                   published_at=datetime(2026, 7, 10))
    t2 = rss_engine.process_item(db, sub, late)
    assert not t2.is_preview and t2.status == TorrentStatus.DOWNLOADING


def test_version_switch_per_phase(db, sub):
    """is_active 每阶段各留一个:同集的先行文件与正式文件互不置灰。"""
    prev = rss_engine.process_item(db, sub, item("p1", "[字幕组] 测试番剧 - 08 [先行版][1080p]"))
    off = rss_engine.process_item(db, sub, item("o1", "[字幕组] 测试番剧 - 08 [1080p]"))
    ep_id = off.episodes[0].id
    fp = VideoFile(torrent_id=prev.id, episode_id=ep_id, relative_path="先行版/08.mkv")
    fo = VideoFile(torrent_id=off.id, episode_id=ep_id, relative_path="Season 01/08.mkv")
    db.add_all([fp, fo])
    db.flush()
    _apply_version_switch(db, ep_id)
    assert fp.is_active is True and fo.is_active is True


def test_manual_delete_not_revived(db, sub):
    t = rss_engine.process_item(db, sub, item("g1", "[组] 测试番剧 - 05 [1080p]"))
    t.status = TorrentStatus.SKIPPED
    t.error_message = rss_engine.MANUAL_SKIP_REASON
    db.flush()
    assert rss_engine.reevaluate_skipped(db, sub) == 0


def test_resume_resubmits_submit_failed(db, sub):
    """提交失败(无 info_hash)的种子点重试 → 异步排队重新提交(而非 qB resume,否则必 409)。"""
    from fastapi import BackgroundTasks

    from app.api import tasks
    t = Torrent(subscription_id=sub.id, guid="g-sf", title_raw="测试番剧 - 05",
                torrent_url="http://x/g-sf.torrent", status=TorrentStatus.SUBMIT_FAILED,
                parsed_json={})
    db.add(t)
    db.flush()
    bg = BackgroundTasks()
    tasks.resume(t.id, bg, db)
    assert len(bg.tasks) == 1
    assert bg.tasks[0].func is tasks._resubmit_in_background
    assert bg.tasks[0].args == (t.id,)


def test_task_list_exposes_downloader_paused_state(db, sub, monkeypatch):
    """暂停态来自下载器实时快照,前端才能把「暂停」按钮切成「恢复」而不是永久显示下载中。"""
    from app.api import tasks
    from app.clients.downloader import DlTask

    t = Torrent(subscription_id=sub.id, guid="g-paused", title_raw="测试番剧 - 06",
                torrent_url="http://x/g-paused.torrent", status=TorrentStatus.DOWNLOADING,
                info_hash="paused-hash", parsed_json={})
    db.add(t)
    db.flush()
    monkeypatch.setattr(tasks.downloader, "list_tasks", lambda: [
        DlTask(hash="paused-hash", name=t.title_raw, progress=.5, dlspeed=0,
               size=100, state="pausedDL", paused=True),
    ])

    row = next(x for x in tasks.list_tasks(db=db) if x.id == t.id)
    assert row.paused is True
    assert row.state == "pausedDL"


def test_batch_retry_routes_completed_to_postprocess_and_skips_invalid_pause(
        db, sub, monkeypatch):
    """批量「恢复/重试」要重跑待入库任务;批量暂停不能误暂停已完成做种。"""
    from fastapi import BackgroundTasks

    from app.api import tasks
    from app.services import postprocess

    completed = Torrent(subscription_id=sub.id, guid="g-complete", title_raw="测试番剧 - 07",
                        torrent_url="http://x/g-complete.torrent",
                        status=TorrentStatus.COMPLETED, info_hash="complete-hash",
                        parsed_json={})
    db.add(completed)
    db.flush()

    paused_hashes = []
    monkeypatch.setattr(tasks.downloader, "pause", paused_hashes.append)
    bg = BackgroundTasks()
    result = tasks.batch({"ids": [completed.id], "action": "pause"}, bg, db)
    assert result == {"done": [], "failed": [completed.id]}
    assert paused_hashes == []

    bg = BackgroundTasks()
    result = tasks.batch({"ids": [completed.id], "action": "retry"}, bg, db)
    assert result == {"done": [completed.id], "failed": []}
    assert len(bg.tasks) == 1
    assert bg.tasks[0].func is postprocess.enqueue
    assert bg.tasks[0].args == (completed.id,)


def test_file_delete_keeps_record_when_disk_delete_fails(db, sub, tmp_path, monkeypatch):
    """勾选删磁盘却因权限/占用失败时,不能仍删库记录并向前端谎报成功。"""
    from fastapi import HTTPException

    from app.api import files

    t = Torrent(subscription_id=sub.id, guid="g-file", title_raw="测试文件",
                torrent_url="", status=TorrentStatus.ARCHIVED, parsed_json={})
    db.add(t)
    db.flush()
    vf = VideoFile(torrent_id=t.id, relative_path="Season 01/E01.mkv")
    db.add(vf)
    db.flush()
    monkeypatch.setattr(files.settings, "download_root_local", tmp_path)
    monkeypatch.setattr(files.os, "remove", lambda _p: (_ for _ in ()).throw(PermissionError("busy")))

    with pytest.raises(HTTPException) as exc:
        files.delete_file(vf.id, delete_disk=True, db=db)
    assert exc.value.status_code == 409
    assert db.get(VideoFile, vf.id) is vf


def test_add_torrent_idempotent_on_409(monkeypatch):
    """qB 5.x 对重复 add 返回 409 Conflict → add_torrent 按幂等成功处理,不抛异常。"""
    import qbittorrentapi
    from app.clients import qbittorrent as qb

    monkeypatch.setattr(qb, "info_hash_of", lambda b: "deadbeef")

    class _Torrents:
        def add(self, **kw):
            raise qbittorrentapi.exceptions.Conflict409Error("torrent already exists")

    class _Client:
        torrents = _Torrents()

    c = qb.QbClient()
    c._client = _Client()
    assert c.add_torrent(b"whatever", "/downloads/x") == "deadbeef"

def test_rss_and_file_matching_keep_each_unit_in_its_namespace(db, sub):
    from app.models import Episode, EpisodeType
    from app.services.postprocess import _match_episode

    sub.bangumi.eps_total = 12
    sub.bangumi.ep_start = 13
    for tag, kind in (("SP01", EpisodeType.SPECIAL), ("NCOP01", EpisodeType.OPENING),
                      ("NCED01", EpisodeType.ENDING), ("OAD01", EpisodeType.BONUS_OVA)):
        t = rss_engine.process_item(db, sub, item(tag, f"[组] 测试 {tag} [1080p]"))
        assert t.status == TorrentStatus.DOWNLOADING
        assert sub.episode_offset == 0
        eid = _match_episode(db, t, f"测试 {tag}.mkv")
        assert (db.get(Episode, eid).type, db.get(Episode, eid).number) == (kind, 1)
    regular = rss_engine.process_item(db, sub, item("ep1", "[组] 测试 - 01 [1080p]"))
    assert regular.status == TorrentStatus.DOWNLOADING
    eid = _match_episode(db, regular, "测试 01.mkv")
    assert (db.get(Episode, eid).type, db.get(Episode, eid).number) == (EpisodeType.REGULAR, 13)
    assert db.get(Episode, _match_episode(db, regular, "NCED01.mkv")).type == EpisodeType.ENDING
    assert rss_engine.process_item(db, sub, item("ep1-alt", "[组] 测试 - 01 [1080p]")).status == TorrentStatus.SKIPPED


def test_multisource_search_keeps_publisher_category_separate(db, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from app.api.search import multi_search
    from app.clients import sources

    assert sources._parse_size("file.GB.mkv") is None
    assert sources._parse_size("file.GB.mkv 大小 1.5 GiB") == int(1.5 * 1024**3)
    xml = """<rss version="2.0"><channel>
      <item><title>测试 TV+OVA [1983-1998]</title><category>季度全集</category></item>
      <item><title>测试 NCOP01</title><category>動畫</category></item>
      <item><title>测试 OP01</title><category>動漫音樂</category></item>
    </channel></rss>"""
    @contextmanager
    def source(_):
        yield SimpleNamespace(get=lambda url: SimpleNamespace(text=xml, raise_for_status=lambda: None))
    monkeypatch.setattr(sources, "make_client", source)
    rows = multi_search("dmhy", "测试", db=db)["torrents"]
    assert [(r["source_category"], r["chips"]["ep_type"]) for r in rows] == [
        ("季度全集", None), ("動畫", "credits"), ("動漫音樂", None)]
    assert rows[0]["chips"]["mixed_content"]
    selected = multi_search("dmhy", "测试", episode_type="credits", source_category="動畫", db=db)
    assert [r["chips"]["chapter_role"] for r in selected["torrents"]] == ["opening"]


def test_numbered_ova_file_mapping_and_extras(db, sub):
    from app.api import bangumi
    from app.models import Episode, Kind
    from app.parsers.title_parser import parse
    from app.services.library_scan import _map_episode
    from app.services.postprocess import _match_episode

    show = sub.bangumi
    show.kind, show.eps_total = Kind.OVA, 6
    t = rss_engine.process_item(db, sub, item("flcl02", "FLCL OVA02 [BD 1080p]"))
    eid = _match_episode(db, t, "FLCL OVA02.mkv")
    assert db.get(Episode, eid).number == 2
    assert db.get(Episode, eid).type.value == "regular"
    assert _map_episode(db, show, t, parse("FLCL OVA02.mkv", work_kind="ova"), "FLCL OVA02.mkv") == eid
    assert _match_episode(db, t, "FLCL NCOP01.mkv") != eid
    assert bangumi._expected_episode_numbers(db, show) == list(range(1, 7))
    t.is_batch = True
    t.parsed_json = parse("TV+OVA 合集").to_dict()
    assert _match_episode(db, t, "01.mkv") is None
    show.kind = Kind.MOVIE
    assert _match_episode(db, t, "FLCL 劇場版 2024.mkv") is None
    assert bangumi._expected_episode_numbers(db, show) == []
