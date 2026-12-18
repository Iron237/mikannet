<script setup>
import { computed, ref, onMounted } from 'vue'
import { api } from '../api'
import { exportNewShows } from '../newShowsPoster'
import { exportPoster } from '../annualPoster'

const labels = { studio: '制作公司', genres: '题材', voice_actors: '声优', favorite_characters: '喜欢的角色' }
const count = ref(12)
const year = ref(new Date().getFullYear())
const report = ref(null)
const picks = ref({})
const scope = ref('new')
const message = ref('')
const busy = ref(false)
const dirty = ref(false)
const options = computed(() => (report.value?.items || []).filter(b =>
  scope.value === 'all' || (scope.value === 'new' ? b.period_year === year.value :
    scope.value === 'rss' ? b.subscribed && b.year === year.value : b.finished)))
const byId = computed(() => new Map(report.value?.items.map(b => [b.id, b])))
const cards = computed(() => report.value?.awards.map(label => ({ label, show: byId.value.get(picks.value[label]) })) || [])
async function load(delta = 0) {
  if (dirty.value && !confirm('放弃还未保存的提名？')) return
  year.value += delta
  busy.value = true
  message.value = ''
  report.value = null
  dirty.value = false
  try {
    report.value = await api.get('/api/journal/annual/' + year.value)
    picks.value = { ...report.value.picks }
    scope.value = report.value.library_new ? 'new' : 'all'
  } catch (e) { message.value = e.message }
  finally { busy.value = false }
}
function choose(label, value) {
  if (value) picks.value[label] = Number(value)
  else delete picks.value[label]
  dirty.value = true
  message.value = '有未保存的提名'
}
async function save() {
  busy.value = true
  try {
    await api.put('/api/journal/annual/' + year.value, { picks: picks.value })
    message.value = '提名已保存，仅在本实例可见'
    dirty.value = false
  } catch (e) { message.value = e.message }
  finally { busy.value = false }
}
const exporting = ref(false)
async function downloadShows() {
  busy.value = exporting.value = true
  try { await exportNewShows(report.value) }
  catch (e) { message.value = '新番长图导出失败 · ' + e.message }
  finally { busy.value = exporting.value = false }
}
async function download() {
  busy.value = true
  try { await exportPoster(report.value, cards.value.slice(0, count.value)) }
  catch (e) { message.value = '导出失败 · ' + e.message }
  finally { busy.value = false }
}
onMounted(() => load())
</script>

