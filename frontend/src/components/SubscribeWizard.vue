<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, fmtSize } from '../api'
import RulePreview from './RulePreview.vue'
import GroupRecommendation from './GroupRecommendation.vue'
import Icon from './Icon.vue'
import Chips from './Chips.vue'
import BdImportWizard from './BdImportWizard.vue'

const props = defineProps({
  // 从番剧详情页打开时预设,直接跳到选字幕组
  preset: { type: Object, default: null },   // { mikan_bangumi_id, title }
})
const emit = defineEmits(['close', 'created'])

const step = ref(1)
const keyword = ref('')
const searching = ref(false)
const results = ref([])
const picked = ref(null)
const detail = ref(null)
const group = ref(null)
const submitting = ref(false)
const error = ref('')
const previewStats = ref({ pass: -1, total: 0, error: '' })
const overrides = ref({})   // guid → true(强制下)/false(强制排除)
// 添加 BD 源:入库 → 选一套已扫描的 BD 原盘绑定 → 正片导入向导
const router = useRouter()
const bdStep = ref(false)
const bdBusy = ref(false)
const bdError = ref('')
const bdReleases = ref([])
const bdBangumiId = ref(null)
const bdImportRel = ref(null)

const form = ref({
  include_keywords: '',
  exclude_keywords: '',
  exclude_batch: true,
  backfill: true,
  apply_release_filter: false,
})

async function search() {
  if (!keyword.value.trim()) return
  searching.value = true
  error.value = ''
  try {
    results.value = await api.get(`/api/search?keyword=${encodeURIComponent(keyword.value)}`)
  } catch (e) { error.value = e.message }
  searching.value = false
}

async function pick(r) {
  picked.value = r
  step.value = 2
  detail.value = null
  try {
    detail.value = await api.get(`/api/search/bangumi/${r.mikan_bangumi_id}`)
  } catch (e) { error.value = e.message }
}

function pickGroup(g) {
  group.value = g
  overrides.value = {}
  previewStats.value = { pass: -1, total: 0, error: '' }
  step.value = 3
}

async function enterBdFlow() {
  bdBusy.value = true; bdError.value = ''
  try {
    const b = await api.post('/api/bangumi/from-mikan',
      { mikan_bangumi_id: picked.value.mikan_bangumi_id, title: picked.value.title })
    bdBangumiId.value = b.id
    const all = await api.get('/api/bd/releases')
    // 候选:BDRip 且(未绑定 或 已绑到这部番)
    bdReleases.value = all.filter(r => r.source_kind === 'bdrip' && (!r.bangumi_id || r.bangumi_id === b.id))
    bdStep.value = true
  } catch (e) { bdError.value = e.message }
  finally { bdBusy.value = false }
}
async function pickBdRelease(r) {
  bdError.value = ''
  try {
    if (r.bangumi_id !== bdBangumiId.value) {
      await api.patch(`/api/bd/releases/${r.id}`, { bangumi_id: bdBangumiId.value })
    }
    bdImportRel.value = [{ ...r, bangumi_id: bdBangumiId.value }]
  } catch (e) { bdError.value = e.message }
}
function goScanBd() { emit('close'); router.push('/bd') }
function onBdDone() { bdImportRel.value = null; emit('close'); router.push(`/bangumi/${bdBangumiId.value}`) }

async function submit() {
  submitting.value = true
  error.value = ''
  try {
    const created = await api.post('/api/subscriptions', {
      mikan_bangumi_id: picked.value.mikan_bangumi_id,
      mikan_subgroup_id: group.value.subgroup_id,
      subgroup_name: group.value.name,
      include_keywords: form.value.include_keywords.split(/[,，\s]+/).filter(Boolean),
      exclude_keywords: form.value.exclude_keywords.split(/[,，\s]+/).filter(Boolean),
      release_filter: form.value.apply_release_filter ? detail.value.release_filter : null,
      pinned_guids: form.value.backfill ? Object.keys(overrides.value).filter(g => overrides.value[g] === true) : [],
      blocked_guids: form.value.backfill ? Object.keys(overrides.value).filter(g => overrides.value[g] === false) : [],
      exclude_batch: form.value.exclude_batch,
      backfill: form.value.backfill,
    })
    emit('created', created)
    emit('close')
  } catch (e) {
    error.value = e.message
    submitting.value = false
  }
}

onMounted(() => {
  if (props.preset) pick(props.preset)
})
</script>

