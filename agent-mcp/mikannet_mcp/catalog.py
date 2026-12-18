"""Reviewed routing table. Each tool has exactly one fixed upstream operation."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Operation:
    method: str
    path: str
    description: str


def operation(method, path, description):
    return Operation(method, "/api/" + path, description)


TOOLS = {
    "system_version": operation("GET", "system/version", "读取运行版本与依赖版本。"),
    "storage_usage": operation("GET", "system/storage-usage", "读取下载目录内番剧视频的文件数和逻辑字节数。scanning 时稍后再查，仅 ready 表示完整统计。"),
    "system_health": operation("GET", "system/health", "检查应用和下载器连接。"),
    "search_anime": operation("GET", "search", "按番名搜索蜜柑，获取 mikan_bangumi_id。"),
    "recommend_subgroups": operation("GET", "search/bangumi/{mikan_bangumi_id}", "比较追更与补番推荐、画质、语言和覆盖集数。release_filter 是推荐所用的分辨率与字幕语言，可用于预览和创建订阅。可分页读取 subgroups。"),
    "preview_subscription": operation("GET", "search/preview", "预览 RSS 规则及正片集号覆盖依据。可传 episode_offset 预览调整后的集号，同时传 resolution 和 subtitle_language 应用推荐偏好。"),
    "subscription_page": operation("GET", "subscriptions/page", "分页搜索订阅摘要及休眠周期，page 从 1 开始，size 最多 100，state 可选 attention 或 sleep。"),
    "subscription_detail": operation("GET", "subscriptions/{sub_id}", "按本地订阅 ID 读取完整规则和路径。"),
    "get_watch_record": operation("GET", "journal/{bangumi_id}", "查看本地作品的个人观看记录。"),
    "save_watch_record": operation("PUT", "journal/{bangumi_id}", "完整替换个人观看记录。看完且未填日期时默认今天。"),
    "annual_report": operation("GET", "journal/annual/{year}", "查询年度订阅、看完记录及十二项提名。库内新番总数用 library_new，按 items 的 period_year 等于查询年份筛选，按 period_quarter 分季，含本地、BD、自动补全。new 仅统计当年正式订阅的新番，air_date 为首播日，poster 为海报路径。"),
    "save_nominations": operation("PUT", "journal/annual/{year}", "完整替换年度提名，picks 为奖项名到本地作品 ID 的映射，不对外投票。"),
    "list_subscriptions": operation("GET", "subscriptions", "列出订阅、本地 ID、启停状态和最近检查结果。"),
    "create_subscription": operation("POST", "subscriptions", "创建订阅并触发首次轮询。只追新集请传 backfill=false。"),
    "update_subscription": operation("PATCH", "subscriptions/{sub_id}", "修改订阅规则、路径或 enabled。poll_mode 为 auto 自动降频、normal 常规、sleep 休眠。启用且未休眠时会重新检查。"),
    "poll_subscription": operation("POST", "subscriptions/{sub_id}/poll", "立即检查一条订阅；符合规则的新资源可能提交给下载器。"),
    "replace_subscription_source": operation("POST", "subscriptions/{sub_id}/replace-source", "更换字幕组并清空旧源专属的手动选择，保留订阅历史。"),
    "remove_subscription": operation("DELETE", "subscriptions/{sub_id}", "删除单个订阅及相关记录和下载器任务，默认保留物理文件。"),
    "list_downloads": operation("GET", "tasks", "按状态列出下载任务、进度和异常。"),
    "pause_download": operation("POST", "tasks/{task_id}/pause", "暂停一个已提交的下载。"),
    "resume_download": operation("POST", "tasks/{task_id}/resume", "恢复下载或重新提交先前失败的任务。"),
    "retry_postprocess": operation("POST", "tasks/{task_id}/postprocess", "重新入队媒体探测和整理。"),
    "list_library": operation("GET", "bangumi", "列出已入库番剧及本地 bangumi_id。按作品形态 kind、year、quarter 或 unknown_date 筛选；用 library_periods 查可用时间。verify_files=false 只读数据库快照。"),
    "library_periods": operation("GET", "bangumi/periods", "列出库内首播年份、季度与番剧数，包括时间不明的记录。"),
    "list_player_library": operation("GET", "media/local/share/animes", "查询 NipaPlay 共享媒体库所列的番剧。"),
    "list_player_episodes": operation("GET", "media/local/share/animes/{anime_id}", "按本地番剧 ID 查询共享客户端的单集与播放路径，可交给 NipaPlay 使用。"),
    "get_preferred_danmaku": operation("GET", "files/{file_id}/danmaku/preferred", "只读查询原生弹幕，按 B 站、巴哈、本地 XML、精确匹配综合版依次尝试，返回实际来源、条数与各源状态。"),
    "get_mobile_playback": operation("GET", "files/{file_id}/mobile-playback", "查询手机可用的原画串流、已渲染中文的弹幕视频流、ASS 轨与原始 XML 相对地址。原生播放器使用 video_url，player_api_url 用于 NipaPlay，player_webdav_url 用于 Android 概念版。VLC 使用 danmaku_hls_url 播放可跳转的 60 fps 弹幕，danmaku_stream_url 是兼容顺序流。preferred_xml_url 可按优先级动态获取弹幕。以手机可访问的服务地址补全，不启动客户端。"),
    "get_anime": operation("GET", "bangumi/{bangumi_id}", "查询本地番剧详情。episode_type 可筛选章节大类，chapter_role 区分片头、片尾及附篇。在 episodes 中查 file_id（files[].id）。"),
    "library_calendar": operation("GET", "bangumi/calendar/week", "查看已入库番剧的一周放送情况。"),
    "discover_calendar": operation("GET", "discover/calendar", "查看当季番剧放送日历。"),
    "library_issues": operation("GET", "bangumi/resource-issues", "检查缺集、区间外正片、订阅和文件异常。"),
    "resource_strategy": operation("GET", "bangumi/{bangumi_id}/resource-strategy", "查看正式缺集、先行版集号、范围异常、在途与补全策略。"),
    "scan_anime": operation("POST", "bangumi/{bangumi_id}/auto-scan", "启动单部扫描。review 只生成候选，其余模式可能下载资源。"),
    "scan_status": operation("GET", "bangumi/auto-scan/status", "查看智能扫描进度。"),
    "scan_history": operation("GET", "bangumi/{bangumi_id}/auto-history", "查看扫描阶段、可选种子、提交数及 reason/note 决策依据。"),
    "approve_scan": operation("POST", "bangumi/{bangumi_id}/auto-history/{log_id}/approve", "批准一次扫描的候选并提交下载。"),
    "scan_library": operation("POST", "import/library-scan", "扫描媒体目录并登记文件，返回后查询 library_scan_status。"),
    "library_scan_status": operation("GET", "import/library-scan/status", "查看目录扫描进度与结果。"),
    "list_bd_releases": operation("GET", "bd/releases", "列出已登记的 BD 发行。"),
    "get_bd_release": operation("GET", "bd/releases/{release_id}", "查看发行详情和碟片信息。"),
    "unassigned_files": operation("GET", "files/unassigned", "列出尚未关联到分集的视频。"),
    "reprobe_file": operation("POST", "files/{file_id}/reprobe", "重新探测一个视频。"),
    "match_danmaku": operation("GET", "files/{file_id}/danmaku/matches", "获取单个视频的精确匹配或候选、凭据状态及已有 XML。"),
    "search_danmaku": operation("GET", "files/{file_id}/danmaku/search", "按番名和集数搜索弹幕库。"),
    "save_danmaku": operation("POST", "files/{file_id}/danmaku", "将所选 episode_id、shift 的弹幕 XML 保存到视频旁。"),
    "auto_danmaku": operation("POST", "files/{file_id}/danmaku/auto", "已有 XML 保留，缺失时按 B 站、巴哈、精确匹配综合版依次保存正式版弹幕。先行版返回 needs_selection，请按实际剪辑人工核对。"),
    "search_danmaku_sources": operation("GET", "files/{file_id}/danmaku/sources", "按单集查询各平台版本及本地 phase。reference 只查对应原始节目页，可跨次保留候选。先行版需核对实际剪辑，不能按本地集号推断正片分集。"),
    "preview_danmaku_selection": operation("POST", "files/{file_id}/danmaku/preview-selection", "只读预览所选来源，返回实际条数、偏移后时间和失败状态。"),
    "save_danmaku_selection": operation("POST", "files/{file_id}/danmaku/save-selection", "保存已核对的单源或合并 XML。shift 以秒为单位；综合版与独立网络源互斥。"),
    "danmaku_inventory": operation("GET", "files/danmaku/inventory/{bangumi_id}", "只读检查单部番剧或合集的现用视频与同名 XML。按 next_after_id 翻页。"),
    "check_update": operation("GET", "system/update/check", "检查可用版本和更新类型。"),
    "update_status": operation("GET", "system/update/status", "查询升级进度。"),
    "search_releases": operation("GET", "search/multi", "跨来源搜索蜜柑、Nyaa 或动漫花园的发布。可按章节大类 episode_type 和上游栏目 source_category 筛选。"),
    "add_library_anime": operation("POST", "bangumi/from-mikan", "按蜜柑 ID 将作品加入番剧库。"),
    "update_anime_policy": operation("PATCH", "bangumi/{bangumi_id}", "调整该番剧的作品形态（auto 恢复随元数据分类）、季号、集数起点、自动获取和智能下载模式。"),
    "refresh_metadata": operation("POST", "bangumi/{bangumi_id}/refresh-metadata", "刷新单部番剧元数据。"),
    "anime_series": operation("GET", "bangumi/{bangumi_id}/series", "查询关联季、续集与本地库 ID。"),
    "assign_file": operation("POST", "files/{file_id}/assign", "将视频关联到正确的剧集或特典类型。"),
    "activate_file": operation("POST", "files/{file_id}/activate", "切换当前使用的视频版本。"),
    "scan_bd": operation("POST", "bd/scan", "扫描已配置的 BD 目录并更新发行记录。"),
    "bd_scan_status": operation("GET", "bd/scan/status", "查看 BD 扫描结果。"),
    "remove_download": operation("DELETE", "tasks/{task_id}", "从下载器移除该任务并更新记录。delete_files=true 会同时删除数据。"),
    "get_preferences": operation("GET", "config", "读取轮询、资源推荐及自动弹幕偏好。"),
    "set_preferences": operation("PUT", "config", "更新指定的非凭据偏好，未传字段保持原值。"),
}

TEXT = {"type": "string"}
TEXTS = {"type": "array", "items": TEXT}
BOOL = {"type": "boolean"}
RELEASE_FILTER = {
    "type": "object",
    "properties": {
        "resolution": {"type": "string", "minLength": 1, "maxLength": 32},
        "subtitle_language": {"enum": ["简中", "繁中", "不限"]},
    },
    "required": ["resolution", "subtitle_language"],
    "additionalProperties": False,
}
PREFERENCES = {
    "danmaku_auto_download": BOOL, "auto_dl_prefer_bd": BOOL,
    "auto_dl_resolution": {"enum": ["720p", "1080p", "2160p"]},
    "auto_dl_sub_lang": {"enum": ["简中", "繁中", "不限"]},
    "poll_interval_min": {"type": "integer", "minimum": 1},
    "auto_dl_interval_min": {"type": "integer", "minimum": 0},
}


def body(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False, "minProperties": 1}


# REST 中以 dict 接收的业务字段须在这里显式列出。
BODIES = {
    "activate_file": body({"preferred": BOOL}),
    "set_preferences": body(PREFERENCES),
    "add_library_anime": body({"mikan_bangumi_id": {"type": "integer", "minimum": 1}, "title": TEXT}, ["mikan_bangumi_id"]),
    "assign_file": body({"episode_number": {"type": "number", "minimum": 0},
                         "type": {"enum": ["regular", "special", "credits", "trailer", "other", "opening", "ending", "mad", "bonus_ova", "bonus_movie"]}}),
    "update_anime_policy": body({"kind": {"enum": ["tv", "web", "movie", "ova", "auto"]}, "auto_best": BOOL, "auto_download_disabled": BOOL,
                                 "auto_mode": {"enum": ["review", "fill_only", "fill_upgrade", "follow_archive"]},
                                 "ep_start": {"type": "integer", "minimum": 1},
                                 "season_number": {"type": "integer", "minimum": 1}}),
    "update_subscription": body({
        "poll_mode": {"enum": ["auto", "normal", "sleep"]},
        "include_keywords": TEXTS, "exclude_keywords": TEXTS, "pinned_guids": TEXTS,
        "blocked_guids": TEXTS, "exclude_batch": BOOL, "backfill": BOOL, "enabled": BOOL,
        "episode_offset": {"type": "integer"}, "save_path": TEXT, "subgroup_name": TEXT,
        "release_filter": {"anyOf": [RELEASE_FILTER, {"type": "null"}]}}),
    "replace_subscription_source": body({
        "mikan_subgroup_id": {"type": "string", "minLength": 1}, "subgroup_name": TEXT}, ["mikan_subgroup_id"]),
    "scan_anime": body({"mode": {"enum": ["review", "fill_only", "fill_upgrade", "follow_archive"]}}, ["mode"]),
}
