<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { requestNative } from '../native'
import { chapterCategories, chapterRoles, workKinds } from '../classification'
import Icon from '../components/Icon.vue'
import FileTags from '../components/FileTags.vue'
import BdReleases from '../components/BdReleases.vue'
import BdImportWizard from '../components/BdImportWizard.vue'
import SubscribeWizard from '../components/SubscribeWizard.vue'
import EditSubscriptionModal from '../components/EditSubscriptionModal.vue'
import ChangeSourceModal from '../components/ChangeSourceModal.vue'
import WatchRecord from '../components/WatchRecord.vue'
import ResourceStrategyCard from '../components/ResourceStrategyCard.vue'
import DanmakuInventory from '../components/DanmakuInventory.vue'
import DanmakuDialog from '../components/DanmakuDialog.vue'
import MobileWatchPanel from '../components/MobileWatchPanel.vue'
import { useCompactLayout } from '../useCompactLayout'
import MobilePlaybackDialog from '../components/MobilePlaybackDialog.vue'
import { mobilePlatform, mobilePlayerLink, preferredMobilePlayer } from '../mobilePlayer'
import MediaPlayerModal from '../components/MediaPlayerModal.vue'
import FileBrowserModal from '../components/FileBrowserModal.vue'

const route = useRoute()
const router = useRouter()
const b = ref(null)
const loadError = ref('')
const phase = ref(null)          // 当前查看阶段:'official' | 'preview'(null=让后端选默认)
const reorgMsg = ref('')
const expanded = ref(new Set())
const showWizard = ref(false)
const confirmRemove = ref(false)
const removeFiles = ref(false)
const removing = ref(false)
const editSub = ref(null)        // 正在编辑的订阅(augmented for EditSubscriptionModal)
const changeSub = ref(null)      // 正在原子更换来源的订阅
const delSub = ref(null)         // 待删订阅 { id, name }
const delSubFiles = ref(false)
const anidbMsg = ref('')
const anidbBusy = ref(false)
let mounted = true
const resourceCard = ref(null)
// 文件管理
const inventory = ref(null)
const opMsg = ref('')
const fileBusy = ref(0)          // 正在操作的文件 id
const fileEdit = ref(null)       // 正在归位编辑的文件 id
const editForm = ref({ type: 'regular', number: '' })
const delFile = ref(null)        // 待删文件
const delFileDisk = ref(false)
const playerFile = ref(null)
const compact = useCompactLayout()
const managing = ref(false)
const managementOpened = ref(false)
function openManagement() {
  managing.value = true
  managementOpened.value = true
}
const platform = mobilePlatform()
const mobileFile = ref(null)
function playFile(file, number = null) {
  if (!platform) return nativePlay(file)
  if (!file?.stream_url) return
  playerFile.value = null
  mobileFile.value = { file, number }
  const player = preferredMobilePlayer(platform)
  if (player && player !== 'nipaplay' && (player === 'dandan' ? file.mobile_playback?.video_url : file.mobile_playback?.ass_url)) {
    const url = mobilePlayerLink(platform, file.mobile_playback, player)
    if (url) window.location.assign(url)
  }
}
function selectMobileDanmaku() {
  danmaku.value = mobileFile.value
  mobileFile.value = null
}
function mobileWebPlay() {
  playerFile.value = mobileFile.value.file
  mobileFile.value = null
}
function episodeFile(ep) {
  const available = ep.files.filter(f => f.stream_url && f.exists !== false)
  return available.find(f => f.preferred) || available[0] || ep.files[0]
}
function savedDanmaku(id) {
  inventory.value?.markSaved(id)
  if (platform) load()
}
const danmaku = ref(null)
const browserOpen = ref(false)
const browserPath = ref('')

const workIcons = { tv: 'tv', web: 'tv', movie: 'film', ova: 'disc' }
const chapterFilter = ref('')
const availableTypes = computed(() => [...new Set((b.value?.episodes || []).map(ep => ep.type))])
const visibleEpisodes = computed(() => (b.value?.episodes || []).filter(
  ep => !chapterFilter.value || ep.type === chapterFilter.value))
watch([() => route.params.id, phase], () => { chapterFilter.value = '' })
watch(availableTypes, types => {
  if (!types.includes(chapterFilter.value)) chapterFilter.value = ''
})
// 正片导入向导
const importReleases = ref(null)   // 非空 = 打开向导(传入的发行数组)
async function onImported() {
  importReleases.value = null
  await load()
  resourceCard.value?.load()
}
const EP_TYPE_OPTS = Object.entries(chapterRoles)
const epStatus = {
  missing: ['未下载', ''], scheduled: ['待放送', 'blue'], pending: ['等待中', 'blue'], downloading: ['下载中', 'accent'],
  completed: ['待入库', 'blue'], archived: ['已入库', 'green'],
  download_error: ['错误', 'red'], submit_failed: ['失败', 'red'],
}

const realSubs = computed(() => (b.value?.subscriptions || []))

// 系列导航条(bgm.tv 系列链,懒加载,失败静默;首次构建数秒,后端 6h 缓存)
const series = ref([])
async function loadSeries() {
  const id = String(route.params.id)
  try {
    const result = await api.get(`/api/bangumi/${id}/series`)
    if (String(route.params.id) === id) series.value = result
  } catch {
    if (String(route.params.id) === id) series.value = []
  }
}