<template>
  <div class="modal-mask" @click.self="emit('close')">
    <div class="modal" style="width: min(840px, 94vw);">
      <div class="row" style="margin-bottom: 16px;">
        <h3>添加订阅</h3>
        <span class="muted">— 第 {{ step }} / 3 步</span>
        <div class="spacer" />
        <button class="btn sm" title="关闭添加订阅" aria-label="关闭添加订阅"
                @click="emit('close')"><Icon name="close" :size="13" /></button>
      </div>

      <p v-if="error" style="color: var(--red); margin-bottom: 12px;">{{ error }}</p>

      <!-- 步骤 1:搜索 -->
      <template v-if="step === 1">
        <div class="row" style="margin-bottom: 14px;">
          <input v-model="keyword" class="input" placeholder="搜索蜜柑番剧,如:药屋少女"
                 @keyup.enter="search" autofocus />
          <button class="btn primary" :disabled="searching" @click="search">
            {{ searching ? '搜索中…' : '搜索' }}
          </button>
        </div>
        <div class="search-grid">
          <div v-for="r in results" :key="r.mikan_bangumi_id" class="search-item" @click="pick(r)">
            <img v-if="r.cover" :src="r.cover" :alt="r.title" loading="lazy" />
            <div v-else class="no-cover">无封面</div>
            <div class="search-title">{{ r.title }}</div>
          </div>
        </div>
      </template>

      <!-- 步骤 2:选字幕组(能力摘要 chips) -->
      <template v-if="step === 2">
        <div class="row" style="margin-bottom: 12px;">
          <button v-if="bdStep" class="btn sm" @click="bdStep = false"><Icon name="arrow-left" :size="13" /> 返回选字幕组</button>
          <button v-else-if="!props.preset" class="btn sm" @click="step = 1"><Icon name="arrow-left" :size="13" /> 返回</button>
          <strong>{{ picked.title }}</strong>
          <div class="spacer" />
          <button v-if="!bdStep" class="btn sm" :disabled="bdBusy" @click="enterBdFlow">
            <Icon name="disc" :size="13" /> {{ bdBusy ? '准备中…' : '添加 BD 源' }}
          </button>
        </div>

        <!-- BD 源:选一套已扫描的 BD 原盘绑定到这部番 → 进入正片导入向导 -->
        <template v-if="bdStep">
          <p v-if="bdError" style="color: var(--red); font-size: 12.5px; margin-bottom: 8px;">{{ bdError }}</p>
          <p class="muted" style="font-size: 12.5px; margin-bottom: 10px;">
            选一套已扫描的 BD 原盘绑定到《{{ picked.title }}》,随后进入正片导入向导(BD 视频按集号设为正片、替换 web)。
          </p>
          <div v-if="!bdReleases.length" class="muted" style="padding: 14px 4px; font-size: 13px;">
            还没有可用的 BD 原盘 — 先去「BD 收藏」页点「扫描 BD」识别下载根里的 BDRip,再回来添加。
            <div style="margin-top: 10px;"><button class="btn sm" @click="goScanBd"><Icon name="disc" :size="13" /> 去 BD 收藏扫描</button></div>
          </div>
          <div v-else class="group-list">
            <div v-for="r in bdReleases" :key="r.id" class="group-item" @click="pickBdRelease(r)">
              <div class="row">
                <Icon name="disc" :size="15" class="muted" />
                <strong class="bd-rel-title">{{ r.title }}</strong>
                <span v-if="r.bangumi_id === bdBangumiId" class="tag green">已绑定</span>
                <div class="spacer" />
                <span v-if="r.total_size" class="tag">{{ fmtSize(r.total_size) }}</span>
              </div>
            </div>
          </div>
        </template>

        <!-- 字幕组选择 -->
        <div v-else-if="!detail" class="muted">加载字幕组…</div>
        <div v-else class="group-list">
          <p v-if="!detail.subgroups.length" class="muted">蜜柑还没有列出这部番剧的字幕组。</p>
          <button v-for="g in detail.subgroups" :key="g.subgroup_id" class="group-item"
                  type="button" :disabled="g.subscribed" @click="pickGroup(g)">
            <div class="row">
              <strong>{{ g.name }}</strong>
              <span class="tag">{{ g.torrent_count }} 个种子</span>
              <span v-if="g.subscribed" class="tag">{{ g.subscription_enabled ? '已订阅' : '已订阅 · 已停用' }}</span>
            </div>
            <!-- 能力摘要:该组发布过的分辨率/字幕语言/片源/有无合集 -->
            <GroupRecommendation :result="g.recommendation" />
            <div v-if="g.caps" class="caps">
              <span v-for="r in g.caps.resolutions" :key="'r' + r" class="tag blue">{{ r }}</span>
              <span v-for="l in g.caps.subtitle_langs" :key="'l' + l" class="tag green">{{ l }}</span>
              <span v-for="s in g.caps.sources" :key="'s' + s" class="tag" :class="s === 'BD' ? 'accent' : ''">{{ s }}</span>
              <span v-if="g.caps.has_batch" class="tag">含合集</span>
              <span v-if="!g.caps.resolutions.length && !g.caps.subtitle_langs.length" class="muted" style="font-size: 11.5px;">无法解析能力</span>
            </div>
            <!-- 最近发布:逐条 chips(原标题移到 hover) -->
            <div class="recent-list">
              <div v-for="(t, i) in (g.recent || []).slice(0, 3)" :key="i" class="recent-row" :title="t.title">
                <Chips :chips="t.chips" />
              </div>
            </div>
          </button>
        </div>
      </template>

      <!-- 步骤 3:规则 + 全部源实时预览 -->
      <template v-if="step === 3">
        <div class="row" style="margin-bottom: 12px;">
          <button class="btn sm" @click="step = 2"><Icon name="arrow-left" :size="13" /> 返回</button>
          <strong>{{ picked.title }}</strong>
          <span class="tag accent">{{ group.name }}</span>
          <div class="spacer" />
          <button class="btn primary" :disabled="submitting || (form.backfill && previewStats.pass <= 0)"
                  :title="form.backfill && previewStats.pass === 0 ? '当前规则没有匹配历史条目' : ''"
                  @click="submit">
            {{ submitting ? '创建中…' : '创建订阅' }}
          </button>
        </div>
        <div class="form-grid">
          <label>包含关键词(全部满足,空格分隔)
            <input v-model="form.include_keywords" class="input" placeholder="如:1080 内封" />
          </label>
          <label>排除关键词(任一命中即排除)
            <input v-model="form.exclude_keywords" class="input" placeholder="如:720" />
          </label>
          <label>合集策略
            <select v-model="form.exclude_batch" class="input">
              <option :value="true">总是排除合集</option>
              <option :value="false">总是允许合集</option>
            </select>
          </label>
          <label>历史剧集
            <select v-model="form.backfill" class="input">
              <option :value="true">补齐全部历史</option>
              <option :value="false">只追新剧集</option>
            </select>
          </label>
        </div>

        <label v-if="detail?.release_filter" class="row" style="margin-top: 12px">
          <input v-model="form.apply_release_filter" type="checkbox" />
          按当前偏好筛选此订阅 · {{ detail.release_filter.resolution }} ·
          {{ detail.release_filter.subtitle_language === '不限' ? '字幕不限' : detail.release_filter.subtitle_language }}
        </label>
        <p v-if="detail?.release_filter" class="muted">保存时固定分辨率和字幕语言，可在订阅规则中修改。BD 偏好用于推荐排序。</p>
        <p v-if="!form.backfill" class="muted">首次检查会记下源里已有的条目，之后只下载新出现且符合规则的条目。</p>
        <RulePreview v-else :bangumi-id="picked.mikan_bangumi_id" :subgroup-id="group.subgroup_id"
                     :include="form.include_keywords" :exclude="form.exclude_keywords"
                     :release-filter="form.apply_release_filter ? detail?.release_filter : null"
                     :exclude-batch="form.exclude_batch"
                     :overrides="overrides"
                     @update:overrides="overrides = $event"
                     @stats="previewStats = $event" />
      </template>

      <!-- 正片导入向导(绑定 BD 原盘后弹出,叠在本向导之上)-->
      <BdImportWizard v-if="bdImportRel" :releases="bdImportRel" @close="bdImportRel = null" @done="onBdDone" />
    </div>
  </div>
