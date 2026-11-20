<script setup>
import { ref } from 'vue'
import { api } from '../api'

const props = defineProps({ bangumiId: { type: Number, required: true } })
const emit = defineEmits(['select'])
const items = ref([])
const next = ref(null)
const busy = ref(false)
const scanned = ref(false)
const error = ref('')
const labels = { missing: '缺少 XML', existing: '已有 XML', unavailable: '路径不可用' }

function markSaved(id) {
  const entry = items.value.find(item => item.file_id === id)
  if (entry) entry.status = 'existing'
}
defineExpose({ markSaved })

async function scan(after = 0) {
  busy.value = true
  error.value = ''
  try {
    const r = await api.get('/api/files/danmaku/inventory/' + props.bangumiId + '?after_id=' + after)
    items.value = after ? items.value.concat(r.items) : r.items
    next.value = r.next_after_id
    scanned.value = true
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
</script>

<template>
  <details class="inventory">
    <summary>检查本番缺失弹幕</summary>
    <button class="btn sm" :disabled="busy" @click="scan()">扫描同名 XML</button>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="scanned">
      <p role="status">已检查 {{ items.length }} 个视频，{{ items.filter(i => i.status === 'missing').length }} 个缺少 XML。</p>
      <ul><li v-for="item in items.filter(i => i.status !== 'existing')" :key="item.file_id">
        {{ item.name }} · {{ labels[item.status] }}
        <button v-if="item.status === 'missing'" class="btn sm" @click="emit('select', { id: item.file_id, name: item.name })">选择弹幕</button>
      </li></ul>
      <button v-if="next" class="btn sm" :disabled="busy" @click="scan(next)">检查下一页</button>
    </template>
  </details>
</template>

<style scoped>
.inventory { margin: .8rem 0; overflow-wrap: anywhere }
summary { cursor: pointer; margin-bottom: .6rem }
li { margin: .4rem 0 }
</style>