function epTitle(ep) {
  if (ep.type === 'regular') return `第 ${ep.number ?? '?'} 话`
  const label = chapterRoles[ep.chapter_role || ep.type] || ep.type
  return ep.number != null ? `${label} ${ep.number}` : label
}

function fmtTime(iso) {
  if (!iso) return ''
  try { return new Date(iso).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) }
  catch { return iso }
}

let loadSequence = 0
async function load() {
  const request = ++loadSequence
  const id = String(route.params.id)
  const q = phase.value ? `?phase=${phase.value}` : ''
  const result = await api.get(`/api/bangumi/${id}${q}`)
  if (String(route.params.id) !== id || request !== loadSequence) return
  b.value = result
  phase.value = b.value.phase          // 首次由后端定默认阶段,之后保持用户选择
}

// 先行 / 正式 分段切换:切阶段后重新拉取该阶段的剧集与文件
async function switchPhase(p) {
  if (p === phase.value) return
  phase.value = p
  try { await load() }
  catch (error) {
    if (phase.value === p) {
      phase.value = b.value?.phase
      loadError.value = error.message
    }
  }
}

const markingPhase = ref(false)
async function markPhaseAll(target) {
  const label = target === 'preview' ? '先行' : '正式'
  if (!window.confirm(`将《${b.value.title}》现有全部种子归为${label}版，并重新选择同集的播放版本？`)) return
  markingPhase.value = true
  opMsg.value = ''
  try {
    const r = await api.post(`/api/bangumi/${b.value.id}/mark-phase`, { phase: target })
    opMsg.value = `已把 ${r.updated} 个种子标为${target === 'preview' ? '先行' : '正式'}`
      + (r.fixed_airing ? ',并把误判的已完结纠回连载中' : '')
    phase.value = target
    await load()
  } catch (e) { opMsg.value = e.message }
  finally { markingPhase.value = false }
}

// 重新整理:把先行种子归入「先行版/」目录(后台串行,仅下载器托管的种子)
async function reorganize() {
  reorgMsg.value = '整理中…'
  try {
    const r = await api.post(`/api/bangumi/${b.value.id}/reorganize`, {})
    reorgMsg.value = r.torrents
      ? `已提交整理 ${r.torrents} 个种子(后台执行,稍后刷新查看)` : '没有可整理的下载器种子'
  } catch (e) { reorgMsg.value = e.message }
}

// ---- 文件管理 ----
function startFileEdit(f, ep) {
  fileEdit.value = f.id
  editForm.value = { type: ep?.chapter_role || ep?.type || 'regular', number: ep?.number ?? '' }
}
async function saveFileEdit(f) {
  fileBusy.value = f.id; opMsg.value = ''
  try {
    await api.post(`/api/files/${f.id}/assign`, {
      type: editForm.value.type,
      episode_number: editForm.value.number === '' ? null : Number(editForm.value.number),
    })
    fileEdit.value = null
    await load()
  } catch (e) { opMsg.value = e.message } finally { fileBusy.value = 0 }
}
async function unassignFile(f) {
  fileBusy.value = f.id; opMsg.value = ''
  try { await api.post(`/api/files/${f.id}/unassign`, {}); await load() }
  catch (e) { opMsg.value = e.message } finally { fileBusy.value = 0 }
}
async function reprobeFile(f) {
  fileBusy.value = f.id; opMsg.value = ''
  try { await api.post(`/api/files/${f.id}/reprobe`, {}); await load() }
  catch (e) { opMsg.value = e.message } finally { fileBusy.value = 0 }
}

// 默认交互走 Windows：播放交给系统默认播放器，定位交给资源管理器。
// url 为空时弹出路径配置引导；网页播放器/文件管理只作为备用。
function native(url) { requestNative(url) }
async function prepareDanmaku(file) {
  try {
    const result = await api.post(`/api/files/${file.id}/danmaku/auto`)
    const messages = { needs_selection: '弹幕需要手动选集，可点击「下载弹幕」。',
      unconfigured: '弹弹play综合源需要先在设置中填写凭据。', empty: '这集暂无可用弹幕。' }
    if (result.status === 'saved') opMsg.value = `已自动保存 ${result.count} 条弹幕。`
    else if (messages[result.status]) opMsg.value = messages[result.status]
  } catch (e) { opMsg.value = '自动弹幕：' + e.message }
}
function nativePlay(file) {
  native(file.play_url)
  if (file.play_url) prepareDanmaku(file)
}
function webPlay(file) {
  if (file?.stream_url) {
    playerFile.value = file
    prepareDanmaku(file)
  }
}
function browseFile(file) {
  const parts = (file?.path || '').split('/')
  parts.pop()
  browserPath.value = parts.join('/')
  browserOpen.value = true
}
// 番剧外链
const bgmUrl = computed(() => b.value?.bgmtv_subject_id
  ? `https://bgm.tv/subject/${b.value.bgmtv_subject_id}` : null)
const moegirlUrl = computed(() => b.value?.title
  ? `https://zh.moegirl.org.cn/${encodeURIComponent(b.value.title)}` : null)
async function confirmDelFile() {
  const f = delFile.value
  opMsg.value = ''
  try {
    await api.delete(`/api/files/${f.id}?delete_disk=${delFileDisk.value}`)
    delFile.value = null; delFileDisk.value = false
    await load()
  } catch (e) { opMsg.value = e.message }
}

