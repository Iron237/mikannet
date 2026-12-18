# Mikannet MCP

在运行 Agent 的电脑上启动 stdio 适配器，连接可访问的 Mikannet HTTP 服务。已验证服务端 v0.1.27。工具清单取本地已实现操作与目标实例 OpenAPI 的交集。升级服务或适配器后，重新启动 MCP 客户端连接。

## 接入

需要 Python 3.11 或更高版本。在项目根目录执行：

```sh
python -m venv agent-mcp/.venv
# Linux / macOS
agent-mcp/.venv/bin/python -m pip install -e ./agent-mcp
# Windows PowerShell
agent-mcp/.venv/Scripts/python.exe -m pip install -e ./agent-mcp
```

把对应虚拟环境的 Python 绝对路径填入支持 stdio 的 Agent。下例假设 Mikannet 映射到本机 9000 端口，远程服务器请填写其可信局域网或 VPN 地址。

```json
{
  "mcpServers": {
    "mikannet": {
      "command": "/absolute/path/to/agent-mcp/.venv/bin/python",
      "args": ["-m", "mikannet_mcp.server", "--base-url", "http://127.0.0.1:9000"]
    }
  }
}
```

Codex CLI 也可使用 `codex mcp add mikannet -- <虚拟环境的Python绝对路径> -m mikannet_mcp.server --base-url http://127.0.0.1:9000`。Windows 使用 `.venv/Scripts/python.exe`。可用环境变量 `MIKANNET_BASE_URL` 替代命令行地址。默认连接本机 8008。向启动参数追加 `--read-only` 即可只注册查询工具。适配器通过 stdio 通信，沿用现有 Mikannet 实例的网络访问边界。

## 常用工作流

| 目标 | 工具与调用顺序 |
| --- | --- |
| 新增追番 | `search_anime` → `recommend_subgroups` → `preview_subscription` → `create_subscription`。预览的 `bangumi_id` 使用蜜柑 ID。应用偏好时，将推荐返回的 `release_filter` 中两个字段作为预览参数，并将整个对象放进创建的 `body.release_filter`。规则会固定在此订阅上，可通过 `update_subscription` 修改或传 null 关闭。BD 偏好用于推荐排序。只追新集在创建时传 `backfill: false`。 |
| 管理订阅 | `list_subscriptions` 拿本地 ID，`poll_subscription` 立即轮询，`update_subscription` 传 `body: {"enabled": false}` 停用，或使用 `replace_subscription_source` 换组。 |
| 处理下载异常 | `list_downloads` 分别传 `status: "download_error"` 或 `"submit_failed"`，核对任务后使用 `resume_download` 或 `retry_postprocess`。删除操作的 `delete_files=true` 会影响物理文件。 |
| 按放送时间查番剧库 | 先用 `library_periods` 查看实际入库年份与季度，再调用 `list_library`，例如 `{"year":2026,"quarter":2,"verify_files":false}`。季度 1–4 对应冬、春、夏、秋。只传 `year` 查整年，只传 `quarter` 跨年查同一季度。用 `unknown_date:true` 查看未知年份，另传 `year` 查看该年未知季度。此参数与 `quarter` 互斥。列表用 `period_year`、`period_quarter` 表示筛选所用的首播时间，未知字段为 null。 |
| 区分正式与先行 | `list_library` 中 `eps_official` 是本季正式正片覆盖，`eps_preview` 是先行版覆盖，旧字段 `eps_downloaded` 保留合并计数语义。用 `get_anime` 的 `phase` 查看相应剪辑。 |
| 查明未提交原因 | `scan_history` 的 `result.note` 解释未提交原因。`phase_candidates` 为当前阶段合格的种子数。`resource_strategy` 的 `coverage.missing` 和 `auto.missing` 都指正式缺集，`preview_numbers` 另列先行，`outside_range` 保留待核对的正片文件。 |
| 番剧视频占用 | `storage_usage` 只读统计下载目录中可识别的视频（含旧版本和特典），按文件长度汇总，可识别的硬链接只计一次。首次返回 `status=scanning`，稍后再查。`ready` 返回 `video_bytes`（字节）、`video_count` 和 `measured_at`（Unix 秒）。完整结果缓存五分钟。`partial` 表示有条目不可读（`errors`），`unavailable` 表示目录或挂载不可用。仅使用 `ready` 作为完整用量。 |
| 抢先追更、完结换组 | 新增连载分集订阅默认启用。对已有订阅用 `update_anime_policy` 设置 `auto_best=true`、`auto_mode="follow_archive"`。连载每分钟检查全组 RSS，按匹配订阅的字幕、画质与保存路径下载；完结每六小时按全季覆盖、BD 偏好、编码和修订选择收藏组。用 `scan_history` 查看 `stage`、`collection_group` 与已提交集数。 |
| 查缺和补番 | 从 `list_library` 取本地番剧 ID，调用 `resource_strategy`；`scan_anime` 传 `body: {"mode":"review"}` 生成候选，再用 `scan_status`、`scan_history` 查看结果，`approve_scan` 批准后提交。 |
| 单集弹幕 | `get_anime` 指定 `section: "episodes"`，从 `files[].id` 取视频 ID；调用 `auto_danmaku`。需人工选集时改用 `match_danmaku` 或 `search_danmaku`，确认后用 `save_danmaku`。凭据在 Web 设置里配置。 |
| 多来源弹幕 | 用 `search_danmaku_sources` 传入 `file_id`，可选 `anime`、`episode` 和 B 站或动画疯原始分集页 `reference`。一次链接查询只返回对应平台和本地候选，可将同视频历次的候选一起选入预览。按 `target` 核对平台、集号、版本和时长（秒）。`target.phase=preview` 表示先行剪辑，初次查询仅尝试弹弹play 文件匹配和本地 XML。手动指定集号或链接后核对实际剪辑，整体偏移只能校正固定时间差。候选 `warnings` 提示需核对的差异，`duration_delta` 为来源时长减本地时长，`sources` 给出各平台目录状态。 |
| 预览与保存 | `preview_danmaku_selection` 与 `save_danmaku_selection` 共用参数，如 `{"file_id":7,"body":{"picks":[{"source":"bilibili","id":779775,"shift":1.5}]}}`。ID 使用搜索返回的分集 ID，本地为 0。按来源返回条数和状态，负时间丢弃。先确认预览，再保存同名 XML。选中来源失败或文件已存在时保存返回 409。综合版与其他网络来源互斥。预览可在只读模式调用。 |
| 合集检查 | `danmaku_inventory` 传入本地 `bangumi_id`，按 `next_after_id` 作为下次 `after_id` 分页。仅对 `missing` 的视频发起逐集搜索。`unavailable` 表示视频或同名路径异常。 |
| 管理偏好 | `get_preferences` 查看生效值，之后用 `set_preferences` 提交部分字段，如 `{"body":{"danmaku_auto_download":true}}`。 |

