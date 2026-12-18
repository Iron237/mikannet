<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { api } from '../api'
import { workKinds } from '../classification'
import Icon from '../components/Icon.vue'

import { useCompactLayout } from '../useCompactLayout'

const compact = useCompactLayout()
const toolsOpen = ref(false)
const showTools = computed(() => !compact.value || toolsOpen.value)
const CACHE_KEY = 'mikannet_library_cache_v3'
const FILTER_KEY = 'mikannet_library_filters_v1'
function readSession(key) {
  try { return JSON.parse(sessionStorage.getItem(key) || 'null') }
  catch { return null }
}
const cached = readSession(CACHE_KEY)
const savedFilters = readSession(FILTER_KEY)
const items = ref(Array.isArray(cached?.items) ? cached.items : [])
const verifiedCache = Array.isArray(cached?.items) && cached.verifiedAt > 0
  && cached.items.every(item => item.files_verified === true)
const filter = ref(savedFilters?.status ?? 'all')      // all | airing | finished
const srcFilter = ref(savedFilters?.source ?? 'all')   // all | bd | bd_owned | bd_unowned | web
const bdMenuOpen = ref(false)  // BD 片源下拉(已购/未购作为子菜单)
const bdLabel = computed(() => srcFilter.value === 'bd_owned' ? 'BD·已购'
  : srcFilter.value === 'bd_unowned' ? 'BD·未购' : 'BD')
const keyword = ref(savedFilters?.keyword ?? '')
const workKind = ref(savedFilters?.kind ?? '')
const periodYear = ref(savedFilters?.year ?? '')
const periodQuarter = ref(savedFilters?.quarter ?? '')

const filterCount = computed(() => [filter.value !== 'all', srcFilter.value !== 'all',
  Boolean(workKind.value), Boolean(periodYear.value), Boolean(periodQuarter.value)].filter(Boolean).length)

watch([filter, srcFilter, keyword, workKind, periodYear, periodQuarter], () => {
  try {
    sessionStorage.setItem(FILTER_KEY, JSON.stringify({
      status: filter.value, source: srcFilter.value, keyword: keyword.value,
      kind: workKind.value, year: periodYear.value, quarter: periodQuarter.value,
    }))
  } catch { /* 会话存储不可写时仍可使用当前筛选。 */ }
})
const loading = ref(!items.value.length)
const loadError = ref('')
const scan = ref(null)       // 番剧库扫描状态
let scanTimer = null
const manageMode = ref(false)
const selected = ref(new Set())
const delConfirm = ref(null)
const delFiles = ref(false)
const busy = ref(false)
const autoConfirm = ref(null)   // 智能下载确认 { ids }
const autoEnable = ref(false)   // 同时设为常驻自动补全与升级
const autoMode = ref('fill_upgrade')
const autoScan = ref(null)      // 智能扫描进度
let autoTimer = null
let verifyTimer = null
let verifyIdle = null
let mounted = true
let loadSequence = 0

const QUARTER_NAMES = ['', '冬', '春', '夏', '秋']
const years = computed(() => {
  const values = new Set(items.value.map(b => b.period_year).filter(year => year != null))
  if (typeof periodYear.value === 'number') values.add(periodYear.value)
  return [...values].sort((a, b) => b - a)
})
const hasUnknownYear = computed(() =>
  periodYear.value === 'unknown' || items.value.some(b => b.period_year == null))
const quarterOptions = computed(() => {
  const options = new Set()
  for (const b of items.value) {
    if (periodYear.value === '' || periodYear.value === b.period_year) {
      if (b.period_quarter != null) options.add(b.period_quarter)
      else if (periodYear.value !== '') options.add('unknown')
    }
  }
  if (periodQuarter.value !== '') options.add(periodQuarter.value)
  return [...options]
    .sort((a, b) => (Number(b) || 0) - (Number(a) || 0))
    .map(value => ({ value, label: value === 'unknown' ? '未知季度' : QUARTER_NAMES[value] + '季' }))
})

function resetPeriod() {
  periodYear.value = ''
  periodQuarter.value = ''
}
// 有未下载的已播集(连载番=有新集 / 完结番=缺集)
const officialCount = b => b.eps_official ?? b.eps_downloaded
const hasNew = b => b.eps_aired != null && b.eps_aired > officialCount(b)