function toggleExpand(id) {
  if (id == null) return
  expanded.value.has(id) ? expanded.value.delete(id) : expanded.value.add(id)
  expanded.value = new Set(expanded.value)
}

const retrying = ref(null)   // 重试中的 torrent_id(防连点)
async function retryTask(ep) {
  if (!ep.torrent_id) return
  retrying.value = ep.torrent_id
  opMsg.value = ''
  try {
    const action = ep.status === 'completed' ? 'postprocess' : 'resume'
    await api.post(`/api/tasks/${ep.torrent_id}/${action}`)
    await load()
  } catch (e) { opMsg.value = e.message }
  finally { retrying.value = null }
}

async function doRemove() {
  removing.value = true
  try {
    await api.delete(`/api/bangumi/${b.value.id}?delete_files=${removeFiles.value}`)
    router.push('/')
  } catch (e) {
    opMsg.value = e.message
    removing.value = false
  }
}

const savingSeason = ref(false)
async function saveSeason() {
  savingSeason.value = true
  try { await api.patch(`/api/bangumi/${b.value.id}`, { season_number: b.value.season_number }) }
  finally { savingSeason.value = false }
}

const savingEpStart = ref(false)
async function saveEpStart() {
  savingEpStart.value = true
  try {
    await api.patch(`/api/bangumi/${b.value.id}`, { ep_start: b.value.ep_start })
    await load()   // 剧集占位区间随 ep_start 变化,重载
  } finally { savingEpStart.value = false }
}

// 形态手动覆盖(始终优先):元数据把电影/OVA 误判成 TV 时,一键改正,详情页布局随之切换
async function saveKind(kind) {
  await api.patch(`/api/bangumi/${b.value.id}`, { kind })
  await load()
}

async function toggleSub(s) {
  await api.patch(`/api/subscriptions/${s.id}`, { enabled: !s.enabled })
  await load()
}

function openEdit(s) {
  // 补齐 EditSubscriptionModal 需要的番剧上下文字段
  editSub.value = {
    ...s, bangumi_title: b.value.title, mikan_bangumi_id: b.value.mikan_bangumi_id,
    bangumi_eps_total: b.value.eps_total,
  }
}

async function confirmDelSub() {
  await api.delete(`/api/subscriptions/${delSub.value.id}?delete_files=${delSubFiles.value}`)
  delSub.value = null; delSubFiles.value = false
  await load()
}

async function syncAnidb() {
  anidbBusy.value = true; anidbMsg.value = ''
  try {
    const r = await api.post(`/api/bangumi/${b.value.id}/sync-anidb`, {})
    anidbMsg.value = r.ok
      ? (r.reason === 'cached' ? 'AniDB:24h 内已同步(缓存)'
         : `AniDB:已同步 ${r.episodes ?? 0} 集 · 形态 ${r.kind ?? ''}`)
      : (r.reason === 'no_match' ? 'AniDB:未匹配到该番剧(可手动绑定 aid)' : `AniDB:${r.reason}`)
    await load()
  } catch (e) { anidbMsg.value = e.message }
  finally { anidbBusy.value = false }
}

async function initialize() {
  managing.value = false
  managementOpened.value = false
  mobileFile.value = null
  b.value = null
  phase.value = null
  series.value = []
  loadError.value = ''
  expanded.value = new Set()
  try {
    await load()
  } catch (e) { loadError.value = e.message }
}

watch(() => (!compact.value || managementOpened.value) && b.value?.id, id => {
  if (id) loadSeries()
})
onMounted(initialize)
watch(() => route.params.id, (id, oldId) => {
  if (oldId !== undefined && id !== oldId) initialize()
})
onUnmounted(() => { mounted = false })
</script>

