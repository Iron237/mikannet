<script setup>
import { computed, ref, watch } from 'vue'
import { api, fmtSize } from '../api'
import Icon from './Icon.vue'
import Chips from './Chips.vue'

const props = defineProps({
  bangumiId: { type: Number, required: true },     // mikan_bangumi_id
  subgroupId: { type: String, required: true },
  include: { type: String, default: '' },
  exclude: { type: String, default: '' },
  excludeBatch: { type: [Boolean, null], default: null },
  releaseFilter: { type: Object, default: null },
  episodeOffset: { type: Number, default: null },
  editable: { type: Boolean, default: true },
  // 手动勾选偏差:{ guid: true(强制下) / false(强制排除) },与规则结果一致时自动清除
  overrides: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['stats', 'update:overrides'])

const items = ref([])
const loading = ref(false)
const loadError = ref('')
const health = ref({})        // torrent_url → {seeders, leechers} | {error}
const healthLoading = ref(false)

function isChecked(it) {
  return props.overrides[it.guid] ?? it.pass
}

function toggle(it) {
  setOverride(it, !isChecked(it))
  emitAll()
}

function setOverride(it, target) {
  if (target === it.pass) delete props.overrides[it.guid]
  else props.overrides[it.guid] = target
}

function bulk(mode) {
  // mode: 'all' 全选 | 'none' 清空 | 'rule' 恢复规则默认
  for (const it of items.value) {
    if (mode === 'rule') delete props.overrides[it.guid]
    else setOverride(it, mode === 'all')
  }
  emitAll()
}

function emitAll() {
  emit('update:overrides', { ...props.overrides })
  emit('stats', { pass: items.value.filter(isChecked).length, total: items.value.length })
}

const coverage = computed(() => {
  const selected = items.value.filter(it => isChecked(it) && it.phase !== 'preview' && it.chips?.ep_type === 'regular')
  const numbered = selected.map(it => ({
    numbers: (it.episodes_full || []).filter(n => Number.isInteger(n) && n > 0),
    coverage: it.episode_coverage,
  })).filter(it => it.numbers.length)
  const canonical = numbered.length > 0 && numbered.every(it => it.coverage?.canonical_numbers?.length)
  const eps = new Set(numbered.flatMap(it => canonical ? it.coverage.canonical_numbers : it.numbers))
  const covered = [...eps].sort((a, b) => a - b)
  const missing = []
  if (canonical) {
    const { expected_start: start, expected_count: count } = numbered[0].coverage
    for (let n = start; n < start + count; n++) if (!eps.has(n)) missing.push(n)
  }
  return { covered, missing, canonical }
})

function fmtRange(nums) {
  if (!nums.length) return '无'
  const parts = []
  let s = nums[0], p = nums[0]
  for (const n of nums.slice(1).concat([NaN])) {
    if (n === p + 1) { p = n; continue }
    parts.push(s === p ? `${s}` : `${s}-${p}`)
    s = p = n
  }
  return parts.join(', ')
}

async function load(signal) {
  try {
    const p = new URLSearchParams({
      bangumi_id: props.bangumiId, subgroup_id: props.subgroupId,
      include: props.include.replace(/[,，]/g, ' '),
      exclude: props.exclude.replace(/[,，]/g, ' '),
      exclude_batch: props.excludeBatch === null ? false : props.excludeBatch,
    })
    if (props.releaseFilter) {
      p.set('resolution', props.releaseFilter.resolution)
      p.set('subtitle_language', props.releaseFilter.subtitle_language)
    }
    if (props.episodeOffset !== null) p.set('episode_offset', props.episodeOffset)
    const result = await api.get(`/api/search/preview?${p}`, signal)
    if (signal.aborted) return
    items.value = result
    emitAll()
  } catch (e) {
    if (signal.aborted) return
    items.value = []
    loadError.value = e.message
    emit('stats', { pass: -1, total: 0, error: e.message })
  }
  loading.value = false
}

async function checkHealth() {
  healthLoading.value = true
  try {
    const urls = items.value.map(i => i.torrent_url).filter(Boolean).slice(0, 40)
    health.value = await api.post('/api/search/scrape', { torrent_urls: urls })
  } catch { /* 忽略 */ }
  healthLoading.value = false
}

const retryKey = ref(0)
watch(() => [props.bangumiId, props.subgroupId, props.include, props.exclude, props.excludeBatch,
  props.releaseFilter?.resolution, props.releaseFilter?.subtitle_language, props.episodeOffset, retryKey.value], (_, previous, onCleanup) => {
  const controller = new AbortController()
  items.value = []
  loadError.value = ''
  loading.value = true
  emit('stats', { pass: -1, total: 0 })
  const timer = setTimeout(() => load(controller.signal), previous ? 350 : 0)
  onCleanup(() => { clearTimeout(timer); controller.abort() })
}, { immediate: true })
</script>

<template>
  <div>
    <div class="row" style="margin: 14px 0 8px; flex-wrap: wrap;">
      <strong style="font-size: 13px;">{{ editable ? '勾选要下载的源' : '按规则预览新来源' }}</strong>
      <span class="muted" style="font-size: 12px;">
        {{ loading ? '计算中…' : `已选 ${items.filter(isChecked).length} / ${items.length} 条` }}
      </span>
      <div class="spacer" />
      <template v-if="editable">
        <button class="btn sm" @click="bulk('all')">全选</button>
        <button class="btn sm" @click="bulk('none')">清空</button>
        <button class="btn sm" @click="bulk('rule')">按规则</button>
      </template>
      <button class="btn sm" :disabled="healthLoading" @click="checkHealth">
        <Icon name="zap" :size="13" /> {{ healthLoading ? '探测中…' : '检测活跃度' }}
      </button>
    </div>

    <p v-if="loadError" class="warn error">
      <Icon name="alert" :size="14" /> 源预览失败:{{ loadError }}。请重试后再保存。
      <button class="btn sm" @click="retryKey++">重试</button>
    </p>
    <div v-if="coverage.covered.length && !loading" class="coverage muted">
      {{ coverage.canonical ? '所选源覆盖正式集号' : '所选正片源的原标题集号' }}
      <b style="color: var(--green)">{{ fmtRange(coverage.covered) }}</b>
      <template v-if="coverage.canonical && coverage.missing.length">
        · 未覆盖 <b style="color: var(--red)">{{ fmtRange(coverage.missing) }}</b>（{{ coverage.missing.length }} 集）
      </template>
      <template v-else-if="coverage.canonical"> · 所选源覆盖全 {{ coverage.covered.length }} 集</template>
    </div>

    <p v-if="!loading && items.length && !items.some(isChecked)" class="warn">
      <Icon name="alert" :size="14" /> 当前没有任何源被选中 — 不会下载任何内容
    </p>
    <div class="preview-list">
      <label v-for="p in items" :key="p.guid" class="preview-item"
             :class="{ off: !isChecked(p) }" :title="p.title">
        <input type="checkbox" :disabled="!editable" :checked="isChecked(p)" @change="toggle(p)" />
        <Chips v-if="p.chips" :chips="p.chips" />
        <span v-else class="p-title">{{ p.title }}</span>
        <span v-if="p.phase === 'preview'" class="tag">先行版</span>
        <span v-if="overrides[p.guid] !== undefined" class="tag blue">手动</span>
        <span v-if="health[p.torrent_url]" class="tag"
              :class="(health[p.torrent_url].seeders ?? 0) > 0 ? 'green' : 'red'">
          {{ health[p.torrent_url].error ? '探测失败'
             : `${health[p.torrent_url].seeders} 做种 / ${health[p.torrent_url].leechers} 下载` }}
        </span>
        <div class="spacer" />
        <span class="muted reason">
          {{ isChecked(p) ? fmtSize(p.size) : (p.reason || '手动排除') }}
        </span>
      </label>
    </div>
  </div>
</template>

<style scoped>
.warn {
  color: var(--accent); font-size: 12.5px; margin-bottom: 8px;
  background: #2a2113; border: 1px solid var(--accent-dim);
  border-radius: 8px; padding: 7px 12px;
}
.warn.error { color: var(--red); border-color: var(--red); }
.coverage { font-size: 12.5px; margin-bottom: 8px; }
.preview-list {
  max-height: 36vh; overflow-y: auto; border: 1px solid var(--border);
  border-radius: 8px; padding: 4px;
}
.preview-item {
  display: flex; align-items: center; gap: 8px; padding: 6px 8px;
  border-radius: 6px; font-size: 12.5px; cursor: pointer; flex-wrap: wrap;
}
.preview-item:hover { background: var(--bg-hover); }
.preview-item.off { opacity: .5; }
.preview-item input { accent-color: var(--accent); flex-shrink: 0; }
.p-title { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 46%; }
.reason { font-size: 11.5px; flex-shrink: 0; }
</style>