</template>

<style scoped>
.search-grid {
  display: grid; grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: 12px; max-height: 50vh; overflow-y: auto;
}
.search-item {
  cursor: pointer; border-radius: 8px; overflow: hidden;
  border: 1px solid var(--border); background: #0b0e14; transition: all .15s;
}
.search-item:hover { border-color: var(--accent); }
.search-item img { width: 100%; aspect-ratio: 1; object-fit: cover; display: block; }
.no-cover {
  aspect-ratio: 1; display: flex; align-items: center; justify-content: center;
  color: var(--text-dim); font-size: 12px;
}
.search-title { padding: 7px 9px; font-size: 12.5px; }
.group-list { max-height: 55vh; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
.group-item {
  padding: 12px 14px; border: 1px solid var(--border); border-radius: 8px;
  cursor: pointer; transition: all .15s;
}
.group-item:hover { border-color: var(--accent); background: var(--bg-hover); }
button.group-item { text-align: left; color: inherit; background: transparent; font: inherit; }
button.group-item:disabled { cursor: default; opacity: .65; }
.bd-rel-title { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.caps { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }
.recent-list { margin-top: 8px; display: flex; flex-direction: column; gap: 5px;
  border-top: 1px dashed var(--border); padding-top: 8px; }
.recent-row { cursor: default; }
.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.form-grid label { font-size: 12.5px; color: var(--text-dim); display: flex; flex-direction: column; gap: 5px; }
.preview-list {
  max-height: 38vh; overflow-y: auto; border: 1px solid var(--border);
  border-radius: 8px; padding: 4px;
}
.preview-item {
  display: flex; align-items: center; gap: 8px; padding: 6px 8px;
  border-radius: 6px; font-size: 12.5px;
}
.preview-item:hover { background: var(--bg-hover); }
.preview-item.off { opacity: .45; }
.dot {
  width: 18px; height: 18px; border-radius: 50%; flex-shrink: 0;
  display: flex; align-items: center; justify-content: center;
  font-size: 11px; background: #3a2326; color: var(--red);
}
.dot.on { background: #1d3a26; color: var(--green); }
.p-title { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 55%; }
</style>