<template>
  <div v-if="loadError" class="page">
    <div class="card load-error">
      <Icon name="alert" :size="18" />
      <span>番剧详情加载失败:{{ loadError }}</span>
      <button class="btn sm" @click="initialize"><Icon name="refresh" :size="13" /> 重试</button>
    </div>
  </div>
  <div v-else-if="b">
    <div v-if="compact" class="page watch-page">
      <div class="watch-nav" role="group" aria-label="详情视图">
        <button class="btn" :aria-pressed="!managing" @click="managing = false"><Icon name="play" :size="15" /> 观看</button>
        <button class="btn" :aria-pressed="managing" @click="openManagement"><Icon name="settings" :size="15" /> 资料与管理</button>
      </div>
      <MobileWatchPanel v-show="!managing" :key="b.id + '-' + b.phase" :bangumi="b" :episode-file="episodeFile"
                        :episode-title="epTitle" :switching="phase !== b.phase" @phase="switchPhase" @play="playFile" />
      <WatchRecord :key="b.id" :id="b.id" :total="b.eps_total" />
    </div>
    <template v-if="!compact || managementOpened">
    <div v-show="!compact || managing" class="hero" :style="b.backdrop ? { backgroundImage: `url(${b.backdrop})` } : {}">
      <div class="hero-inner page">
        <img v-if="b.poster" :src="b.poster" :alt="b.title" class="hero-poster" />
        <div class="hero-info">
          <h1>{{ b.title }}</h1>
          <div class="muted" v-if="b.title_original">{{ b.title_original }}</div>
          <div class="row" style="margin-top: 10px; flex-wrap: wrap;">
            <span class="tag accent kind"><Icon :name="workIcons[b.kind] || 'tv'" :size="13" /> {{ workKinds[b.kind] || b.kind }}</span>
            <span v-if="b.season" class="tag">{{ b.season }}</span>
            <span v-if="b.studio" class="tag">{{ b.studio }}</span>
            <span v-if="b.eps_total" class="tag">全 {{ b.eps_total }} 话</span>
            <span class="tag" :class="b.airing_status === 'airing' ? 'green' : ''">
              {{ b.airing_status === 'airing' ? '连载中' : '已完结' }}
            </span>
            <span v-if="b.score" class="tag accent"><Icon name="star" :size="12" /> {{ b.score }}</span>
            <a v-if="bgmUrl" :href="bgmUrl" target="_blank" rel="noopener" class="tag ext-link">
              <Icon name="external" :size="12" /> Bangumi
            </a>
            <a v-if="b.mikan_url" :href="b.mikan_url" target="_blank" rel="noopener" class="tag ext-link"
               title="在蜜柑计划打开该番剧页面">
              <Icon name="external" :size="12" /> 蜜柑
            </a>
            <a :href="moegirlUrl" target="_blank" rel="noopener" class="tag ext-link"
               title="按中文名跳转萌娘百科,不存在则落到搜索/创建页">
              <Icon name="external" :size="12" /> 萌娘百科
            </a>
          </div>
          <p class="summary muted" v-if="b.summary">{{ b.summary }}</p>
          <div class="row" style="margin-top: 12px; gap: 8px; align-items: center; flex-wrap: wrap;">
            <span class="muted" style="font-size: 12.5px;">形态</span>
            <select class="input" aria-label="作品形态" :value="b.kind" @change="saveKind($event.target.value)">
              <option v-for="(label, value) in workKinds" :key="value" :value="value">{{ label }}</option>
            </select>
            <button v-if="b.kind_manual" class="btn sm" @click="saveKind('auto')" title="下次同步时采用元数据的形态">恢复自动分类</button>
            <span class="muted" style="font-size: 12.5px; margin-left: 6px;">Jellyfin 季号 Season</span>
            <input type="number" min="0" class="input" style="width: 64px;"
                   v-model.number="b.season_number" @change="saveSeason" />
            <span class="muted" style="font-size: 12px;">
              {{ savingSeason ? '保存中…' : '整理重命名用(SxxExx)' }}
            </span>
            <span class="muted" style="font-size: 12.5px; margin-left: 6px;"
                  title="bangumi 章节首话编号:续作常从上季续数(第2期 13-25 → 填13),字幕组发布随此编号">
              首话编号</span>
            <input type="number" min="1" class="input" style="width: 64px;"
                   v-model.number="b.ep_start" @change="saveEpStart" />
            <span v-if="savingEpStart" class="muted" style="font-size: 12px;">保存中…</span>
          </div>
          <div class="row" style="margin-top: 14px; flex-wrap: wrap;">
            <button class="btn" :disabled="anidbBusy" @click="syncAnidb">
              <Icon name="refresh" /> {{ anidbBusy ? '同步中…' : '同步 AniDB 剧集' }}
            </button>
            <button class="btn danger" @click="confirmRemove = true"><Icon name="trash" /> 移除番剧</button>
          </div>
          <div v-if="anidbMsg" class="muted" style="margin-top: 8px; font-size: 12px;">{{ anidbMsg }}</div>
        </div>
      </div>
    </div>

    <div v-show="!compact || managing" class="page">
      <!-- 系列导航条(bgm.tv 系列链,按放送顺序):当前部高亮;已入库跳详情,未入库去订阅 -->
      <div v-if="series.length" class="series-bar">
        <span class="muted" style="font-size: 12.5px; flex-shrink: 0;">系列</span>
        <template v-for="s in series" :key="s.subject_id">
          <span v-if="s.current" class="series-item on" :title="s.title">{{ s.label }}<small v-if="s.kind && s.kind !== 'tv'"> · {{ workKinds[s.kind] }}</small></span>
          <RouterLink v-else :to="s.local_id ? `/bangumi/${s.local_id}`
                        : `/search?searchstr=${encodeURIComponent(s.title)}`"
                      class="series-item" :class="{ ghost: !s.local_id }"
                      :title="s.title + (s.local_id ? '(已入库)' : '(未入库,点击去订阅)')">
            {{ s.label }}<small v-if="s.kind && s.kind !== 'tv'"> · {{ workKinds[s.kind] }}</small>
          </RouterLink>
        </template>
      </div>

      <WatchRecord v-if="!compact" :key="b.id" :id="b.id" :total="b.eps_total" />
      <ResourceStrategyCard ref="resourceCard" :bangumi="b"
                            @add-subscription="showWizard = true"
                            @change-source="changeSub = $event"
                            @changed="load" />

      <!-- 订阅源详情 -->
      <div class="page-title">订阅源 <span class="muted" style="font-size: 13px; font-weight: 400;">{{ realSubs.length }} 个</span></div>
      <div v-if="!realSubs.length" class="muted" style="margin-bottom: 18px;">还没有订阅源 — 点「添加订阅」选字幕组</div>
      <div v-for="s in realSubs" :key="s.id" class="card sub-card">
        <div class="row" style="flex-wrap: wrap;">
          <Icon :name="s.is_local ? 'folder' : 'rss'" :size="16" class="muted" />
          <strong>{{ s.subgroup_name || s.mikan_subgroup_id }}</strong>
          <span v-if="s.is_local" class="tag">本地导入</span>
          <template v-else>
            <span class="health" :class="s.last_poll_ok ? 'ok' : 'bad'"
                  :title="s.last_poll_ok ? 'RSS 正常' : (s.last_poll_error || 'RSS 异常')"></span>
            <span class="tag" :class="s.enabled ? 'green' : ''">{{ s.enabled ? '启用中' : '已停用' }}</span>
          </template>
          <div class="spacer" />
          <template v-if="!s.is_local">
            <button class="btn sm" @click="toggleSub(s)">
              <Icon :name="s.enabled ? 'pause' : 'play'" :size="13" /> {{ s.enabled ? '停用' : '启用' }}
            </button>
            <button class="btn sm" @click="changeSub = s"><Icon name="refresh" :size="13" /> 更换来源</button>
            <button class="btn sm" @click="openEdit(s)"><Icon name="edit" :size="13" /> 编辑</button>
            <button class="btn sm danger" @click="delSub = { id: s.id, name: s.subgroup_name }">
              <Icon name="trash" :size="13" /> 删除
            </button>
          </template>
        </div>
        <div class="row sub-meta" style="flex-wrap: wrap;">
          <span class="tag">{{ s.backfill ? '补齐历史' : '只追新' }}</span>
          <span class="tag">{{ s.exclude_batch ? '排除合集' : '允许合集' }}</span>
          <span v-for="k in s.include_keywords" :key="'i' + k" class="tag green">+{{ k }}</span>
          <span v-for="k in s.exclude_keywords" :key="'e' + k" class="tag red">−{{ k }}</span>
          <span v-if="s.episode_offset" class="tag">偏移 {{ s.episode_offset }}</span>
          <div class="spacer" />
          <span v-if="!s.is_local && s.last_checked_at" class="muted" style="font-size: 11.5px;">
            <Icon name="clock" :size="12" /> {{ fmtTime(s.last_checked_at) }}
          </span>
        </div>
        <div v-if="!s.is_local && !s.last_poll_ok && s.last_poll_error" class="muted err">{{ s.last_poll_error }}</div>
      </div>

      <!-- 剧集 -->
      <div class="row" style="margin-top: 22px; align-items: center; flex-wrap: wrap; gap: 10px;">
        <div class="page-title" style="margin: 0;">{{ b.numbered ? '剧集' : '剧集 / 特典' }}</div>
        <!-- 先行 / 正式 分段切换:仅当存在先行内容时出现 -->
        <div v-if="b.has_preview" class="seg">
          <button class="seg-btn" :class="{ on: phase === 'official' }" @click="switchPhase('official')">正式</button>
          <button class="seg-btn" :class="{ on: phase === 'preview' }" @click="switchPhase('preview')">先行</button>
        </div>
        <div class="spacer" />
        <span v-if="phase === 'preview' && b.air_date" class="muted" style="font-size: 12px;">
          <Icon name="clock" :size="12" /> 官方开播 {{ b.air_date }}
        </span>
        <details class="phase-tools">
          <summary>阶段管理</summary>
        <button v-if="b.has_preview" class="btn sm" title="把先行种子归入「先行版/」目录(后台整理,仅下载器托管的种子)"
                @click="reorganize"><Icon name="folder-in" :size="13" /> 整理先行版</button>
        <!-- 整番归阶段兜底:自动判定失手(上季度先行放送等)时手动一键改 -->
        <button class="btn sm" :disabled="markingPhase"
                :title="phase === 'preview'
                  ? '把这部番现有全部内容改标为正式(误标先行时用)'
                  : '把这部番现有全部内容改标为先行(官方未开播、看的是先行放送时用;会顺带纠正误判的已完结)'"
                @click="markPhaseAll(phase === 'preview' ? 'official' : 'preview')">
          <Icon name="refresh" :size="13" />
          {{ markingPhase ? '处理中…' : (phase === 'preview' ? '全部标为正式' : '全部标为先行') }}
        </button>
        </details>
      </div>
      <p v-if="phase === 'preview'" class="muted" style="font-size: 12px; margin: 6px 0 12px;">
        先行版单独计数。剪辑、时长和集号可能与正式版不同。
      </p>
      <p v-if="reorgMsg" class="muted" style="font-size: 12px; margin-bottom: 10px;">{{ reorgMsg }}</p>
      <DanmakuInventory ref="inventory" :key="b.id" :bangumi-id="b.id" @select="file => danmaku = { file }" />
      <p v-if="opMsg" class="op-msg">{{ opMsg }}</p>
      <label v-if="availableTypes.length > 1" class="chapter-nav">章节类型
        <select v-model="chapterFilter" class="input">
          <option value="">全部章节</option>
          <option v-for="type in availableTypes" :key="type" :value="type">{{ chapterCategories[type] }}</option>
        </select>
      </label>
      <div v-if="!b.episodes.length" class="muted">还没有剧集记录</div>
      <div v-for="ep in visibleEpisodes" :key="(ep.type) + '-' + (ep.id ?? ep.number)" class="card ep-row"
           :class="{ missing: ep.status === 'missing' }">
        <div class="row chapter-row" @click="toggleExpand(ep.id)">
          <strong class="ep-num">{{ epTitle(ep) }}</strong>
          <span v-if="ep.title" class="muted ep-title">{{ ep.title }}</span>
          <span v-if="ep.air_date" class="muted" style="font-size: 11.5px; flex-shrink: 0;"
                :title="'放送日 ' + ep.air_date">{{ ep.air_date.slice(5) }}</span>
          <span class="tag" :class="epStatus[ep.status]?.[1]">{{ epStatus[ep.status]?.[0] ?? ep.status }}</span>
          <span v-if="ep.version > 1" class="tag accent">v{{ ep.version }}</span>
          <div class="spacer" />
          <button v-if="['download_error', 'submit_failed', 'completed'].includes(ep.status) && ep.torrent_id"
                  class="btn xs" :disabled="retrying === ep.torrent_id"
                  :title="ep.status === 'completed' ? '重新执行媒体探测与入库' : '重新提交或恢复该集下载'"
                  @click.stop="retryTask(ep)">
            <Icon name="refresh" :size="12" /> {{ ep.status === 'completed' ? '重试入库' : '重试下载' }}
          </button>
          <template v-if="ep.files.length">
            <button class="btn xs primary" :disabled="!episodeFile(ep).stream_url && !!platform" :title="platform ? '用手机播放器观看' : '使用 Windows 默认播放器'" @click.stop="playFile(episodeFile(ep), ep.type === 'regular' ? ep.number : null)">
              <Icon name="play" :size="12" /> {{ platform ? '手机播放' : '本机播放' }}
            </button>
            <button v-if="!platform" class="btn xs" title="在 Windows 文件资源管理器中定位文件" @click.stop="native(ep.files[0].reveal_url)">
              <Icon name="folder-open" :size="12" /> 打开位置
            </button>
          </template>
          <span class="muted" style="font-size: 12px;" v-if="ep.files.length">{{ ep.files.length }} 个文件</span>
          <Icon v-if="ep.files.length" :name="expanded.has(ep.id) ? 'chevron-down' : 'chevron-right'" :size="15" class="muted" />
        </div>
        <div v-if="expanded.has(ep.id) && ep.files.length" class="files">
          <div v-for="f in ep.files" :key="f.id" class="file">
            <FileTags :file="f" :show-path="true" />
            <div class="file-ops">
              <button class="btn xs primary" :disabled="!f.stream_url && !!platform" :title="platform ? '用手机播放器观看' : '使用 Windows 默认播放器'" @click="playFile(f, ep.type === 'regular' ? ep.number : null)"><Icon name="play" :size="12" /> {{ platform ? '手机播放' : '本机播放' }}</button>
              <button v-if="!platform" class="btn xs" title="在 Windows 文件资源管理器中定位文件" @click="native(f.reveal_url)"><Icon name="folder-open" :size="12" /> 打开位置</button>
              <button type="button" class="btn xs" :disabled="f.exists === false" @click="danmaku = { file: f, number: ep.type === 'regular' ? ep.number : null }">下载弹幕</button>
              <button class="btn xs" title="浏览器兼容备用播放" @click="webPlay(f)"><Icon name="external" :size="12" /> 网页备用</button>
              <button class="btn xs" title="网页内浏览媒体目录" @click="browseFile(f)"><Icon name="folder" :size="12" /> 网页管理</button>
              <button class="btn xs" :disabled="fileBusy === f.id" @click="reprobeFile(f)"><Icon name="refresh" :size="12" /> 重探测</button>
              <button class="btn xs" @click="startFileEdit(f, ep)"><Icon name="folder-in" :size="12" /> 归位/改类型</button>
              <button class="btn xs" :disabled="fileBusy === f.id" @click="unassignFile(f)">移出</button>
              <button class="btn xs danger" @click="delFile = f"><Icon name="trash" :size="12" /> 删除</button>
            </div>
            <div v-if="fileEdit === f.id" class="file-edit row">
              <select class="input" v-model="editForm.type" style="width: 96px;">
                <option v-for="o in EP_TYPE_OPTS" :key="o[0]" :value="o[0]">{{ o[1] }}</option>
              </select>
              <input class="input" type="number" v-model="editForm.number" placeholder="集号(正片必填)" style="width: 140px;" />
              <button class="btn xs primary" :disabled="fileBusy === f.id" @click="saveFileEdit(f)">保存</button>
              <button class="btn xs" @click="fileEdit = null">取消</button>
            </div>
          </div>
        </div>
      </div>

      <!-- 影片 / 其他文件 -->
      <template v-if="b.unmapped_files && b.unmapped_files.length">
        <div class="page-title" style="margin-top: 22px;">
          {{ b.numbered ? '其他文件' : '影片 / 版本' }}
          <span class="muted" style="font-size: 12px; font-weight: 400;">
            {{ b.numbered ? '(已识别但未匹配到具体集 — 剧场版/合集/命名异常)' : '(影片本体与各版本)' }}
          </span>
        </div>
        <div v-for="f in b.unmapped_files" :key="'u' + f.id" class="card file unmapped">
          <FileTags :file="f" :show-path="true" />
          <div class="file-ops">
            <button class="btn xs primary" :disabled="!f.stream_url && !!platform" :title="platform ? '用手机播放器观看' : '使用 Windows 默认播放器'" @click="playFile(f)"><Icon name="play" :size="12" /> {{ platform ? '手机播放' : '本机播放' }}</button>
            <button v-if="!platform" class="btn xs" title="在 Windows 文件资源管理器中定位文件" @click="native(f.reveal_url)"><Icon name="folder-open" :size="12" /> 打开位置</button>
            <button type="button" class="btn xs" :disabled="f.exists === false" @click="danmaku = { file: f, number: null }">下载弹幕</button>
            <button class="btn xs" title="浏览器兼容备用播放" @click="webPlay(f)"><Icon name="external" :size="12" /> 网页备用</button>
            <button class="btn xs" title="网页内浏览媒体目录" @click="browseFile(f)"><Icon name="folder" :size="12" /> 网页管理</button>
            <button class="btn xs" :disabled="fileBusy === f.id" @click="reprobeFile(f)"><Icon name="refresh" :size="12" /> 重探测</button>
            <button class="btn xs" @click="startFileEdit(f)"><Icon name="folder-in" :size="12" /> 归位到集</button>
            <button class="btn xs danger" @click="delFile = f"><Icon name="trash" :size="12" /> 删除</button>
          </div>
          <div v-if="fileEdit === f.id" class="file-edit row">
            <select class="input" v-model="editForm.type" style="width: 96px;">
              <option v-for="o in EP_TYPE_OPTS" :key="o[0]" :value="o[0]">{{ o[1] }}</option>
            </select>
            <input class="input" type="number" v-model="editForm.number" placeholder="集号(正片必填)" style="width: 140px;" />
            <button class="btn xs primary" :disabled="fileBusy === f.id" @click="saveFileEdit(f)">保存</button>
            <button class="btn xs" @click="fileEdit = null">取消</button>
          </div>
        </div>
      </template>

      <!-- BD 原盘(导入按钮在每套原盘行内,见 BdReleases)-->
      <template v-if="b.bd_releases && b.bd_releases.length">
        <div class="page-title" style="margin-top: 22px;">BD 原盘
          <span class="muted" style="font-size: 12px; font-weight: 400;">
            (正片可导入替换 web;特典 / 扫描 / CD 点「打开目录」用本机应用浏览)
          </span>
        </div>
        <BdReleases :releases="b.bd_releases" @import="ir => importReleases = [ir]" />
      </template>
    </div>

    </template>
    <SubscribeWizard v-if="showWizard"
                     :preset="{ mikan_bangumi_id: b.mikan_bangumi_id, title: b.title }"
                     @close="showWizard = false; load()" />

    <EditSubscriptionModal v-if="editSub" :sub="editSub" @close="editSub = null; load()" />

    <ChangeSourceModal v-if="changeSub" :sub="changeSub" :bangumi="b"
                       @close="changeSub = null"
                       @done="changeSub = null; load(); resourceCard?.load()" />

    <BdImportWizard v-if="importReleases" :releases="importReleases"
                    @close="importReleases = null" @done="onImported" />

    <DanmakuDialog v-if="danmaku && b" :file="danmaku.file" :title="b.title" :number="danmaku.number"
                   @saved="savedDanmaku" @close="danmaku = null" />
    <MobilePlaybackDialog v-if="mobileFile" :key="mobileFile.file.id" :file="mobileFile.file" :platform="platform" :title="b.title" :number="mobileFile.number"
                          @ready="links => { if (mobileFile) mobileFile.file.mobile_playback = links }"
                          @select="selectMobileDanmaku" @web="mobileWebPlay" @close="mobileFile = null" />
    <MediaPlayerModal :file="playerFile" :platform="platform" @mobile="playFile(playerFile)" @close="playerFile = null" />
    <FileBrowserModal :open="browserOpen" :initial-path="browserPath"
                      @close="browserOpen = false" />

    <!-- 删除文件确认 -->
    <div v-if="delFile" class="modal-mask" @click.self="delFile = null">
      <div class="modal" style="width: 460px;">
        <h3 style="margin-bottom: 10px;">删除文件</h3>
        <p class="muted" style="font-size: 12.5px; word-break: break-all;">{{ delFile.name }}</p>
        <label class="row" style="margin: 16px 0; cursor: pointer;">
          <input type="checkbox" v-model="delFileDisk" />
          同时删除 NAS 上的磁盘文件(做种中的种子谨慎,可能触发重新校验)
        </label>
        <div class="row" style="justify-content: flex-end;">
          <button class="btn" @click="delFile = null">取消</button>
          <button class="btn danger" @click="confirmDelFile">确认删除</button>
        </div>
      </div>
    </div>

    <!-- 删除订阅确认 -->
    <div v-if="delSub" class="modal-mask" @click.self="delSub = null">
      <div class="modal" style="width: 420px;">
        <h3 style="margin-bottom: 10px;">删除订阅源</h3>
        <p class="muted">将删除「{{ delSub.name }}」订阅及其下载任务记录(番剧与剧集保留)。</p>
        <label class="row" style="margin: 16px 0; cursor: pointer;">
          <input type="checkbox" v-model="delSubFiles" />
          同时删除已下载的文件(不可恢复)
        </label>
        <div class="row" style="justify-content: flex-end;">
          <button class="btn" @click="delSub = null">取消</button>
          <button class="btn danger" @click="confirmDelSub">确认删除</button>
        </div>
      </div>
    </div>

    <!-- 移除番剧确认 -->
    <div v-if="confirmRemove" class="modal-mask" @click.self="confirmRemove = false">
      <div class="modal" style="width: 440px;">
        <h3 style="margin-bottom: 10px;">移除番剧</h3>
        <p class="muted">将删除「{{ b.title }}」及其全部订阅、剧集记录和下载任务(下载器中一并移除)。</p>
        <label class="row" style="margin: 16px 0; cursor: pointer;">
          <input type="checkbox" v-model="removeFiles" />
          同时删除 NAS 上已下载的文件(不可恢复)
        </label>
        <div class="row" style="justify-content: flex-end;">
          <button class="btn" @click="confirmRemove = false">取消</button>
          <button class="btn danger" :disabled="removing" @click="doRemove">
            {{ removing ? '移除中…' : '确认移除' }}
          </button>
        </div>
      </div>
    </div>
  </div>
  <div v-else class="page muted">加载中…</div>
