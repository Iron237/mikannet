"""整理(organize)测试:本地导入走文件系统 move、托管走下载器改名、先行版目录、保留原始名。"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base
from app.models import Bangumi, Episode, EpisodeType, Subscription, Torrent, TorrentStatus, VideoFile
from app.parsers.title_parser import parse
from app.services import library_scan, organize, postprocess
from app.services.episode_numbers import canonical_episode_number


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture(autouse=True)
def _settings(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "organize_enabled", True)
    monkeypatch.setattr(settings, "nfo_enabled", False)
    monkeypatch.setattr(settings, "download_root", "/downloads")
    monkeypatch.setattr(settings, "download_root_local", tmp_path)
    return tmp_path


def _scaffold(db, *, info_hash=None, is_preview=False, orig="[组] Test - 05 [1080p].mkv"):
    b = Bangumi(title="测试番", season_number=1)
    db.add(b); db.flush()
    s = Subscription(bangumi_id=b.id, mikan_subgroup_id="local", save_path="/downloads/测试番")
    db.add(s); db.flush()
    ep = Episode(bangumi_id=b.id, number=5.0, type=EpisodeType.REGULAR)
    db.add(ep); db.flush()
    t = Torrent(subscription_id=s.id, guid="g1", title_raw="x", torrent_url="",
                status=TorrentStatus.ARCHIVED, info_hash=info_hash, is_batch=True,
                is_preview=is_preview, parsed_json={})
    db.add(t); db.flush()
    rel = f"测试番/{orig}"
    vf = VideoFile(torrent_id=t.id, episode_id=ep.id, relative_path=rel, is_active=True)
    db.add(vf); db.flush()
    return t, vf, rel


def test_local_import_fs_move(db, tmp_path):
    """本地导入(无 info_hash)→ 文件系统 move 进 Season NN + 记录原始名。"""
    t, vf, rel = _scaffold(db)
    (tmp_path / "测试番").mkdir(parents=True)
    (tmp_path / rel).write_bytes(b"data")

    organize.organize_torrent(db, t)

    assert vf.relative_path == "测试番/Season 01/测试番 S01E05.mkv"
    assert vf.original_name == "[组] Test - 05 [1080p].mkv"
    assert (tmp_path / vf.relative_path).read_bytes() == b"data"
    assert not (tmp_path / rel).exists()


def test_out_of_range_existing_file_keeps_its_path(db, tmp_path):
    t, vf, rel = _scaffold(db)
    t.subscription.bangumi.ep_start = 29
    t.subscription.bangumi.eps_total = 10
    (tmp_path / rel).parent.mkdir(parents=True)
    (tmp_path / rel).write_bytes(b"retained")

    organize.organize_torrent(db, t)

    assert vf.relative_path == rel
    assert (tmp_path / rel).read_bytes() == b"retained"
    assert vf.original_name is None


def test_library_scan_requires_numbering_evidence(db):
    t, _, _ = _scaffold(db)
    b = t.subscription.bangumi
    b.ep_start, b.eps_total, b.season_number = 29, 10, 2
    for filename in ("Show - 05.mkv", "Show S01E05.mkv", "Show S02E-18.mkv", "Show S02E00.mkv"):
        assert library_scan._map_episode(db, b, t, parse(filename), filename) is None
    filename = "Show S02E05.mkv"
    ep_id = library_scan._map_episode(db, b, t, parse(filename), filename)
    assert db.get(Episode, ep_id).number == 33


def test_batch_postprocess_uses_frozen_per_release_number_map(db):
    t, _, _ = _scaffold(db)
    b = t.subscription.bangumi
    b.ep_start, b.eps_total, b.season_number = 29, 10, 2
    t.subscription.episode_offset = 30
    t.parsed_json = {"episode_number_map": {"5.0": 33}}

    ep_id = postprocess._match_episode(db, t, "Show - 05 [1080p].mkv")

    assert db.get(Episode, ep_id).number == 33
    assert postprocess._match_episode(db, t, "Show - 39 [1080p].mkv") is None


def test_library_scan_uses_offset_only_from_matching_release_group(db):
    t, _, _ = _scaffold(db)
    b = t.subscription.bangumi
    b.ep_start, b.eps_total = 29, 10
    db.add(Subscription(bangumi_id=b.id, mikan_subgroup_id="example",
                        subgroup_name="Example", episode_offset=-28, save_path="/downloads/测试番"))
    db.flush()
    for source, expected in (("Other", None), ("Example", 33)):
        filename = f"[{source}] Show - 05 [1080p].mkv"
        ep_id = library_scan._map_episode(db, b, t, parse(filename), filename)
        assert (db.get(Episode, ep_id).number if ep_id is not None else None) == expected


def test_managed_organize_keeps_unregistered_target(db, tmp_path, monkeypatch):
    t, vf, rel = _scaffold(db, info_hash="a" * 40)
    monkeypatch.setattr(type(organize.downloader), "name", property(lambda self: "qb"))
    monkeypatch.setattr(organize.downloader, "rename_file",
                        lambda *args: pytest.fail("existing target must stay"))
    target = tmp_path / "测试番/Season 01/测试番 S01E05.mkv"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"existing")

    organize.organize_torrent(db, t)

    assert vf.relative_path == rel
    assert target.read_bytes() == b"existing"


def test_explicit_season_ordinals_take_precedence_in_overlapping_ranges():
    assert canonical_episode_number(7, ep_start=7, eps_total=12) == 7
    assert canonical_episode_number(7, ep_start=7, eps_total=12, season_relative=True) == 13
    assert canonical_episode_number(13, ep_start=7, eps_total=12, offset=5) == 8


def test_local_import_preview_to_preview_dir(db, tmp_path):
    """先行的本地导入 → 先行版/ 目录。"""
    t, vf, rel = _scaffold(db, is_preview=True)
    (tmp_path / "测试番").mkdir(parents=True)
    (tmp_path / rel).write_bytes(b"data")

    organize.organize_torrent(db, t)

    assert vf.relative_path == "测试番/先行版/测试番 S01E05.mkv"
    assert (tmp_path / vf.relative_path).exists()


def test_managed_torrent_uses_downloader(db, monkeypatch):
    """下载器托管(有 info_hash + qB)→ 走 rename_file,不碰文件系统;同样记录原始名。"""
    calls = []
    monkeypatch.setattr(organize.downloader, "rename_file",
                        lambda h, o, n: calls.append((h, o, n)))
    t, vf, rel = _scaffold(db, info_hash="abcdef00")

    organize.organize_torrent(db, t)

    assert calls == [("abcdef00", "[组] Test - 05 [1080p].mkv", "Season 01/测试番 S01E05.mkv")]
    assert vf.relative_path == "测试番/Season 01/测试番 S01E05.mkv"
    assert vf.original_name == "[组] Test - 05 [1080p].mkv"


def test_evicts_inactive_old_version_on_collision(db, tmp_path):
    """Web→BD 升级:旧 Web 文件(已失活)占着 Season 目标 → 挪去 旧版本/ 让位,BD 进 Season。
    曾因撞名被吞成 warning,BD 永远进不了 Season,Jellyfin 一直播旧版。"""
    t_old, vf_old, rel_old = _scaffold(db, orig="[Web组] Test - 05 [1080p].mkv")
    (tmp_path / "测试番").mkdir(parents=True)
    (tmp_path / rel_old).write_bytes(b"web")
    organize.organize_torrent(db, t_old)                    # 旧 Web 先整理占位
    assert vf_old.relative_path == "测试番/Season 01/测试番 S01E05.mkv"

    # BD 到来:同集另一种子;版本切换把旧 Web 置 0
    ep_id = vf_old.episode_id
    sub_id = t_old.subscription_id
    t_bd = Torrent(subscription_id=sub_id, guid="g2", title_raw="bd", torrent_url="",
                   status=TorrentStatus.ARCHIVED, parsed_json={})
    db.add(t_bd); db.flush()
    rel_bd = "测试番/[BD组] Test - 05 [BDRip].mkv"
    vf_bd = VideoFile(torrent_id=t_bd.id, episode_id=ep_id, relative_path=rel_bd,
                      is_active=True, source="BD")
    db.add(vf_bd)
    vf_old.is_active = False
    db.flush()
    (tmp_path / rel_bd).write_bytes(b"bd")

    organize.organize_torrent(db, t_bd)

    assert vf_bd.relative_path == "测试番/Season 01/测试番 S01E05.mkv"
    assert (tmp_path / vf_bd.relative_path).read_bytes() == b"bd"
    assert vf_old.relative_path == "测试番/旧版本/[Web组] Test - 05 [1080p].mkv"
    assert (tmp_path / vf_old.relative_path).read_bytes() == b"web"


def test_active_occupant_not_evicted(db, tmp_path):
    """目标被「活跃」文件占用(防御分支)→ 不动旧文件,新文件跳过整理。"""
    t_old, vf_old, rel_old = _scaffold(db, orig="[A组] Test - 05.mkv")
    (tmp_path / "测试番").mkdir(parents=True)
    (tmp_path / rel_old).write_bytes(b"a")
    organize.organize_torrent(db, t_old)

    t2 = Torrent(subscription_id=t_old.subscription_id, guid="g3", title_raw="y",
                 torrent_url="", status=TorrentStatus.ARCHIVED, parsed_json={})
    db.add(t2); db.flush()
    rel2 = "测试番/[B组] Test - 05.mkv"
    vf2 = VideoFile(torrent_id=t2.id, episode_id=vf_old.episode_id,
                    relative_path=rel2, is_active=True)
    db.add(vf2); db.flush()          # 两个都 active(异常态)
    (tmp_path / rel2).write_bytes(b"b")

    organize.organize_torrent(db, t2)

    assert vf_old.relative_path == "测试番/Season 01/测试番 S01E05.mkv"   # 原地不动
    assert vf2.relative_path == rel2                                      # 跳过未整理
    assert (tmp_path / rel2).exists()


def test_ep_start_renames_to_seasonal_number(db, tmp_path):
    """bangumi 连续编号(第2期 ep_start=13):第 13 话整理成季内序 S02E01(Jellyfin 口径)。"""
    t, vf, rel = _scaffold(db, orig="[组] Test - 13 [1080p].mkv")
    b = t.subscription.bangumi
    b.season_number = 2
    b.ep_start = 13
    ep = db.get(Episode, vf.episode_id)
    ep.number = 13.0
    db.flush()
    (tmp_path / "测试番").mkdir(parents=True)
    (tmp_path / rel).write_bytes(b"data")

    organize.organize_torrent(db, t)

    assert vf.relative_path == "测试番/Season 02/测试番 S02E01.mkv"
    assert (tmp_path / vf.relative_path).exists()


def test_idempotent_already_organized(db, tmp_path):
    """已在 Season 里的文件再整理一次 → 不动(幂等)。"""
    t, vf, _ = _scaffold(db, orig="测试番 S01E05.mkv")
    # 直接把它放到 Season 目标位置
    vf.relative_path = "测试番/Season 01/测试番 S01E05.mkv"
    db.flush()
    (tmp_path / "测试番/Season 01").mkdir(parents=True)
    (tmp_path / vf.relative_path).write_bytes(b"data")

    organize.organize_torrent(db, t)

    assert vf.relative_path == "测试番/Season 01/测试番 S01E05.mkv"
    assert (tmp_path / vf.relative_path).exists()