const groups = computed(() => {
  let list = workKind.value ? items.value.filter(b => b.kind === workKind.value) : items.value
  if (filter.value === 'updates') list = list.filter(hasNew)
  else if (filter.value !== 'all') list = list.filter(b => b.airing_status === filter.value)
  const sf = srcFilter.value
  if (sf === 'bd') list = list.filter(b => b.has_bd)
  else if (sf === 'bd_owned') list = list.filter(b => b.has_bd && b.bd_owned)
  else if (sf === 'bd_unowned') list = list.filter(b => b.has_bd && !b.bd_owned)
  else if (sf === 'web') list = list.filter(b => b.numbered ? b.web_active_eps > 0 : b.has_web)
  const kw = keyword.value.trim().toLowerCase()
  if (kw) list = list.filter(b =>
    b.title.toLowerCase().includes(kw) || (b.studio || '').toLowerCase().includes(kw))

  const year = periodYear.value
  const quarter = periodQuarter.value
  if (year === 'unknown') list = list.filter(b => b.period_year == null)
  else if (year !== '') list = list.filter(b => b.period_year === year)
  if (quarter === 'unknown') list = list.filter(b => b.period_quarter == null)
  else if (quarter !== '') list = list.filter(b => b.period_quarter === quarter)

  const map = new Map()
  for (const b of list) {
    const key = b.period_year == null ? '未知放送时间'
      : b.period_quarter == null ? `${b.period_year}年 · 未知季度`
      : `${b.period_year}${QUARTER_NAMES[b.period_quarter]}`
    if (!map.has(key)) map.set(key, [])
    map.get(key).push(b)
  }
  return [...map.entries()]
    .map(([season, list]) => ({
      season, list,
      _sort: (list[0].period_year || 0) * 10 + (list[0].period_quarter || 0),
    }))
    .sort((a, b) => b._sort - a._sort)
})

const visibleIds = computed(() => groups.value.flatMap(g => g.list.map(b => b.id)))
watch(visibleIds, ids => {
  const visible = new Set(ids)
  selected.value = new Set([...selected.value].filter(id => visible.has(id)))
})
const allSelected = computed(() =>
  visibleIds.value.length > 0 && visibleIds.value.every(id => selected.value.has(id)))

function isSel(id) { return selected.value.has(id) }
function toggleSel(id) {
  const s = new Set(selected.value)
  s.has(id) ? s.delete(id) : s.add(id)
  selected.value = s
}
function selectAll() { selected.value = new Set(visibleIds.value) }
function clearSel() { selected.value = new Set() }
function toggleManage() {
  manageMode.value = !manageMode.value
  if (!manageMode.value) clearSel()
}
function onCard(b, e) {
  if (!manageMode.value) return     // 正常模式:RouterLink 跳转
  e.preventDefault()
  toggleSel(b.id)
}

async function reload({ verifyFiles = true, background = false } = {}) {
  const sequence = ++loadSequence
  if (!background) loadError.value = ''
  try {
    const result = await api.get(`/api/bangumi?verify_files=${verifyFiles}`)
    if (!mounted || sequence !== loadSequence) return
    items.value = result
    loadError.value = ''
    try {
      sessionStorage.setItem(CACHE_KEY, JSON.stringify({
        items: result, verifiedAt: verifyFiles ? Date.now() : 0,
      }))
    } catch { /* 会话存储不可写时仍展示本次结果。 */ }
  } catch (e) {
    if (!mounted || sequence !== loadSequence) return
    if (!background || !items.value.length) loadError.value = e.message
    if (!background) throw e
    return
  }
}

function scheduleVerifiedReload() {
  const run = () => {
    if (!mounted) return
    reload({ verifyFiles: true, background: true })
  }
  if ('requestIdleCallback' in window) {
    verifyIdle = window.requestIdleCallback(run, { timeout: 1500 })
  } else {
    verifyTimer = setTimeout(run, 100)
  }
}

function notifyIssuesStale() {
  window.dispatchEvent(new CustomEvent('mikannet:issues-stale'))
}

function onBackupRestored() {
  items.value = []
  clearSel()
  delConfirm.value = null
  autoConfirm.value = null
  reload({ verifyFiles: true, background: true })
}

