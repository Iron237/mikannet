<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api'

const props = defineProps({ id: Number, total: Number })
const record = ref(null)
const fields = { favorite_characters: '喜欢的角色', genres: '题材', voice_actors: '声优' }
const tags = ref({})
const message = ref('')
const saving = ref(false)
const url = '/api/journal/' + props.id
onMounted(async () => {
  try {
    record.value = await api.get(url)
    for (const key of Object.keys(fields)) tags.value[key] = record.value[key].join('、')
  } catch (e) { message.value = e.message }
})
function completeProgress() {
  if (record.value.status === '看完' && props.total) record.value.watched_episodes = props.total
}
async function save() {
  saving.value = true
  try {
    record.value = await api.put(url, { ...record.value,
      watched_episodes: record.value.watched_episodes || 0,
      user_score: record.value.user_score === '' ? null : record.value.user_score,
      ...Object.fromEntries(Object.keys(fields).map(key =>
        [key, tags.value[key].split(/[、,，]/).map(s => s.trim()).filter(Boolean)])) })
    message.value = '已保存到本机番剧库'
  } catch (e) { message.value = e.message }
  finally { saving.value = false }
}
</script>

<template>
  <details class="card journal">
    <summary>我的观看记录　<span class="muted" v-if="record">{{ record.status }} · 已看 {{ record.watched_episodes }} 集
      {{ record.user_score == null ? '' : ' · ' + record.user_score + ' 分' }}</span></summary>
    <form v-if="record" @submit.prevent="save" @input="message = ''">
      <label>状态<select class="input" v-model="record.status" @change="completeProgress">
        <option v-for="s in ['想看','在看','看完','搁置','弃番']" :key="s">{{ s }}</option>
      </select></label>
      <label>已看集数{{ total ? ' / ' + total : '' }}<input class="input" type="number" min="0" max="100000" v-model.number="record.watched_episodes" /></label>
      <label>个人评分<input class="input" type="number" min="0" max="10" step="0.1" placeholder="满分 10" v-model.number="record.user_score" /></label>
      <label v-if="record.status === '看完'">看完日期（默认今天）<input class="input" type="date" v-model="record.finished_at" @change="record.finished_at ||= null" /></label>
      <label v-for="(label,key) in fields" :key="key" class="full">{{ label }}<input class="input" v-model="tags[key]" placeholder="用顿号分隔" /></label>
      <label class="full">短评<textarea rows="3" maxlength="4000" class="input" v-model="record.personal_review" /></label>
      <div class="row full"><button class="btn primary" :disabled="saving">保存记录</button>
        <RouterLink to="/annual">年度追番 →</RouterLink></div>
      <small class="muted full">同一实例的用户共享记录。只统计手动填写的进度。</small>
    </form>
    <p role="status">{{ message }}</p>
  </details>
</template>

<style scoped>
.journal { padding:16px; margin:16px 0 }
summary { cursor:pointer; font-weight:600 }
form { display:grid; gap:14px; grid-template-columns:repeat(auto-fit,minmax(130px,1fr)); margin-top:16px }
.full { grid-column:1/-1 }
.input { display:block; width:100%; margin-top:6px }
a, p { color:var(--accent) }
</style>
