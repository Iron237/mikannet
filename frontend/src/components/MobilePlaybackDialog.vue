<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import { mobilePlayerLink } from '../mobilePlayer'

const props = defineProps({ file: Object, platform: String })
const emit = defineEmits(['close', 'web', 'select', 'ready'])
const dialog = ref(null)
const links = ref(props.file.mobile_playback)
const message = ref('')
const vlc = computed(() => mobilePlayerLink(props.platform, links.value))
const dandan = computed(() => mobilePlayerLink(props.platform, links.value, 'dandan'))
const absolute = computed(() => links.value?.video_url && new URL(links.value.video_url, window.location.origin).href)

async function prepare() {
  try {
    if (!links.value) links.value = await api.get('/api/files/' + props.file.id + '/mobile-playback')
    if (links.value.ass_url) return
    message.value = '正在检查本集弹幕…'
    const result = await api.post('/api/files/' + props.file.id + '/danmaku/auto')
    if (['saved', 'existing'].includes(result.status)) {
      links.value = await api.get('/api/files/' + props.file.id + '/mobile-playback')
      emit('ready', links.value)
      message.value = ''
    } else {
      const statuses = { disabled: '自动弹幕已关闭。', unconfigured: '自动匹配尚未配置弹弹play凭据。',
        empty: '没有找到可用弹幕。', needs_selection: '需要手动确认分集。' }
      message.value = statuses[result.status] || '这集还没有保存弹幕。'
    }
  } catch (error) { message.value = error.message }
}
onMounted(() => { dialog.value.showModal(); prepare() })
</script>

<template>
  <dialog ref="dialog" class="mobile-player" aria-labelledby="mobile-player-title"
          @cancel.prevent="emit('close')" @click="event => { if (event.target === dialog) emit('close') }">
    <div class="panel">
      <header><h3 id="mobile-player-title">手机播放</h3><button class="btn" @click="emit('close')">关闭</button></header>
      <p class="filename">{{ file.name }}</p>
      <p role="status">{{ message || (links?.ass_url ? '本集弹幕已就绪，可随视频一起打开。' : '正在读取播放地址…') }}</p>
      <a v-if="vlc" class="btn primary" :href="vlc">{{ links?.ass_url ? '用 VLC 播放弹幕' : '用 VLC 播放原片' }}</a>
      <p v-if="links?.danmaku_hls_url" class="muted">VLC 支持拖动进度，弹幕以 60 帧绘制。跳转时会加载对应片段。</p>
      <button v-if="!links?.ass_url" class="btn" @click="emit('select')">选择弹幕来源</button>
      <a v-if="links?.danmaku_stream_url" class="btn" :href="(platform === 'ios' && links.danmaku_hls_url) || links.danmaku_stream_url">在网页看弹幕</a>
      <button v-else class="btn" @click="emit('web')">在网页播放视频</button>
      <details v-if="links"><summary>其他播放器与文件</summary>
        <a v-if="links.danmaku_hls_url" class="btn" :href="mobilePlayerLink(platform, { ...links, danmaku_hls_url: null })">VLC 兼容播放（顺序流）</a>
        <a v-if="links.ass_url" class="btn" :href="mobilePlayerLink(platform, links, 'original')">用 VLC 播放原片</a>
        <a v-if="platform === 'ios' && links.ass_url" class="btn" :href="mobilePlayerLink(platform, links, 'external-ass')">原片 + 外挂弹幕（可拖动）</a>
        <template v-if="platform === 'android'">
          <a class="btn" :href="dandan">用弹弹play概念版打开视频</a>
          <p class="muted">如需使用本站弹幕，先下载本集 XML，再到弹弹play中加载本地弹幕。</p>
        </template>
        <a v-if="links.xml_url" class="btn" :href="links.xml_url" download>下载本集 XML</a>
        <p v-if="platform === 'ios' && links.xml_url" class="muted">使用 NipaPlay 时，在 App 里通过 SMB 打开原片，再从弹幕轨道菜单导入本集 XML。</p>
        <label>视频地址<input class="input" readonly :value="absolute" @focus="$event.target.select()" /></label>
      </details>
      <p class="muted">请先安装 VLC，并确保手机能访问媒体服务器。已安装仍打不开时，可用系统浏览器重试。</p>
    </div>
  </dialog>
</template>

<style scoped>
.mobile-player { width: min(420px, calc(100% - 24px)); max-height: 85dvh; padding: 0; margin: auto; overflow-y: auto;
  border: 1px solid var(--border); border-radius: 14px; color: var(--text); background: var(--bg-card); }
.mobile-player::backdrop { background: #0009; }
.panel { padding: 16px; display: grid; gap: 12px; }
header { display: flex; align-items: center; justify-content: space-between; }
h3, p { margin: 0; }
.filename { overflow-wrap: anywhere; font-weight: 600; }
.btn, summary { min-height: 44px; }
.btn { display: flex; align-items: center; justify-content: center; }
summary { cursor: pointer; line-height: 44px; }
details[open] > :not(summary) { margin-top: 8px; }
label { display: grid; gap: 6px; }
.muted { font-size: 13px; line-height: 1.5; }
</style>
