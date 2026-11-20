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
| 新增追番 | `search_anime` → `recommend_subgroups` → `preview_subscription` → `create_subscription`。预览接口的 `bangumi_id` 使用蜜柑 ID。创建只追新集的订阅时，在 `body` 传 `backfill: false`。 |
| 管理订阅 | `list_subscriptions` 拿本地 ID，`poll_subscription` 立即轮询，`update_subscription` 传 `body: {"enabled": false}` 停用，或使用 `replace_subscription_source` 换组。 |
| 处理下载异常 | `list_downloads` 分别传 `status: "download_error"` 或 `"submit_failed"`，核对任务后使用 `resume_download` 或 `retry_postprocess`。删除操作的 `delete_files=true` 会影响物理文件。 |
| 查缺和补番 | 从 `list_library` 取本地番剧 ID，调用 `resource_strategy`；`scan_anime` 传 `body: {"mode":"review"}` 生成候选，再用 `scan_status`、`scan_history` 查看结果，`approve_scan` 批准后提交。 |
| 单集弹幕 | `get_anime` 指定 `section: "episodes"`，从 `files[].id` 取视频 ID；调用 `auto_danmaku`。需人工选集时改用 `match_danmaku` 或 `search_danmaku`，确认后用 `save_danmaku`。凭据在 Web 设置里配置。 |
| 多来源弹幕 | 用 `search_danmaku_sources` 传入 `file_id`，可选 `anime`、`episode` 和 B 站或动画疯原始分集页 `reference`。按 `target` 核对 `choices` 中的平台、集号、版本和时长（秒）。候选的 `warnings` 列出季号、集号或时长不一致，`duration_delta` 为来源时长减本地时长（秒），缺少时长时返回 null。`sources` 给出各平台目录状态。 |
| 预览与保存 | `preview_danmaku_selection` 与 `save_danmaku_selection` 共用参数，如 `{"file_id":7,"body":{"picks":[{"source":"bilibili","id":779775,"shift":1.5}]}}`。ID 使用搜索返回的分集 ID，本地为 0。按来源返回条数和状态，负时间丢弃。先确认预览，再保存同名 XML。选中来源失败或文件已存在时保存返回 409。综合版与其他网络来源互斥。预览可在只读模式调用。 |
| 合集检查 | `danmaku_inventory` 传入本地 `bangumi_id`，按 `next_after_id` 作为下次 `after_id` 分页。仅对 `missing` 的视频发起逐集搜索。`unavailable` 表示视频或同名路径异常。 |
| 管理偏好 | `get_preferences` 查看生效值，之后用 `set_preferences` 提交部分字段，如 `{"body":{"danmaku_auto_download":true}}`。 |

调用 `tools/list` 可读到本实例支持的完整工具及输入 schema。路径、查询参数放在工具输入顶层，JSON 请求体放在 `body`。详情页使用本地 `bangumi_id`，蜜柑搜索结果使用 `mikan_bangumi_id`。

工具返回 `structuredContent`。成功结果包含 HTTP `status`，有正文时包含 `data`。查询列表默认每页 20 项，最多 100 项。顶层数组在 `data.items`，对象中的列表保留其字段名。按 `pages.<字段>.next_offset` 翻页，值为 null 表示已读完。分页发生在适配器内。后台任务的响应只表示已受理，后续需查询进度。HTTP 失败通过 MCP 的 `isError` 返回。写请求中断时请先查询状态。

## 开发与验证

在装有后端与 MCP 依赖的测试环境执行 `python -m pytest -q agent-mcp/tests`。测试对照 FastAPI 路由和工具 schema，并通过真实 stdio 客户端在临时数据库上验证写入、只读模式与错误反馈。新增功能的同步要求见仓库根目录的 [AGENTS.md](../AGENTS.md)。

工具参数有意变化时，从项目根目录运行 `python agent-mcp/tests/test_contract.py --update`，审阅 `tool-inputs.jsonl` 中的字段、类型、默认值及必填项差异后一起提交。