</template>

<style scoped>
.watch-page { padding: 12px 14px; max-width: 768px; }
.watch-nav { display: flex; gap: 6px; margin-bottom: 10px; }
.watch-nav .btn { border-color: transparent; background: transparent; min-height: 44px; }
.watch-nav [aria-pressed="true"] { background: var(--bg-card); border-color: var(--border); color: var(--accent); }

.hero { background-size: cover; background-position: center top; position: relative; }
.hero::before {
  content: ''; position: absolute; inset: 0;
  background: linear-gradient(180deg, rgba(14,17,23,.55), var(--bg) 96%);
}
.hero-inner { position: relative; display: flex; gap: 26px; padding-top: 44px; padding-bottom: 26px; }
.hero-poster {
  width: 190px; aspect-ratio: 5/7; object-fit: cover; border-radius: 12px;
  border: 1px solid var(--border); box-shadow: 0 10px 30px rgba(0,0,0,.5);
}
.hero-info h1 { font-size: 26px; }
.chapter-nav { display: flex; gap: 8px; align-items: center; margin: 12px 0; }
.chapter-nav select { width: auto; }
.kind { display: inline-flex; align-items: center; gap: 4px; }
.ext-link { display: inline-flex; align-items: center; gap: 4px; text-decoration: none; cursor: pointer; }
.ext-link:hover { border-color: var(--accent); color: var(--accent); }
.summary {
  margin-top: 12px; font-size: 13px; max-width: 720px;
  display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden;
}
.sub-card { margin-bottom: 10px; padding: 13px 16px; }
.sub-meta { margin-top: 10px; gap: 6px; }
.health { width: 9px; height: 9px; border-radius: 50%; flex-shrink: 0; }
.health.ok { background: var(--green); box-shadow: 0 0 6px var(--green); }
.health.bad { background: var(--red); box-shadow: 0 0 6px var(--red); }
.err { color: var(--red); font-size: 12px; margin-top: 8px; word-break: break-all; }
.chapter-row { cursor: pointer; }
.ep-row { margin-bottom: 8px; padding: 12px 16px; }
.ep-row.missing { opacity: .55; border-style: dashed; }
.ep-num { white-space: nowrap; }
.ep-title { font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 280px; }
/* 系列导航条(bgm 式分段):当前部实心高亮,未入库虚线弱化 */
.series-bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 16px; }
.series-item {
  padding: 4px 12px; border-radius: 8px; font-size: 12.5px;
  background: var(--bg-card); border: 1px solid var(--border); transition: background .15s;
}
.series-item:hover { background: var(--bg-hover); }
.series-item.on { background: var(--accent); color: #fff; border-color: var(--accent); font-weight: 600; }
.series-item.ghost { opacity: .55; border-style: dashed; }

@media (max-width: 768px) {
  .hero-inner { flex-direction: column; align-items: center; text-align: center;
                padding-top: 24px; gap: 14px; }
  .hero-poster { width: 140px; }
  .hero-info h1 { font-size: 20px; }
  .hero-info .row { justify-content: center; }
  .summary { font-size: 12.5px; -webkit-line-clamp: 3; }
  .chapter-row { flex-wrap: wrap; }
  .ep-title { order: 1; flex: 1 1 100%; max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
}
.files { margin-top: 10px; border-top: 1px solid var(--border); padding-top: 10px; display: flex; flex-direction: column; gap: 12px; }
.file.unmapped { padding: 12px 14px; margin-bottom: 8px; }
.auto-toggle { gap: 6px; cursor: pointer; font-size: 12.5px; align-items: center;
  border: 1px solid var(--border); border-radius: 8px; padding: 0 10px; }
.auto-toggle input { accent-color: var(--accent); }
.auto-status { display: flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--text-dim); }
.op-msg { color: var(--red); font-size: 12.5px; margin-bottom: 10px; }
.load-error { display: flex; align-items: center; gap: 10px; color: var(--red); }
.seg { display: inline-flex; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
.seg-btn { background: transparent; color: var(--text-dim); border: none; padding: 4px 14px;
  font-size: 12.5px; cursor: pointer; }
.seg-btn.on { background: var(--accent); color: #fff; }
.seg-btn:not(.on):hover { color: var(--text); }
.file-ops { display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }
.file-edit { margin-top: 8px; gap: 8px; flex-wrap: wrap; align-items: center; }
.btn.xs { font-size: 11.5px; padding: 3px 8px; }
.file-ops input[type=checkbox] { accent-color: var(--accent); }
@media (max-width: 768px) {
  .hero-info, .file { min-width: 0; max-width: 100%; }
  .hero-info .row, .sub-meta { flex-wrap: wrap; }
  .chapter-row .btn, .file-ops .btn { min-height: 44px; }
  .file-edit .input { max-width: 100%; }
}
</style>