调用 `tools/list` 可读到本实例支持的完整工具及输入 schema。路径、查询参数放在工具输入顶层，JSON 请求体放在 `body`。详情页使用本地 `bangumi_id`，蜜柑搜索结果使用 `mikan_bangumi_id`。

`preview_subscription` 每条返回原始 `episodes_full`、发布阶段 `phase` 和 `episode_coverage`。比较已选正片资源时，使用 `expected_start` 与 `expected_count` 确定规范编号区间，只把所选正片整数集号的 `canonical_numbers` 合并统计。编号没有依据时该字段为 null，可显示原始集号。可传 `episode_offset` 预览当前编辑值，省略时尝试使用该字幕组的已保存偏移。

工具返回 `structuredContent`。成功结果包含 HTTP `status`，有正文时包含 `data`。查询列表默认每页 20 项，最多 100 项。顶层数组在 `data.items`，对象中的列表保留其字段名。按 `pages.<字段>.next_offset` 翻页，值为 null 表示已读完。分页发生在适配器内。后台任务的响应只表示已受理，后续需查询进度。HTTP 失败通过 MCP 的 `isError` 返回。写请求中断时请先查询状态。

## 开发与验证

在装有后端与 MCP 依赖的测试环境执行 `python -m pytest -q agent-mcp/tests`。测试对照 FastAPI 路由和工具 schema，并通过真实 stdio 客户端在临时数据库上验证写入、只读模式与错误反馈。新增功能的同步要求见仓库根目录的 [AGENTS.md](../AGENTS.md)。

工具参数有意变化时，从项目根目录运行 `python agent-mcp/tests/test_contract.py --update`，审阅 `tool-inputs.jsonl` 中的字段、类型、默认值及必填项差异后一起提交。


### 作品形态与章节导航

