<script setup>
import { computed, ref, watch } from 'vue'
import { chapterCategories, workKinds } from '../classification'
import Icon from './Icon.vue'

const props = defineProps({ bangumi: Object, episodeFile: Function, episodeTitle: Function, switching: Boolean })
const emit = defineEmits(['play', 'phase'])
const group = ref('')
const page = ref(0)
const pageSize = 12
const groups = computed(() => {
  const result = new Map()
  function add(key, item) {
    if (!result.has(key)) result.set(key, [])
    result.get(key).push(item)
  }
  for (const ep of props.bangumi.episodes) {
    const file = props.episodeFile(ep)
    add(ep.type, { label: props.episodeTitle(ep), number: ep.type === 'regular' ? ep.number : null,
      file: file?.stream_url && file.exists !== false ? file : null })
  }
  for (const file of props.bangumi.unmapped_files || []) {
    add('files', { label: file.name, number: null, file: file.stream_url && file.exists !== false ? file : null })
  }
  return result
})
const groupName = key => key === 'files' ? (props.bangumi.numbered ? '其他文件' : '影片 / 版本') : chapterCategories[key] || key
watch(groups, available => {
  if (!available.has(group.value)) {
    const keys = [...new Set(['regular', ...(!props.bangumi.numbered ? ['files'] : []), ...available.keys()])]
    group.value = keys.find(key => available.get(key)?.some(item => item.file)) || available.keys().next().value || ''
  }
}, { immediate: true })
const entries = computed(() => groups.value.get(group.value) || [])
const pageCount = computed(() => Math.ceil(entries.value.length / pageSize))
watch(entries, items => {
  const first = items.findIndex(item => item.file)
  page.value = Math.floor(Math.max(0, first) / pageSize)
}, { immediate: true })
const visible = computed(() => entries.value.slice(page.value * pageSize, (page.value + 1) * pageSize))
const firstPlayable = computed(() => visible.value.find(item => item.file))
const readyCount = computed(() => entries.value.filter(item => item.file).length)
function play(item) {
  if (item?.file && !props.switching) emit('play', item.file, item.number)
}
function rangeLabel(index) {
  const start = index * pageSize
  const end = Math.min(start + pageSize, entries.value.length) - 1
  if (group.value === 'regular') return entries.value[start].label + ' 至 ' + entries.value[end].label
  return (start + 1) + ' – ' + (end + 1)
}
</script>

<template>
  <section class="watch" aria-labelledby="watch-title">
    <header class="cover" :style="bangumi.backdrop ? { backgroundImage: 'linear-gradient(90deg, var(--bg) 12%, rgba(14,17,23,.8)), url(' + bangumi.backdrop + ')' } : {}">
      <img v-if="bangumi.poster" :src="bangumi.poster" alt="" width="68" height="92" />
      <div>
        <div class="muted meta">{{ [workKinds[bangumi.kind], bangumi.season].filter(Boolean).join(' · ') }}</div>
        <h1 id="watch-title">{{ bangumi.title }}</h1>
        <div class="meta">{{ [bangumi.airing_status === 'airing' ? '连载中' : '已完结', bangumi.eps_total ? '全 ' + bangumi.eps_total + ' 话' : ''].filter(Boolean).join(' · ') }}</div>
      </div>
    </header>
    <div class="selection">
      <button v-if="firstPlayable" class="btn primary start" :disabled="switching" @click="play(firstPlayable)">
        <Icon name="play" :size="19" /><span>播放{{ group === 'files' ? ' · ' : '' }}{{ firstPlayable.label }}</span>
      </button>
      <div class="heading">
        <h2>选集播放</h2>
        <span class="muted">{{ readyCount }} / {{ entries.length }} 可播</span>
      </div>
      <div v-if="bangumi.has_preview || groups.size > 1 || pageCount > 1" class="switches">
        <select v-if="bangumi.has_preview" class="input" aria-label="放送阶段" :value="bangumi.phase" :disabled="switching"
                @change="emit('phase', $event.target.value)">
          <option value="official">正式版</option><option value="preview">先行版</option>
        </select>
        <select v-if="groups.size > 1" v-model="group" class="input" aria-label="章节类型">
          <option v-for="key in groups.keys()" :key="key" :value="key">{{ groupName(key) }}</option>
        </select>
        <select v-if="pageCount > 1" v-model="page" class="input" aria-label="集数范围">
          <option v-for="n in pageCount" :key="n" :value="n - 1">{{ rangeLabel(n - 1) }}</option>
        </select>
      </div>
      <p v-if="!readyCount" class="muted empty">当前{{ group ? groupName(group) : '分集' }}暂无可播放文件。</p>
      <p v-else-if="!firstPlayable" class="muted empty">此范围暂无可播放文件，可切换集数范围。</p>
      <div class="episodes" :class="{ filenames: group === 'files' }">
        <button v-for="(item, index) in visible" :key="index" class="btn episode" :disabled="!item.file || switching"
                :aria-label="item.file ? '播放' + item.label : item.label + '，暂无文件'" @click="play(item)">
          {{ item.number ?? item.label }}
        </button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.watch { background: var(--bg-card); border: 1px solid var(--border); border-radius: 14px; overflow: hidden; }
.cover { display: flex; align-items: center; gap: 14px; padding: 14px; background-color: var(--bg); background-size: cover; background-position: center 32%; }
.cover img { flex: none; object-fit: cover; border-radius: 7px; }
.cover h1 { font-size: clamp(1.12rem, 4.7vw, 1.5rem); line-height: 1.3; margin: 4px 0 6px; overflow-wrap: anywhere; }
.meta { font-size: .8rem; }
.selection { padding: 14px; }
.start { justify-content: center; width: 100%; min-height: 48px; font-size: 1rem; }
.start span { overflow: hidden; text-overflow: ellipsis; }
.start svg { flex: none; }
.heading { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; margin: 12px 0 8px; }
.heading h2 { font-size: 1rem; }
.heading span, .empty { font-size: .82rem; }
.empty { margin-bottom: 8px; }
.switches { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.switches select { width: auto; max-width: 100%; min-height: 44px; font-size: 1rem; }
.episodes { display: grid; grid-template-columns: repeat(auto-fill, minmax(45px, 1fr)); gap: 8px; }
.episodes.filenames { grid-template-columns: 1fr; }
.episode { justify-content: center; min-height: 44px; padding: 4px; white-space: normal; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.episode:disabled { border-style: dashed; }
.watch :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
</style>
