<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { api } from '../api'

const props = defineProps({ file: { type: Object, required: true }, title: String, number: Number })
const emit = defineEmits(['close', 'saved'])
const dialog = ref(null)
const endpoint = '/api/files/' + props.file.id + '/danmaku'
const filename = (props.file.path || props.file.name || '').split(/[\\/]/).pop()
const anime = ref(props.title || '')
const episode = ref('')
const reference = ref('')
const result = ref(null)
const merge = ref(false)
const selected = ref([])
const offsets = ref({})
const report = ref(null)
const busy = ref(false)
const error = ref('')
const message = ref('')
const existing = ref('')
const controller = new AbortController()
const names = { dandan_local: '弹弹play站内', dandan_combined: '弹弹play综合', bilibili: '哔哩哔哩', bahamut: '巴哈姆特动画疯', local: '本地 XML' }
const statuses = { ok: '可用', empty: '无结果', restricted: '访问受限', unconfigured: '未配置', unavailable: '不可用', manual: '需指定来源或集号' }
const key = c => c.source + ':' + c.id
const picks = computed(() => (result.value?.choices || []).filter(c => selected.value.includes(key(c)))
  .map(c => ({ source: c.source, id: c.id, shift: Number(offsets.value[key(c)] || 0) })))
const canSave = computed(() => report.value?.count > 0 && report.value.sources.every(s => s.status === 'ok'))
watch(picks, () => { report.value = null })
function changeMode() {
  if (!merge.value) selected.value = selected.value.slice(0, 1)
}
function choose(c) {
  const k = key(c)
  if (!merge.value) { selected.value = [k]; return }
  if (selected.value.includes(k)) { selected.value = selected.value.filter(i => i !== k); return }
  const retained = picks.value.filter(p => p.source !== c.source && (p.source === 'local' || c.source === 'local' ||
    (p.source !== 'dandan_combined' && c.source !== 'dandan_combined')))
  selected.value = [...retained.map(key), k]
}
const seconds = t => t == null ? '时长未知' : Math.floor(t / 60) + '分' + Math.floor(t % 60) + '秒'
async function lookup(initial = false) {
  if (busy.value) return
  busy.value = true; error.value = ''
  message.value = '正在查询分集…'
  const link = initial ? '' : reference.value.trim()
  try {
    const params = new URLSearchParams()
    if (!initial) {
      params.set('anime', anime.value.trim()); params.set('episode', episode.value.trim())
      params.set('reference', link)
    }
    const r = await api.get(endpoint + '/sources?' + params, controller.signal)
    if (controller.signal.aborted) return
    if (link) {
      const choices = new Map((result.value?.choices || []).filter(c => c.source !== 'local').map(c => [key(c), c]))
      for (const c of r.choices) choices.set(key(c), c)
      result.value = { ...r, sources: { ...result.value?.sources, ...r.sources }, choices: [...choices.values()] }
      selected.value = selected.value.filter(k => choices.has(k))
      offsets.value = { ...Object.fromEntries(r.choices.map(c => [key(c), c.shift])), ...offsets.value }
      if (reference.value.trim() === link) reference.value = ''
    } else {
      result.value = r
      selected.value = []
      offsets.value = Object.fromEntries(r.choices.map(c => [key(c), c.shift]))
    }
    existing.value = r.existing_url || ''
    message.value = r.choices.some(c => c.source !== 'local') ? '核对节目、集数和版本后选择来源。' :
      '没有找到网络候选，可指定集号或粘贴原始分集页。'
  } catch (e) { if (!controller.signal.aborted) error.value = e.message; message.value = '' }
  finally { busy.value = false }
}
async function execute(action) {
  if (busy.value || !picks.value.length) return
  busy.value = true; error.value = ''; message.value = ''
  const body = { picks: picks.value }
  try {
    if (action === 'preview') {
      report.value = await api.post(endpoint + '/preview-selection', body)
    } else if (action === 'browser') {
      const blob = await api.postBlob(endpoint + '/save-selection?browser=true', body)
      if (controller.signal.aborted) return
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob); a.download = filename.replace(/\.[^.]+$/, '') + '.xml'
      a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 30000)
      message.value = '已交给浏览器下载。'
    } else {
      const r = await api.post(endpoint + '/save-selection', body)
      existing.value = r.existing; emit('saved', props.file.id); message.value = '已保存 ' + r.count + ' 条弹幕。'
    }
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
onMounted(() => { dialog.value.showModal(); lookup(true) })
onUnmounted(() => controller.abort())
</script>