`list_library` 支持组合 `kind`（tv、web、movie、ova）、`year` 和 `quarter`。`numbered` 表示该作品按分集计算进度。`get_anime` 的可选 `episode_type` 仅筛选 `episodes`，接受 regular、special、credits、trailer、other。旧字段 `type` 保留大类，`chapter_role` 可区分 opening、ending、bonus_ova、bonus_movie 和 mad。`assign_file` 接受具体类型。将 `update_anime_policy` 的 `body.kind` 设为具体形态会保留手动选择；传 auto 后下次元数据同步恢复自动分类。

`search_releases` 可按 `source_category` 原文或 `episode_type` 筛选。动漫花园「季度全集」和 Nyaa「Anime - Raw」属于来源栏目；`chips.ep_type` 和 `chips.chapter_role` 来自发布标题与已知作品形态。混合包返回 `chips.mixed_content=true`，混合包和明确的非视频栏目返回空章节大类。

### 手机播放

用 `get_mobile_playback(file_id)` 获取 `video_url`、`danmaku_hls_url`、`danmaku_stream_url`、`ass_url` 和 `xml_url`，用手机可访问的 Mikannet 服务地址补全相对路径。弹幕相关字段为空表示没有可用的同名 XML。可调用 `auto_danmaku`，或预览并保存所选来源后再次查询。Android 和 iOS 的 VLC 默认使用 `danmaku_hls_url`（60 fps HLS 点播，可跳转）。`danmaku_stream_url` 保留为顺序播放的兼容入口。HLS 按请求编码分段，兼容 MP4 则连续输出。两者都使用随包的中文字体。iOS 也可以选择原片加独立 ASS 轨，使用设备字体并支持拖动。原片支持 HTTP Range。桌面 Agent 只查询地址，打开 App 由手机用户点击。

### 手机弹幕播放器

NipaPlay 与 Android 弹弹play概念版默认打开 `video_url` 原片。VLC 仍可选已有同名 XML 的 60 fps 合成点播。

- NipaPlay 的网络设置支持自定义弹弹play API。将 `player_api_url` 补全成完整地址，同时用作自定义 API 和共享媒体库主机，从该库选集可将本地文件 ID 直接绑定到原生弹幕轨。自定义服务只提供本站作品的匹配、详情和弹幕。切回官方 API 后使用客户端官方弹幕服务。
- Android 概念版添加匿名只读 WebDAV 媒体库，地址为 `player_webdav_url`，从库内选集时客户端会读取虚拟同名 XML。网页直接启动原片时使用客户端自身的弹幕功能。
- `get_preferred_danmaku(file_id)` 返回实际来源、条数和各源失败原因。优先匹配 B 站，其次巴哈原版，再退回本地 XML 或弹弹play唯一精确匹配。若都不可用可手动选集。读取 `preferred_xml_url` 不写入 NAS。自动下载保留已有文件。通过 bangumi-data 的同一 bgm.tv 条目标识关联平台标题、播出页与繁体译名。

## 订阅策略与个人记录

- `subscription_page` 支持 page（从 1 开始）、size（1–100）、q、state（all / attention / sleep）、include_internal。服务端分页后仍有 MCP 输出分页，建议 page_size 与 size 传相同值。用 `subscription_detail` 按 sub_id 获取完整规则。旧 `list_subscriptions` 保留。
- `update_subscription` 的 body.poll_mode 可为 auto、normal、sleep。手动 `poll_subscription` 可越过休眠并触发下载。删除未获下载器确认时保留记录并返回错误。
- `get_watch_record` 和 `save_watch_record` 使用本地 bangumi_id。写入完整替换，先读取再修改。status 可选想看、在看、看完、搁置、弃番，user_score 为 0–10 或 null，finished_at 用 YYYY-MM-DD。记录由实例共享。
- `annual_report` 输入 year，返回现存订阅及看完作品、季度统计、偏好、awards 和 picks。候选多时用 section=items 分页。`save_nominations` 输入 year 以及 body.picks（奖项名到本地作品整数 ID），完整替换年度提名，仅本地保存。长图由 Web 浏览器渲染。

年度新番片单使用 `annual_report` 的 `section=items`，按 next_offset 取全分页，筛选 period_year 为目标年份的条目，包含本地、自动补全和 BD。library_new 为库内新番总数，library_quarters 为冬春夏秋数量，new 与 quarters 仍统计正式订阅。按 period_quarter 分组，日期未知也保留。Web 在浏览器合成长图，无新增写入接口。