async function doDelete() {
  busy.value = true
  try {
    const result = await api.post('/api/bangumi/batch-delete',
      { ids: delConfirm.value.ids, delete_files: delFiles.value })
    delConfirm.value = null; delFiles.value = false; clearSel()
    if (result.failed.length) {
      selected.value = new Set(result.failed)
      window.alert(`有 ${result.failed.length} 部未能删除，已保留记录，请检查下载器和文件权限。`)
    }
    await reload({ verifyFiles: true })
    notifyIssuesStale()
  } finally { busy.value = false }
}

async function doAutoScan() {
  busy.value = true
  try {
    await api.post('/api/bangumi/auto-scan',
      { ids: autoConfirm.value.ids, enable_auto: autoEnable.value, mode: autoMode.value })
    autoConfirm.value = null; autoEnable.value = false; clearSel(); manageMode.value = false
    pollAutoScan()
  } catch (e) { autoScan.value = { error: e.message } }
  finally { busy.value = false }
}
async function pollAutoScan() {
  try {
    const s = await api.get('/api/bangumi/auto-scan/status')
    if (!mounted) return
    autoScan.value = s
    if (autoScan.value.running) { autoTimer = setTimeout(pollAutoScan, 1500) }
    else {
      await reload({ verifyFiles: true })
      notifyIssuesStale()
    }
  } catch (e) { autoScan.value = { error: e.message } }
}
const autoSubmitted = computed(() =>
  (autoScan.value?.result || []).reduce((n, r) => n + (r.submitted || 0), 0))

async function startScan() {
  try {
    await api.post('/api/import/library-scan', {})
    pollScan()
  } catch (e) { scan.value = { error: e.message } }
}
async function pollScan() {
  try {
    const s = await api.get('/api/import/library-scan/status')
    if (!mounted) return
    scan.value = s
    if (scan.value.running) {
      scanTimer = setTimeout(pollScan, 1500)
    } else {
      await reload({ verifyFiles: true })   // 扫描完成,刷新封面墙(集数角标会更新)
      notifyIssuesStale()
    }
  } catch (e) { scan.value = { error: e.message } }
}

onMounted(async () => {
  window.addEventListener('mikannet:backup-restored', onBackupRestored)
  try {
    // 冷启动用数据库快照快速展示；返回番剧库时直接展示已核验缓存，再后台更新。
    if (!verifiedCache) await reload({ verifyFiles: false })
  } catch { /* 页面显示 loadError */ }
  finally { loading.value = false }
  if (!mounted) return
  scheduleVerifiedReload()
  try {
    const s = await api.get('/api/import/library-scan/status')
    if (s.running) { scan.value = s; pollScan() }
  } catch { /* 非关键状态查询失败不覆盖主列表 */ }
  try {
    const a = await api.get('/api/bangumi/auto-scan/status')
    if (a.running) { autoScan.value = a; pollAutoScan() }
  } catch { /* 非关键状态查询失败不覆盖主列表 */ }
})
onUnmounted(() => {
  mounted = false
  window.removeEventListener('mikannet:backup-restored', onBackupRestored)
  clearTimeout(scanTimer)
  clearTimeout(autoTimer)
  clearTimeout(verifyTimer)
  if (verifyIdle != null && 'cancelIdleCallback' in window) {
    window.cancelIdleCallback(verifyIdle)
  }
})
</script>