<template>
  <div class="page annual">
    <header class="row">
      <button class="btn" :disabled="busy || year <= 1900" @click="load(-1)" aria-label="上一年">‹</button>
      <h1>{{ year }} 年度追番</h1>
      <button class="btn" :disabled="busy || year >= new Date().getFullYear()" @click="load(1)" aria-label="下一年">›</button>
    </header>
    <p role="status">{{ message }}</p>
    <button v-if="!report && !busy" class="btn" @click="load()">重试</button>
    <template v-if="report">
      <section class="card stats">
        <div v-for="(value, label) in {正式订阅:report.subscribed,库内新番:report.library_new,往年补订:report.older,亲自看完:report.finished}" :key="label">
          <strong>{{ value }}</strong>{{ label }}
        </div>
      </section>
      <div class="row collection">
        <span class="muted">按番剧库首播季度统计，含本地导入、自动补全和 BD</span>
        <button class="btn primary" :disabled="busy || !report.library_new" @click="downloadShows">
          {{ exporting ? '正在生成长图…' : '导出全部新番（' + report.library_new + ' 部）' }}
        </button>
      </div>
      <div class="quarters">
        <div v-for="(n, i) in report.library_quarters" :key="i">{{ ['冬季', '春季', '夏季', '秋季'][i] }}　{{ n }} 部
          <div class="track"><div :style="{ width: (100*n/Math.max(1,...report.library_quarters)) + '%' }" /></div>
        </div>
      </div>
      <p class="muted">库内新番按作品去重，季度未知的作品也会导出。正式订阅按本年度添加的 RSS 统计，其中新番 {{ report.new }} 部。看完数来自观看记录。</p>
      <div class="favorites">
        <template v-for="(label,key) in labels" :key="key">
          <p v-if="report.favorites[key].length">{{ label }} · {{ report.favorites[key].map(([name,n]) => name + ' × ' + n).join('　') }}</p>
        </template>
      </div>
      <div class="row controls">
        <h2>我的年度提名</h2>
        <select class="input" v-model="scope" aria-label="候选范围">
          <option value="new">库内全部新番</option><option value="rss">正式订阅新番</option><option value="finished">当年看完</option><option value="all">全部候选</option>
        </select>
        <button class="btn primary" :disabled="busy || !dirty" @click="save">保存提名</button>
        <select class="input" v-model.number="count" aria-label="导出布局">
          <option :value="12">全部 12 项</option><option :value="9">前 9 项</option>
        </select>
        <button class="btn" :disabled="busy" @click="download">导出提名长图</button>
      </div>
      <p class="muted">点击海报选择作品 · {{ options.length }} 部候选 · 切换范围保留已选提名</p>
      <section class="grid">
        <article v-for="{ label, show } in cards" :key="label" class="card">
          <h3>{{ label }}</h3>
          <img v-if="show?.poster" :src="show.poster" alt="" />
          <div v-else class="empty">{{ show ? '暂无海报' : '＋' }}</div>
          <b>{{ show?.title || '未提名' }}</b>
          <select :aria-label="label" :disabled="busy" :value="show?.id || ''" @change="choose(label, $event.target.value)">
            <option value="">未提名</option>
            <option v-if="show && !options.includes(show)" :value="show.id">{{ show.title }}</option>
            <option v-for="b in options" :key="b.id" :value="b.id">{{ b.title }}</option>
          </select>
        </article>
      </section>
      <h2>候选片单</h2>
      <RouterLink v-for="b in options" :key="b.id" :to="'/bangumi/'+b.id" class="entry">
        <span>{{ b.title }}</span><small>{{ b.status || '填写记录' }} {{ b.user_score == null ? '' : '· '+b.user_score+' 分' }} ›</small>
      </RouterLink>
    </template>
  </div>
</template>

<style scoped>
.annual { max-width:960px; margin:auto }
header { gap:16px }
h1 { font-size:clamp(21px,4vw,32px) }
h2 { font-size:18px }
.stats,.quarters { display:grid; grid-template-columns:repeat(4,1fr); gap:10px; margin:18px 0; font-size:clamp(12px,2vw,15px) }
.stats { padding:20px 8px; text-align:center; background:linear-gradient(120deg,#332538,#1d2433) }
strong { display:block; font-size:clamp(25px,5vw,44px); color:var(--accent) }
.track { margin-top:6px; background:var(--border); border-radius:4px; overflow:hidden }
.track div { background:var(--accent); height:6px }
.favorites { margin-top:14px; line-height:2; color:#ffcfaa }
.collection { flex-wrap:wrap; justify-content:space-between; gap:10px }
.controls { flex-wrap:wrap; margin:28px 0 8px; gap:10px }
.controls select { width:auto }
.grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:clamp(6px,2vw,18px); margin:14px 0 28px }
article { position:relative; overflow:hidden; text-align:center; padding:0 }
article:focus-within,article:hover { outline:2px solid var(--accent) }
article select { position:absolute; inset:0; width:100%; height:100%; cursor:pointer; opacity:0 }
h3 { background:#422f30; color:#ffcfaa; padding:7px 0; font-size:clamp(13px,2vw,17px) }
img,.empty { width:100%; aspect-ratio:4/5; object-fit:cover; object-position:50% 25%; display:block }
.empty { display:grid; place-items:center; color:var(--text-dim); background:var(--bg-hover); font-size:18px }
b { display:block; font-size:clamp(11px,2vw,15px); padding:8px; overflow-wrap:anywhere }
.entry { display:flex; justify-content:space-between; gap:12px; border-bottom:1px solid var(--border); padding:12px 0 }
small,[role=status] { color:var(--accent); flex-shrink:0 }
</style>
