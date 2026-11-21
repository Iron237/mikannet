<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { api } from '../api'

const row = ref(null)
const bytes = ref(null)
const visible = ref(false)
const foreground = ref(!document.hidden)
let observer
function onVisibility() { foreground.value = !document.hidden }

onMounted(() => {
  observer = new IntersectionObserver(([entry]) => { visible.value = entry.isIntersecting })
  observer.observe(row.value.parentElement)
  document.addEventListener('visibilitychange', onVisibility)
})
onUnmounted(() => {
  observer?.disconnect()
  document.removeEventListener('visibilitychange', onVisibility)
})

watch(() => visible.value && foreground.value, (active, _, onCleanup) => {
  if (!active) return
  const controller = new AbortController()
  let timer
  async function refresh() {
    let delay = 30000
    try {
      const result = await api.get('/api/system/storage-usage', controller.signal)
      if (controller.signal.aborted) return
      bytes.value = result.status === 'ready' ? result.video_bytes : null
      if (result.status === 'scanning') delay = 2000
      else if (result.status === 'ready') delay = 300000
    } catch {
      if (!controller.signal.aborted) bytes.value = null
    } finally {
      if (!controller.signal.aborted) timer = setTimeout(refresh, delay)
    }
  }
  onCleanup(() => { controller.abort(); clearTimeout(timer) })
  refresh()
})

const size = computed(() => {
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']
  let value = bytes.value
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit++ }
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 2 }) + ' ' + units[unit]
})
</script>

<template>
  <div ref="row">
    <dl v-if="bytes != null" class="usage">
      <dt>番剧视频占用</dt><dd>{{ size }}</dd>
    </dl>
  </div>
</template>

<style scoped>
.usage { display: flex; align-items: baseline; flex-wrap: wrap; gap: 6px 16px; margin: 0 0 12px; }
dt { color: var(--text-dim); }
dd { margin: 0; font-size: 1.15rem; font-weight: 650; font-variant-numeric: tabular-nums; }
</style>