<template>
  <div class="page" :class="{ compact }">
    <div class="row library-toolbar">
      <div class="page-title" style="margin: 0;">番剧库</div>
      <div class="spacer" />
      <button v-if="compact" class="btn tools-toggle" :aria-expanded="toolsOpen"
              @click="toolsOpen = !toolsOpen">{{ toolsOpen ? '收起筛选与管理' : '筛选与管理' }}{{ filterCount ? ' · ' + filterCount : '' }}</button>
      <div class="search-wrap">
        <Icon name="search" :size="15" class="search-ic" />
        <input v-model="keyword" class="input search-box" aria-label="搜索标题或制作公司" placeholder="搜索标题 / 制作公司" />
      </div>
      <div v-show="showTools" class="filters status-filters">
        <button v-for="f in [['all','全部'],['airing','连载中'],['finished','已完结'],['updates','有更新']]" :key="f[0]"
                class="btn sm" :class="{ primary: filter === f[0] }" @click="filter = f[0]">
          {{ f[1] }}
        </button>
      </div>
      <button v-show="showTools" class="btn sm" :disabled="scan?.running" @click="startScan"
              title="扫描下载根目录,把已摆好的视频就地识别进库(不移动文件)">
        <Icon name="scan" :size="14" /> {{ scan?.running ? '扫描中…' : '扫描番剧库' }}
      </button>
      <button v-show="showTools || manageMode" class="btn sm" :class="{ primary: manageMode }" @click="toggleManage">
        <Icon :name="manageMode ? 'check' : 'edit'" :size="14" /> {{ manageMode ? '完成' : '管理' }}
      </button>
    </div>

    <!-- 第二行:片源筛选(BD 的已购/未购作为 BD 按钮的下拉子菜单)-->
    <div v-show="showTools" class="row src-row">
      <div class="filters">
        <button class="btn sm" :class="{ primary: srcFilter === 'all' }" @click="srcFilter = 'all'">全部源</button>
        <div class="bd-filter" @mouseleave="bdMenuOpen = false">
          <button class="btn sm" :class="{ primary: ['bd', 'bd_owned', 'bd_unowned'].includes(srcFilter) }"
                  @click="bdMenuOpen = !bdMenuOpen">
            {{ bdLabel }} <Icon name="chevron-down" :size="12" />
          </button>
          <div v-if="bdMenuOpen" class="bd-menu">
            <button v-for="o in [['bd','全部 BD'],['bd_owned','已购'],['bd_unowned','未购']]" :key="o[0]"
                    class="bd-menu-item" :class="{ on: srcFilter === o[0] }"
                    @click="srcFilter = o[0]; bdMenuOpen = false">{{ o[1] }}</button>
          </div>
        </div>
        <button class="btn sm" :class="{ primary: srcFilter === 'web' }" @click="srcFilter = 'web'">Web</button>
      </div>
    </div>

    <search v-show="showTools" class="period-nav" aria-label="按作品形态与放送时间筛选">
      <div class="period-field">
        <label for="library-kind">作品形态</label>
        <select id="library-kind" v-model="workKind" class="input">
          <option value="">全部形态</option>
          <option v-for="(label, value) in workKinds" :key="value" :value="value">{{ label }}</option>
        </select>
      </div>
      <div class="period-field">
        <label for="library-year">年份</label>
        <select id="library-year" v-model="periodYear" name="year" class="input"
                @change="periodQuarter = ''">
          <option value="">全部年份</option>
          <option v-for="year in years" :key="year" :value="year">{{ year }} 年</option>
          <option v-if="hasUnknownYear" value="unknown">未知年份</option>
        </select>
      </div>
      <div class="period-field">
        <label for="library-quarter">季度</label>
        <select id="library-quarter" v-model="periodQuarter" name="quarter" class="input"
                :disabled="periodYear === 'unknown' || !quarterOptions.length">
          <option value="">全部季度</option>
          <option v-for="option in quarterOptions" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
      </div>
      <button v-if="periodYear !== '' || periodQuarter !== ''" type="button"
              class="btn sm" @click="resetPeriod">清除时间筛选</button>
    </search>

    <div v-if="scan" class="scan-bar card">
      <template v-if="scan.error"><span style="color: var(--red);">扫描失败:{{ scan.error }}</span></template>
      <template v-else>
        <strong>{{ scan.running ? '扫描中' : '扫描完成' }}</strong>
        <span class="muted">{{ scan.done }}/{{ scan.total }}</span>
        <span class="muted" v-if="scan.current">· {{ scan.current }}</span>
        <span>· 新增 {{ scan.registered }} · 匹配 {{ scan.matched?.length || 0 }} 部</span>
        <span class="muted" v-if="scan.updated">· 更新 {{ scan.updated }}</span>
        <span class="muted" v-if="scan.removed">· 移除 {{ scan.removed }}</span>
        <span class="muted" v-if="scan.skipped">· 跳过 {{ scan.skipped }} 裸盘</span>
        <span class="muted" v-if="scan.unmatched?.length">· 未匹配 {{ scan.unmatched.length }}</span>
        <div class="spacer" />
        <button v-if="!scan.running" class="btn sm" title="关闭扫描结果" aria-label="关闭扫描结果"
                @click="scan = null"><Icon name="close" :size="13" /></button>
      </template>
    </div>

    <div v-if="manageMode" class="batch-bar card">
      <button class="btn sm" :disabled="!visibleIds.length" @click="allSelected ? clearSel() : selectAll()">
        {{ allSelected ? '取消全选' : '全选' }}
      </button>
      <button class="btn sm" :disabled="!selected.size" @click="clearSel">清空选择</button>
      <span class="muted batch-count">已选 {{ selected.size }} 部</span>
      <div class="spacer" />
      <button class="btn sm primary" :disabled="!selected.size || busy || autoScan?.running"
              @click="autoConfirm = { ids: [...selected] }"
              title="扫所有字幕组,按偏好(BD>Web/分辨率/简中)补全缺集并升级现有源">
        <Icon name="zap" :size="13" /> 自动补全/升级
      </button>
      <button class="btn sm danger" :disabled="!selected.size || busy"
              @click="delConfirm = { ids: [...selected] }"><Icon name="trash" :size="13" /> 批量删除</button>
    </div>

    <div v-if="autoScan" class="scan-bar card">
      <template v-if="autoScan.error"><span style="color: var(--red);">自动补全失败:{{ autoScan.error }}</span></template>
      <template v-else>
        <Icon name="zap" :size="14" style="color: var(--accent);" />
        <strong>{{ autoScan.running ? '资源扫描中' : '资源扫描完成' }}</strong>
        <span class="muted">{{ autoScan.done }}/{{ autoScan.total }}</span>
        <span class="muted" v-if="autoScan.current">· {{ autoScan.current }}</span>
        <span v-if="!autoScan.running">· 共提交 {{ autoSubmitted }} 个种子</span>
        <div class="spacer" />
        <button v-if="!autoScan.running" class="btn sm" title="关闭智能扫描结果" aria-label="关闭智能扫描结果"
                @click="autoScan = null"><Icon name="close" :size="13" /></button>
      </template>
    </div>

    <!-- 自动补全进度列表:展示「进入下载任务前」每部挑了什么源 -->
    <div v-if="autoScan && !autoScan.error && (autoScan.result?.length || autoScan.running)" class="auto-list card">
      <div v-for="(r, i) in autoScan.result" :key="i" class="auto-row">
        <div class="row" style="gap: 8px; flex-wrap: wrap; align-items: baseline;">
          <strong>{{ r.title }}</strong>
          <span v-if="r.submitted" class="tag green">提交 {{ r.submitted }}</span>
          <span v-else-if="r.pending" class="tag">待确认 {{ r.pending }}</span>
          <span v-else-if="r.error" class="tag red">出错</span>
          <span v-else class="tag">{{ r.note || '—' }}</span>
          <span v-if="r.candidates" class="muted" style="font-size: 11.5px;">候选 {{ r.candidates }} · 待补/升 {{ r.needed?.length || 0 }}</span>
        </div>
        <div v-for="(p, j) in (r.picked || [])" :key="j" class="picked-row">
          <span class="tag" :class="p.source === 'BD' ? 'accent' : ''">{{ p.source || '?' }}</span>
          <span v-if="p.quality" class="tag" title="画质分(10bit/HEVC/无损)">画质{{ p.quality }}</span>
          <span class="ep">{{ p.ep_count > 1 ? `${p.episodes[0]}…共${p.ep_count}集` : ('第' + (p.episodes[0] ?? '?') + '话') }}</span>
          <span class="ptitle muted" :title="p.title">{{ p.title }}</span>
        </div>
      </div>
      <div v-if="autoScan.running && autoScan.current" class="muted" style="font-size: 12px;">
        <Icon name="zap" :size="12" /> 正在扫描:{{ autoScan.current }}…
      </div>
    </div>

    <div v-if="loading" class="muted">加载中…</div>
    <div v-else-if="loadError" class="empty card">
      加载失败:{{ loadError }}
      <button class="btn sm" style="margin-left: 8px;"
              @click="reload({ verifyFiles: false })">
        <Icon name="refresh" :size="13" /> 重试
      </button>
    </div>
    <div v-else-if="!groups.length" class="empty card">
      {{ items.length ? '没有符合当前筛选的番剧' : '番剧库还是空的 — 去订阅管理添加第一部番剧吧' }}
    </div>

    <section v-for="g in groups" :key="g.season" class="season-group">
      <h3 class="season-title">{{ g.season }} <span class="muted">{{ g.list.length }} 部</span></h3>
      <div class="grid">
        <component :is="manageMode ? 'div' : 'RouterLink'" v-for="b in g.list" :key="b.id"
                   :to="manageMode ? undefined : `/bangumi/${b.id}`"
                   class="poster-card" :class="{ manage: manageMode, sel: isSel(b.id) }"
                   @click="onCard(b, $event)">
          <div class="poster">
            <img v-if="b.poster" :src="b.poster" loading="lazy" :alt="b.title" />
            <div v-else class="poster-fallback">{{ b.title.slice(0, 2) }}</div>
            <span v-if="b.numbered && b.airing_status === 'airing'" class="airing-badge">连载中</span>
            <span v-if="b.auto_best" class="auto-badge" title="已开启自动补全与升级"><Icon name="zap" :size="11" /></span>
            <!-- 源角标:购买属性与实际 BD 覆盖分开表达 -->
            <span v-if="b.bd_owned" class="src-badge owned" title="自购原盘(收藏,跳 PowerDVD)">原盘BD</span>
            <span v-else-if="b.bd_status === 'complete'" class="src-badge rip" title="全部正片当前均使用 BD">BD完整</span>
            <span v-else-if="b.bd_status === 'partial'" class="src-badge rip"
                  :title="`部分正片使用 BD:${b.bd_active_eps}/${b.eps_total || '?'}`">
              BD {{ b.bd_active_eps }}/{{ b.eps_total || '?' }}
            </span>
            <span v-else-if="b.bd_status === 'active'" class="src-badge rip"
                  title="影片当前使用 BD 片源">BD资源</span>
            <span v-else-if="b.bd_status === 'release_only'" class="src-badge release"
                  title="已检测到 BD 原盘,但尚无生效的 BD 正片">仅BD原盘</span>
            <!-- TV 角标始终显示已下载进度;红点表示另有已播但未下载的集 -->
            <div class="ep-badge" v-if="b.numbered && b.eps_total" :class="{ 'has-new': hasNew(b) }"
                 :title="`正式版已入库 ${officialCount(b)}/${b.eps_total}${b.eps_aired != null ? '，已播 ' + b.eps_aired : ''}`">
              <span v-if="hasNew(b)" class="nd" /><template v-if="b.eps_preview">先行 {{ b.eps_preview }} · 正式 </template>{{ officialCount(b) }}/{{ b.eps_total }}
            </div>
            <div class="ep-badge kind" v-else-if="b.kind && b.kind !== 'tv'" :class="{ dim: !b.has_resource }">
              {{ workKinds[b.kind] }}{{ b.has_resource ? '' : '·未入库' }}
            </div>
            <div v-if="manageMode" class="sel-check" :class="{ on: isSel(b.id) }">
              <Icon v-if="isSel(b.id)" name="check" :size="14" />
            </div>
          </div>
          <div class="info">
            <div class="title" :title="b.title">{{ b.title }}</div>
            <div class="meta muted">
              <span v-if="b.score" class="score"><Icon name="star" :size="11" /> {{ b.score }}</span>
              <span class="studio" v-if="b.studio" :title="b.studio">{{ b.studio }}</span>
            </div>
          </div>
        </component>
      </div>
    </section>

    <div v-if="autoConfirm" class="modal-mask" @click.self="autoConfirm = null">
      <div class="modal" style="width: 460px;">
        <h3 style="margin-bottom: 10px;">自动补全/升级 {{ autoConfirm.ids.length }} 部番剧</h3>
        <p class="muted" style="font-size: 12.5px; line-height: 1.7;">
          扫描每部番剧的<b>所有字幕组</b>种子,按偏好挑最佳源:<br>
          片源 <b>BD &gt; Web</b> · 严格匹配分辨率与字幕(默认 1080P / 简中,可在设置改)。<br>
          选择下面的执行方式后再扫描；“只生成建议”不会立即提交下载。
        </p>
        <label class="mode-field">
          <span>执行方式</span>
          <select v-model="autoMode" class="input">
            <option value="follow_archive">抢先追更，完结换组</option>
            <option value="fill_upgrade">补全缺集并升级 Web→BD</option>
            <option value="fill_only">仅补全缺集，不替换现有版本</option>
            <option value="review">只生成建议，确认后下载</option>
          </select>
        </label>
        <label class="row" style="margin: 16px 0; cursor: pointer;">
          <input type="checkbox" v-model="autoEnable" />
          同时保存为这批番剧的常驻扫描方式
        </label>
        <div class="row" style="justify-content: flex-end;">
          <button class="btn" @click="autoConfirm = null">取消</button>
          <button class="btn primary" :disabled="busy" @click="doAutoScan">
            <Icon name="zap" :size="13" /> 开始
          </button>
        </div>
      </div>
    </div>

    <div v-if="delConfirm" class="modal-mask" @click.self="delConfirm = null">
      <div class="modal" style="width: 440px;">
        <h3 style="margin-bottom: 10px;">删除 {{ delConfirm.ids.length }} 部番剧</h3>
        <p class="muted" style="font-size: 12.5px;">
          将移除番剧及其订阅/剧集/任务记录(虚拟库视图)。
        </p>
        <label class="row" style="margin: 16px 0; cursor: pointer;">
          <input type="checkbox" v-model="delFiles" />
          同时删除已下载的文件(不可恢复)
        </label>
        <div class="row" style="justify-content: flex-end;">
          <button class="btn" @click="delConfirm = null">取消</button>
          <button class="btn danger" :disabled="busy" @click="doDelete">确认删除</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mode-field { display: grid; gap: 6px; margin-top: 14px; font-size: 12.5px; }
