# 🍊 Mikannet

番剧订阅下载管理系统:[蜜柑计划](https://mikanani.me) 订阅 → 自动获取种子 → qBittorrent 下载到 NAS → WebUI 管理 + 手机推送。

- **站内订阅**支持搜索番剧、选择字幕组、配置过滤规则和批量导入蜜柑订阅。在「订阅管理」可按番剧或字幕组搜索，选择「需要处理」查看最近一次读取或提交失败的订阅。
- **虚拟番剧库**:文件保持原始命名持续做种,库视图由数据库渲染(封面墙/年代/制作公司/评分/简介,元数据来自 bgm.tv + TMDB)
- **下载管理**通过 WebSocket 显示实时进度，重新连接后自动核对任务状态。「需处理」集中显示提交失败、下载错误和入库异常的任务，可按任务状态重试。
- **备份恢复**在「设置 → 维护」选择备份文件，预览当前与恢复后的逐表数量，再确认恢复。支持 MikanArr v1 和 Mikannet v2 备份。
- **文件信息**:下载完成自动 ffprobe(分辨率/编码/码率/音轨/字幕轨)
- **智能规则**:v2 修复版自动替换、连载排除合集、补完结老番首选合集、补齐/只追新
- **推送**:Telegram / Server酱 / PushPlus,四类事件独立开关

文档:领域词汇表 [CONTEXT.md](CONTEXT.md) · 架构决策 [docs/adr/](docs/adr/) · 探针结论 [backend/tests/fixtures/PROBE-NOTES.md](backend/tests/fixtures/PROBE-NOTES.md)

## 部署(Docker)

**一键部署**(Windows Docker Desktop 双击 `deploy.bat`;Linux 跑 `./deploy.sh`)与三种部署场景详见 **[DEPLOY.md](DEPLOY.md)**。手动:

```bash
cp .env.example .env   # 填 NAS SMB、代理、TMDB key
docker compose up -d --build
# 在 NAS/本地盘直接跑(本地绑定挂载):
# docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
```

- WebUI: http://localhost:9000(端口见 `.env` 的 `HOST_PORT`)

### 安全边界

- 当前版本未内置账户登录；只应部署在可信局域网或 VPN 内，**不要直接暴露到公网**。
- `data/`、备份 JSON、`.env`、Cookie 和通知/第三方令牌均含隐私信息，不得提交或作为 Issue 附件上传。
- 发布前运行 `python scripts/check_public_repo.py`、后端测试和前端构建；完整清单见 [RELEASING.md](RELEASING.md)。

### 注意事项

- **qBittorrent Host 头校验**:WebUI 内外端口必须一致(compose 已统一 18080)。
- **代理**:国内环境 Mikan/bgm.tv/TMDB/Telegram 基本都需要代理;容器内访问宿主代理用 `host.docker.internal`。
- **`.torrent` 由 app 经代理取回字节再投给 qB**,qB 容器本身不需要代理。

### 迁移到 Docker

容器内路径(`/downloads`、`/config`),数据库记录的都是相对路径。迁移步骤:

1. 停止 compose,把 `./data/` 目录拷到 NAS
2. 修改 `docker-compose.yml` 的 `downloads` 卷:删掉 CIFS `driver_opts`,改为 NAS 本地路径绑定
3. NAS 上 `docker compose up -d`,启动对账会自动校正任务状态


## 番剧库的形态与章节

番剧库支持用作品形态（TV、网络动画、剧场版、OVA / OAD）与首播年份、季度组合查找。详情页按正片、特别篇、OP / ED、预告及其他特典导航。片头 01、片尾 01 与正片 01 分别归档。网络首播的形态由作品元数据提供；WebRip、BDRip 描述的是当前文件的片源。

独立多集 OVA 依条目的总集数计算进度，例如《FLCL》有 6 集本篇。在 TV 条目中标为 OAD 的附篇单独计数。剧场版及未确认分集的 OVA 保留影片版本视图。来源标为「季度全集」的发布可能包含 TV 和 OVA，跨作品合集按文件识别。日期范围不作为一季的覆盖范围。明确的「01–12 + SP」可用于正片补全。历史条目可在刷新元数据后取得新形态；手动设定可通过「恢复自动分类」解除。[Bangumi 章节规范](https://github.com/bangumi/api/blob/master/open-api/v0.yaml) · [蜜柑与动漫国字幕组的 OAD 实例](https://mikanani.me/Home/Bangumi/671) · [动漫花园混合合集](https://share.dmhy.org/topics/list/user_id/691376)

## 番剧库与补全

在番剧库按首播年份和季度筛选，可以叠加标题、连载状态和片源。正式正片与先行剪辑分别计数。「有更新」和资源策略根据正式版实盘覆盖判断。正式章节日期齐全时，播完状态以放送日期为准。

自动扫描先核对阶段、季集号、字幕语言和分辨率，再比较同集已有文件、在途任务和可用种子。开启 BD 优先后，可将 Web 升级为 BD。缺少正式版时，保留先行文件；只有重叠过多的大合集时也会尝试合格的单集资源。扫描历史显示未提交原因。「消息中心 → 正片集号待核对」列出不能归入本季的现有文件。

## 字幕组推荐与单集弹幕

订阅向导及更换订阅源时会按当前目标分辨率和字幕语言比较各组。追更推荐比较近 28 天的正片单集更新数和最近更新日期。补番推荐优先考虑符合偏好的正片覆盖集数，再比较单集发布覆盖、偏好的 BD 版本及最近发布日期。相同集数的修订与多种封装只计一次。偏好在「设置 → 订阅与自动化」调整。

番剧详情中，展开剧集并点击文件旁的「下载弹幕」。默认单选，支持弹弹play站内、弹弹play综合、哔哩哔哩、巴哈姆特动画疯和视频旁已有的 XML。可用番名和集号搜索，也可粘贴 B 站 ep 或动画疯 sn 原始分集页。巴哈可尝试繁体番名。季内编号和连续编号都可能命中，保存前请核对节目、配音版本与时长。动画疯目录提供的时长仅精确到分钟。

预览显示各来源实际取到的条数及偏移后的时间。可为每个来源分别设置偏移，正值延后。导出 XML 的每条弹幕用 `source` 属性保留来源，综合版统一标为 `dandan_combined`。合并会去除不同来源间时间（毫秒）、模式、颜色和正文相同的弹幕。综合版包含社区关联的第三方弹幕，限与本地 XML 合并。出现访问受限、未配置或空弹幕时可重新选择。浏览器可导出新版 XML，保存到视频旁会保留已有文件。「检查本番缺失弹幕」可分页扫描已入库视频的当前版本，并逐集进入选择窗口。原盘目录和独立登记的蓝光特典不参与扫描。

弹弹play需要在「设置 → 网络与元数据 → 弹幕」填写自有的 AppId 和 AppSecret。B 站使用公开分集 XML，数量由平台当前返回的弹幕池决定。动画疯的目录与弹幕访问权限分别判断。参见[弹弹play开发者中心](https://dev.dandanplay.com/)。

新订阅的正式单集首次入库时，按 B 站、巴哈动画疯、弹弹play精确匹配的顺序补齐缺失 XML。前两项可独立使用，综合弹幕需要配置弹弹play凭据。已有文件会保留，版本有歧义时可在「下载弹幕」手动核对。可在设置中关闭自动下载。

在手机上，NipaPlay 和弹弹play概念版默认接收原片。需要自动按上述顺序加载可调节的弹幕时，在单集「手机播放」查看接入地址。NipaPlay 将同一地址填入自定义弹弹play API 与共享媒体库，Android 概念版通过匿名 WebDAV 媒体库选集。播放时读取的 XML 不会覆盖 NAS 文件。

## 网页一键自更新

设置页「更新」区可检查并一键更新,全程自动(下载 → 校验 → 应用 → 重启 → 重连)。架构与权衡详见 **[docs/adr/0005-self-update-architecture.md](docs/adr/0005-self-update-architecture.md)**。两类更新:

- **纯代码**(依赖未变,`base_rev` 相同):下载代码包 → 校验 sha256 → 落可写代码卷 → 原子重指 `current` → 重启;失败由 PID-1 wrapper 自动回滚。
- **完整(换镜像)**(`base_rev` 不同):经 docker socket 启一次性 helper 跑 `docker compose up -d` 换 GHCR 镜像重建容器。

发布流水线 `.github/workflows/release.yml` 在每次 release published 时构建并推送 `ghcr.io/iron237/mikannet:<version>`,并上传 `manifest.json` + 代码包作为 release 资产。

**运维须知 / 信任权衡**:

- **GHCR 包须为 public**:匿名 `docker pull` 与完整更新依赖镜像公开;CI 会尝试自动设为 public,失败则在 GitHub → Packages 手动设置。
- **完整更新需挂 `docker.sock`**:`/var/run/docker.sock` 挂进 app = **宿主 root 等价权限**(与既有 `SYS_ADMIN` 同级)。正式部署模板默认包含该挂载、`/compose` 和动态镜像变量；部署脚本启动后会强制预检。若主动移除这些权限，设置页会在更新前明确阻止完整更新，而不是进入后台后失败。
- **回滚**:纯代码失败自动回滚;完整失败为手动——把 `.env` 的 `MIKANNET_IMAGE_REF` 改回上一个可用 tag 后 `docker compose up -d`(步骤见 ADR-0005)。

## Agent 自动化管理

Mikannet 提供独立的 stdio MCP 服务。Agent 可连接现有实例，管理订阅与下载、查询字幕组推荐、检查媒体库、处理单集弹幕并调整偏好。只读监控可使用 `--read-only`。参见 [MCP 接入与工具说明](agent-mcp/README.md)。

## 架构速览

```
RSS 轮询(APScheduler 15min)
  → 标题解析(anitopy+规则链,语料回归 98%)
  → 过滤(关键词/合集策略)→ 去重(guid/同集版本)
  → 提交 qBittorrent(专属分类,只管自己的任务)
  → tracker 轮询(活动 2s)→ WebSocket 推送进度
  → 完成 → ffprobe 串行队列 → 文件↔剧集映射 → v2 切换 → 入库(ARCHIVED)
  → 事件总线 → 通知(Telegram/Server酱/PushPlus)
```
