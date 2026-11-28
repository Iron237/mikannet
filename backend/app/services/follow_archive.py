"""Cross-group catch-up during broadcast and season-wide group selection for the archive."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from sqlalchemy import select

from app.models import AiringStatus, Episode, EpisodeType, Subscription, Torrent, VideoFile
from app.parsers.title_parser import detect_subtitle_tags
from app.services.download_paths import media_file_exists
from app.services.subgroup_recommendation import matches_language, matches_release_filter, preferred_release_filter

MODE = "follow_archive"


def enable_for_new_subscription(db, show):
    existing = select(Subscription.id).where(Subscription.bangumi_id == show.id,
                                             Subscription.mikan_subgroup_id.notin_(("auto", "local"))).limit(1)
    if (show.numbered and show.airing_status == AiringStatus.AIRING and not show.auto_download_disabled
            and db.scalar(existing) is None):
        show.auto_mode = MODE
        show.auto_best = True


def release_key(guid):
    return urlsplit(guid).path.rstrip("/")


def matching_subscription(candidate, subscriptions, finished):
    key = release_key(candidate["guid"])
    if any(key == release_key(guid) for s in subscriptions for guid in s.blocked_guids or []):
        return None
    title = candidate["title"].casefold()
    tags = detect_subtitle_tags(title)
    for sub in sorted(subscriptions, key=lambda s: (s.mikan_subgroup_id != candidate["subgroup_id"], s.id)):
        if sub.exclude_batch and candidate["is_batch"] and not finished:
            continue
        if any(word.casefold() in title for word in sub.exclude_keywords or []):
            continue
        if not matches_release_filter(candidate["resolution"], tags, sub.release_filter or preferred_release_filter()):
            continue
        if not all(matches_language(tags, word) if word in ("简中", "繁中") else word.casefold() in title
                   for word in sub.include_keywords or []):
            continue
        if not finished and not sub.backfill:
            published = candidate.get("published_time")
            created = sub.created_at.replace(tzinfo=timezone.utc).timestamp()
            if published is None or published <= created:
                continue
        return sub
    return None


def publication_time(raw):
    try:
        stamp = datetime.fromisoformat(str(raw).strip().replace("/", "-"))
    except ValueError:
        return None
    return stamp.replace(tzinfo=timezone(timedelta(hours=8))).timestamp() if not stamp.tzinfo else stamp.timestamp()


def collection_group(candidates, show, prefer_bd):
    if not show.eps_total:
        return None
    start = show.ep_start or 1
    season = set(range(start, start + show.eps_total))
    by_group = defaultdict(dict)
    for c in candidates:
        score = (int(prefer_bd and c["source"] == "BD"), c["quality"], c["version"])
        for number in c["episodes"]:
            scores = by_group[c["subgroup_id"]]
            scores[number] = max(scores.get(number, score), score)
    complete = [group for group, scores in by_group.items() if season <= scores.keys()]
    def rank(group):
        scores = [by_group[group][ep] for ep in season]
        return (sum(v[0] for v in scores), min(v[1] for v in scores), sum(v[1] for v in scores),
                sum(v[2] for v in scores), group == show.collection_group_id, group)
    return max(complete, key=rank, default=None)


def collection_needed(db, show, candidates, target, *, apply):
    """Reuse verified on-disk versions, including previously inactive copies."""
    from app.services.postprocess import _apply_version_switch
    if apply:
        show.collection_group_id = target
    wanted = {release_key(c["guid"]) for c in candidates if c["subgroup_id"] == target}
    covered = set()
    episodes = set()
    rows = db.execute(select(Episode, VideoFile, Torrent).join(VideoFile, VideoFile.episode_id == Episode.id)
                      .join(Torrent, Torrent.id == VideoFile.torrent_id)
                      .where(Episode.bangumi_id == show.id, Episode.type == EpisodeType.REGULAR,
                             Torrent.is_preview.is_(False)))
    for ep, file, torrent in rows:
        if not file.probed_at or not media_file_exists(file.relative_path):
            continue
        if file.is_preferred:
            covered.add(ep.number)
        if release_key(torrent.guid) in wanted:
            if apply and (torrent.parsed_json or {}).get("collection_group") != target:
                torrent.parsed_json = {**(torrent.parsed_json or {}), "collection_group": target}
            covered.add(ep.number)
            episodes.add(ep.id)
    if apply:
        for episode_id in episodes:
            _apply_version_switch(db, episode_id)
    return {ep for c in candidates for ep in c["episodes"]} - covered