.mode-field .input { width: 100%; }
.search-wrap { position: relative; display: inline-flex; align-items: center; }
.search-ic { position: absolute; left: 10px; color: var(--text-dim); pointer-events: none; }
.search-box { width: 240px; padding-left: 32px; }
.season-group { margin-bottom: 26px; }
.season-title {
  font-size: 15px; margin-bottom: 12px; color: var(--accent);
  border-left: 3px solid var(--accent); padding-left: 10px;
}
.season-title .muted { font-size: 12px; font-weight: 400; margin-left: 6px; }
.grid {
  display: grid; gap: 18px;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
}
.poster-card {
  border-radius: var(--radius); overflow: hidden; background: var(--bg-card);
  border: 1px solid var(--border); transition: all .2s;
}
.poster-card:hover { transform: translateY(-3px); border-color: var(--accent-dim); }
.poster-card.manage { cursor: pointer; }
.poster-card.sel { border-color: var(--accent); }
.poster-card.sel .poster { outline: 2px solid var(--accent); outline-offset: -2px; }
.sel-check {
  position: absolute; top: 8px; right: 8px; width: 22px; height: 22px; border-radius: 50%;
  border: 2px solid #fff; background: rgba(0,0,0,.45); display: flex;
  align-items: center; justify-content: center; font-size: 13px; font-weight: 700; color: #fff;
}
.sel-check.on { background: var(--accent); border-color: var(--accent); color: #1a1207; }
.batch-bar {
  display: flex; align-items: center; gap: 8px; padding: 10px 16px; margin-bottom: 16px;
  position: sticky; top: 8px; z-index: 10; border-color: var(--accent-dim);
}
.batch-count { font-size: 12.5px; white-space: nowrap; }
.scan-bar {
  display: flex; align-items: center; gap: 8px; padding: 9px 16px; margin-bottom: 16px;
  font-size: 12.5px; border-color: var(--accent-dim); flex-wrap: wrap;
}
.auto-list { padding: 10px 16px; margin-bottom: 16px; max-height: 40vh; overflow-y: auto;
  display: flex; flex-direction: column; gap: 10px; }
.auto-row { border-bottom: 1px solid var(--border); padding-bottom: 8px; }
.auto-row:last-child { border-bottom: none; padding-bottom: 0; }
.picked-row { display: flex; align-items: center; gap: 6px; font-size: 11.5px;
  margin-top: 4px; padding-left: 10px; }
.picked-row .ep { color: var(--accent); flex-shrink: 0; }
.picked-row .ptitle { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.poster { position: relative; aspect-ratio: 5/7; background: #0b0e14; }
.poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%; display: flex; align-items: center; justify-content: center;
  font-size: 38px; color: var(--text-dim);
}
.airing-badge {
  position: absolute; top: 8px; left: 8px;
  background: var(--green); color: #06130a; font-size: 11px; font-weight: 700;
  padding: 1px 8px; border-radius: 10px;
}
.auto-badge {
  position: absolute; top: 8px; right: 8px; display: inline-flex;
  align-items: center; justify-content: center; width: 20px; height: 20px;
  background: var(--accent); color: #1a1207; border-radius: 50%;
}
.ep-badge {
  position: absolute; bottom: 0; right: 0;
  background: rgba(0,0,0,.75); font-size: 11px; padding: 2px 8px;
  border-top-left-radius: 8px; color: var(--accent);
}
.ep-badge.kind { color: var(--blue); font-weight: 700; }
.ep-badge.kind.dim { color: var(--text-dim); }
.ep-badge.has-new { color: #fff; }
.ep-badge .nd {
  display: inline-block; width: 6px; height: 6px; border-radius: 50%;
  background: var(--red, #e5484d); margin-right: 4px; vertical-align: middle;
}
.src-badge {
  position: absolute; bottom: 0; left: 0; font-size: 11px; font-weight: 700;
  padding: 2px 8px; border-top-right-radius: 8px; background: rgba(0,0,0,.75);
}
.src-badge.owned { color: var(--green); }
.src-badge.rip { color: var(--accent); }
.src-badge.release { color: var(--text-dim); }
.info { padding: 10px 12px 12px; }
.title {
  font-weight: 600; font-size: 13.5px; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis;
}
.meta { display: flex; gap: 8px; font-size: 12px; margin-top: 2px; align-items: center; }
.score { color: var(--accent); flex-shrink: 0; }
.studio { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: 11.5px; }
.empty { text-align: center; padding: 60px; color: var(--text-dim); }
.library-toolbar { margin-bottom: 10px; flex-wrap: wrap; }
@media (min-width: 769px) {
  .library-toolbar { padding-inline-end: 48px; }
}
.filters { display: flex; gap: 6px; flex-wrap: wrap; }
.src-row { margin-top: -4px; margin-bottom: 12px; }
.period-nav { display: flex; flex-wrap: wrap; align-items: end; gap: 8px 12px; margin-bottom: 18px; }
.period-field { display: grid; gap: 4px; }
.period-field label { font-size: 0.8125rem; color: var(--text-dim); }
.period-field select { min-inline-size: 7rem; }
.period-nav .btn { min-block-size: 34px; }
@media (pointer: coarse) {
  .period-field select { font-size: 1rem; }
  .period-field select, .period-nav .btn { min-block-size: 48px; }
}
.bd-filter { position: relative; display: inline-flex; }
.bd-menu {
  position: absolute; top: calc(100% + 4px); left: 0; z-index: 20; min-width: 104px;
  background: var(--bg-card); border: 1px solid var(--border); border-radius: 8px; padding: 4px;
  display: flex; flex-direction: column; box-shadow: 0 6px 18px rgba(0,0,0,.3);
}
.bd-menu-item {
  text-align: left; padding: 5px 10px; font-size: 12.5px; border: none; background: transparent;
  color: var(--text); border-radius: 6px; cursor: pointer;
}
.bd-menu-item:hover { background: rgba(255,255,255,.05); }
.bd-menu-item.on { color: var(--accent); }

@media (max-width: 768px) {
  .batch-bar { flex-wrap: wrap; top: 56px; }
  .batch-bar .spacer { display: none; }
  .grid { grid-template-columns: repeat(auto-fill, minmax(108px, 1fr)); gap: 10px; }
  .search-wrap { width: 100%; order: 3; }
  .search-box { width: 100%; }
  .info { padding: 7px 9px 9px; }
  .title { font-size: 12.5px; }
  .studio { display: none; }
}
.compact .library-toolbar { gap: 8px; }
.compact .library-toolbar .search-wrap { order: 0; width: 100%; }
.compact .search-box { width: 100%; min-height: 44px; font-size: 1rem; }
.compact .library-toolbar .btn, .compact .src-row .btn, .compact .bd-menu-item { min-height: 44px; }
.compact .tools-toggle { color: var(--text-dim); }
.compact .status-filters { flex-basis: 100%; }
.compact :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
</style>