<template>
  <dialog ref="dialog" class="modal danmaku" aria-labelledby="danmaku-title" @close="emit('close')">
    <div class="row"><h3 id="danmaku-title">单集弹幕</h3><span class="spacer" />
      <button type="button" class="btn sm" autofocus @click="dialog.close()">关闭</button></div>
    <p class="filename">{{ filename }}</p>
    <p v-if="result" class="muted">本地第 {{ result.target.season || '?' }} 季 · {{ result.target.phase === 'preview' ? '先行版' : '正式版' }} · 本地集号 {{ result.target.episode_numbers.join(' / ') || '未知' }} · {{ seconds(result.target.duration) }}</p>
    <p v-if="result?.target.phase === 'preview'" role="note">先行集号可能与正片不同。请核对剪辑和时长后再选择，整体偏移只能校正固定时间差。</p>
    <a v-if="existing" :href="existing" download>下载已有 XML</a>
    <form class="search" @submit.prevent="lookup(false)">
      <label>番名<input v-model="anime" class="input" maxlength="160" /></label>
      <label>指定集号<input v-model="episode" class="input" placeholder="如 1 或 S1" pattern="[CSO]?[1-9][0-9]{0,4}" /></label>
      <label class="wide">原始分集页（选填）<input v-model="reference" class="input" maxlength="300"
        aria-describedby="danmaku-reference-help" placeholder="B 站 ep 或动画疯 sn 链接" /></label>
      <span id="danmaku-reference-help" class="muted wide">可逐个添加原始分集页，已有候选和选择会保留。</span>
      <button type="submit" class="btn sm" :disabled="busy">{{ reference.trim() ? '添加原始分集页' : '搜索来源' }}</button>
    </form>
    <p role="status">{{ message }}</p><p v-if="error" role="alert">{{ error }}</p>
    <template v-if="result">
      <div class="statuses"><span v-for="(s,id) in result.sources" :key="id">{{ names[id] }} · {{ s.message || (s.count ? s.count + ' 个候选' : statuses[s.status]) }}</span></div>
      <label><input v-model="merge" type="checkbox" :disabled="busy" @change="changeMode" /> 合并多个来源</label>
      <p v-if="merge" class="muted">综合版已包含关联平台。选择综合版将取消其他网络源。</p>
      <fieldset v-if="result.choices.length" :disabled="busy"><legend>分集与版本</legend>
        <div v-for="c in result.choices" :key="key(c)" class="choice">
          <label><input :type="merge ? 'checkbox' : 'radio'" name="episode-source" :checked="selected.includes(key(c))" @change="choose(c)" />
            <strong>{{ names[c.source] }}</strong> · {{ c.anime }} · {{ c.episode }}</label>
          <div class="muted">{{ c.season ? '第 '+c.season+' 季 · ' : '' }}{{ seconds(c.duration) }}<span v-if="c.source === 'bahamut' && c.duration">（约）</span>
            <span v-if="c.warnings.includes('season_mismatch')"> · 季号不同，请核对</span>
            <span v-if="c.warnings.includes('episode_mismatch')"> · 集号与本地不同，请核对</span>
            <span v-if="c.warnings.includes('duration_mismatch')"> · 时长差超过 15 秒，请核对剪辑或片头</span>
            <a v-if="c.url" :href="c.url" target="_blank" rel="noopener noreferrer">原始分集页</a></div>
          <label v-if="selected.includes(key(c))">偏移（秒，正值延后） <input class="input offset" type="number" step="0.1" min="-86400" max="86400" v-model.number="offsets[key(c)]" /></label>
        </div></fieldset>
      <button v-if="picks.length" class="btn" :disabled="busy" @click="execute('preview')">预览弹幕</button>
      <div v-if="report" role="status">
        <p v-for="s in report.sources" :key="s.source">{{ names[s.source] }} · {{ s.message || (s.count + ' 条，采用 ' + s.added + ' 条' + (s.clipped ? '，偏移后早于零点 ' + s.clipped + ' 条' : '')) }}</p>
        <p>导出共 {{ report.count }} 条</p>
        <div v-for="(s,i) in report.sample" :key="i">{{ s.time.toFixed(2) }} 秒 · {{ s.text }}</div>
        <div class="row"><button class="btn primary" :disabled="!canSave || busy || !!existing || result.sources.local.status === 'unavailable'" @click="execute('save')">保存到视频旁</button>
          <button class="btn" :disabled="!canSave || busy" @click="execute('browser')">下载到浏览器</button></div>
      </div>
    </template>
    <p class="muted"><a href="https://www.dandanplay.com/" target="_blank" rel="noopener noreferrer">弹弹play开放弹幕网络</a></p>
  </dialog>
</template>

<style scoped>
.danmaku { margin:auto; width:min(42rem,94vw); max-height:88vh; color:var(--text) }
.danmaku::backdrop { background:rgb(0 0 0 / .55) }
.danmaku p, .search, fieldset, .row { margin:.7rem 0 }
.filename,.choice { overflow-wrap:anywhere }
.search { display:grid; grid-template-columns:minmax(0,2fr) minmax(0,1fr); gap:.6rem }
.search .input { width:100% } .wide { grid-column:1/-1 }
.statuses { display:flex; flex-wrap:wrap; gap:.5rem 1rem; font-size:.85rem; margin-bottom:.8rem }
fieldset { border:1px solid var(--border); border-radius:8px; max-height:36vh; overflow:auto }
.choice { padding:.45rem } .offset { width:6rem } .choice a { margin-left:.6rem }
</style>
