<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import { mobilePlayerLink, preferredMobilePlayer, rememberMobilePlayer } from '../mobilePlayer'

const props = defineProps({ file: Object, platform: String })
const emit = defineEmits(['close', 'web', 'select', 'ready'])
const dialog = ref(null)
const links = ref(props.file.mobile_playback)
const message = ref('')
const showLibrary = ref(preferredMobilePlayer(props.platform) === 'nipaplay')
const addressInput = ref(null)
const copyStatus = ref('')
const episodeAddress = computed(() => {
  const path = links.value?.danmaku_hls_url || links.value?.video_url
  return path ? new URL(path, window.location.origin).href : ''
})
async function copyEpisodeAddress() {
  if (!episodeAddress.value) return
  try {
    if (!navigator.clipboard?.writeText) throw new Error()
    await navigator.clipboard.writeText(episodeAddress.value)
    copyStatus.value = '已复制'
  } catch {
    addressInput.value.focus()
    addressInput.value.select()
    copyStatus.value = document.execCommand('copy') ? '已复制' : '请长按所选地址复制'
  }
}
const libraryAddress = window.location.origin
function choosePlayer(player) {
  rememberMobilePlayer(props.platform, player)
  showLibrary.value = player === 'nipaplay'
}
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
      <a v-if="vlc" class="btn primary" :href="vlc" @click="choosePlayer('vlc')">{{ links?.ass_url ? '用 VLC 播放弹幕' : '用 VLC 播放原片' }}</a>
      <a v-if="platform === 'android' && dandan" class="btn" :href="dandan" @click="choosePlayer('dandan')">用弹弹play概念版播放{{ links?.danmaku_hls_url ? '弹幕' : '原片' }}</a>
      <button class="btn" @click="choosePlayer('nipaplay')">用 NipaPlay 播放</button>
      <div v-if="showLibrary" class="library-setup">
        <label>本集播放地址<input ref="addressInput" class="input" readonly :value="episodeAddress" @focus="$event.target.select()" /></label>
        <button class="btn" :disabled="!episodeAddress" @click="copyEpisodeAddress">复制本集播放链接</button>
        <span role="status">{{ copyStatus }}</span>
        <p>在 NipaPlay 的「视频播放器 → 输入链接」粘贴并播放。</p>
        <label>共享主机地址<input class="input" readonly :value="libraryAddress" @focus="$event.target.select()" /></label>
        <p>如需浏览全库，在 NipaPlay 的「设置 → 网络媒体库 → 新增共享客户端」添加共享主机地址。若番剧详情提示登录，可使用上面的本集播放链接。</p>
      </div>
      <p v-if="links?.danmaku_hls_url" class="muted">弹幕点播支持拖动进度，弹幕以 60 帧绘制。跳转时会加载对应片段。</p>
      <button v-if="!links?.ass_url" class="btn" @click="emit('select')">选择弹幕来源</button>
      <a v-if="links?.danmaku_stream_url" class="btn" :href="(platform === 'ios' && links.danmaku_hls_url) || links.danmaku_stream_url">在网页看弹幕</a>
      <button v-else class="btn" @click="emit('web')">在网页播放视频</button>
      <details v-if="links"><summary>其他播放器与文件</summary>
        <a v-if="links.danmaku_hls_url" class="btn" :href="mobilePlayerLink(platform, { ...links, danmaku_hls_url: null })">VLC 兼容播放（顺序流）</a>
        <a v-if="links.ass_url" class="btn" :href="mobilePlayerLink(platform, links, 'original')">用 VLC 播放原片</a>
        <a v-if="platform === 'ios' && links.ass_url" class="btn" :href="mobilePlayerLink(platform, links, 'external-ass')">原片 + 外挂弹幕（可拖动）</a>
        <template v-if="platform === 'android'">
          <a v-if="links.xml_url" class="btn" :href="mobilePlayerLink(platform, { video_url: links.video_url }, 'dandan')">用弹弹play打开原片</a>
          <p class="muted">如需在播放器内调节弹幕样式，可在概念版里从 SMB 打开原片并加载同目录的同名 XML。</p>
        </template>
        <a v-if="links.xml_url" class="btn" :href="links.xml_url" download>下载本集 XML</a>
        <p v-if="links.xml_url" class="muted">使用 NipaPlay 时，在 App 里通过 SMB 打开原片，再从弹幕轨道菜单导入本集 XML。</p>
        <label>视频地址<input class="input" readonly :value="absolute" @focus="$event.target.select()" /></label>
      </details>
      <p class="muted">手机和播放器都需要能访问此服务器。使用代理时，请让局域网地址直连。</p>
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
