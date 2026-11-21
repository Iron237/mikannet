<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { api } from '../api'
import { mobilePlayerLink, preferredMobilePlayer, rememberMobilePlayer } from '../mobilePlayer'

const props = defineProps({ file: Object, platform: String, title: String, number: Number })
const emit = defineEmits(['close', 'web', 'select', 'ready'])
const dialog = ref(null)
const links = ref(props.file.mobile_playback)
const message = ref('')
const preferred = preferredMobilePlayer(props.platform)
const showLibrary = ref(preferred === 'nipaplay' || (!preferred && props.platform === 'ios'))
const addressInput = ref(null)
const addressDetails = ref(null)
const copyStatus = ref('')
const episodeAddress = computed(() => {
  const path = links.value?.video_url
  return path ? new URL(path, window.location.origin).href : ''
})
async function copyEpisodeAddress() {
  if (!episodeAddress.value) return
  try {
    if (!navigator.clipboard?.writeText) throw new Error()
    await navigator.clipboard.writeText(episodeAddress.value)
    copyStatus.value = '已复制'
  } catch {
    const wasOpen = addressDetails.value.open
    const trigger = document.activeElement
    addressDetails.value.open = true
    await nextTick()
    addressInput.value.focus()
    addressInput.value.select()
    if (document.execCommand('copy')) {
      copyStatus.value = '已复制'
      addressDetails.value.open = wasOpen
      trigger?.focus({ preventScroll: true })
    } else copyStatus.value = '请长按所选地址复制'
  }
}
const libraryAddress = window.location.origin + '/native'
const davAddress = window.location.origin + '/player-dav/'
const checking = ref(false)
const sourceNames = { bilibili: 'B 站', bahamut: '巴哈姆特动画疯', local: '已有 XML', dandan_combined: '弹弹play综合' }
async function checkSource() {
  checking.value = true
  try {
    const r = await api.get('/api/files/' + props.file.id + '/danmaku/preferred')
    message.value = r.source ? (sourceNames[r.source] + ' · ' + r.count + ' 条弹幕') : (r.status === 'needs_selection' ? '分集或版本需手动确认。' : '未找到可用的弹幕。')
    const statuses = { restricted: '访问受限', unavailable: '暂不可用', empty: '无匹配弹幕', needs_selection: '需核对版本' }
    const notes = Object.entries(r.attempts || {}).filter(([k,v]) => ['bilibili','bahamut'].includes(k) && statuses[v.status]).map(([k,v]) => sourceNames[k] + '：' + statuses[v.status])
    if (notes.length) message.value += '（' + notes.join('，') + '）'
  } catch (error) { message.value = error.message } finally { checking.value = false }
}
function choosePlayer(player) {
  rememberMobilePlayer(props.platform, player)
  showLibrary.value = player === 'nipaplay'
}
const vlc = computed(() => mobilePlayerLink(props.platform, links.value))
const dandan = computed(() => mobilePlayerLink(props.platform, links.value, 'dandan'))

async function saveMissing() {
  checking.value = true
  try {
    const result = await api.post('/api/files/' + props.file.id + '/danmaku/auto')
    if (['saved', 'existing'].includes(result.status)) {
      links.value = await api.get('/api/files/' + props.file.id + '/mobile-playback')
      emit('ready', links.value)
      message.value = '同名 XML 已就绪。'
    } else {
      message.value = { disabled: '自动下载已关闭。', needs_selection: '请手动确认分集。' }[result.status] || '本集暂无可自动保存的弹幕。'
    }
  } catch (error) { message.value = error.message } finally { checking.value = false }
}

async function prepare() {
  try {
    if (!links.value) links.value = await api.get('/api/files/' + props.file.id + '/mobile-playback')
  } catch (error) { message.value = error.message }
}
onMounted(() => { dialog.value.showModal(); prepare() })
</script>

<template>
  <dialog ref="dialog" class="mobile-player" aria-labelledby="mobile-player-title"
          @cancel.prevent="emit('close')" @click="event => { if (event.target === dialog) emit('close') }">
    <div class="panel">
      <header><div><p class="muted">手机播放</p><h2 id="mobile-player-title">{{ title || file.name }}<template v-if="number != null"> · 第 {{ number }} 话</template></h2></div>
        <button class="btn" autofocus @click="emit('close')">关闭</button></header>
      <p v-if="number == null && title" class="filename muted">{{ file.name }}</p>
      <p role="status">{{ message || (!links ? '正在读取播放地址…' : '') }}</p>
      <a v-if="platform === 'android' && dandan" class="btn primary" :href="dandan" @click="choosePlayer('dandan')">用弹弹play概念版播放原片</a>
      <button v-if="!showLibrary" class="btn" @click="choosePlayer('nipaplay')">用 NipaPlay 播放</button>
      <details v-if="platform === 'android'"><summary>概念版自动加载 B 站、巴哈弹幕</summary>
        <label>只读 WebDAV 地址<input class="input" readonly :value="davAddress" @focus="$event.target.select()" /></label>
        <p>在概念版媒体库添加此 WebDAV 地址，匿名连接，从库内打开分集，播放器会加载同名 XML。网页直开原片时可使用 App 自己的匹配。</p>
      </details>
      <div v-if="showLibrary" class="library-setup">
        <button class="btn" :class="{ primary: platform === 'ios' }" :disabled="!episodeAddress"
                @click="choosePlayer('nipaplay'); copyEpisodeAddress()">复制本集播放链接</button>
        <span role="status">{{ copyStatus }}</span>
        <p>在 NipaPlay 的「视频播放器 → 输入链接」粘贴并播放。</p>
        <details ref="addressDetails"><summary>NipaPlay 地址与弹幕设置</summary>
        <label>本集播放地址<input ref="addressInput" class="input" readonly :value="episodeAddress" @focus="$event.target.select()" /></label>
        <label>自定义弹幕 API 与共享主机地址<input class="input" readonly :value="libraryAddress" @focus="$event.target.select()" /></label>
        <p>要自动按 B 站、巴哈顺序取弹幕，在「设置 → 网络设置 → 自定义弹弹play API 服务器」填入此地址。再到「网络媒体库 → 新增共享客户端」添加同一地址，从共享库播放可直接绑定分集。切回默认 API 即可使用播放器官方服务。</p>
        </details>
      </div>
      <a v-if="vlc" class="btn" :href="vlc" @click="choosePlayer('vlc')">{{ links?.ass_url ? '用 VLC 播放弹幕' : '用 VLC 播放原片' }}</a>
      <p v-if="links?.danmaku_hls_url" class="muted">弹幕点播支持拖动进度，弹幕以 60 帧绘制。跳转时会加载对应片段。</p>
      <a v-if="links?.danmaku_stream_url" class="btn" :href="(platform === 'ios' && links.danmaku_hls_url) || links.danmaku_stream_url">在网页看弹幕</a>
      <button v-else class="btn" @click="emit('web')">在网页播放视频</button>
      <details><summary>弹幕来源与文件</summary>
        <p v-if="number != null" class="filename muted">{{ file.name }}</p>
        <button class="btn" :disabled="checking" @click="checkSource">{{ checking ? '正在匹配…' : '检查本集优先弹幕源' }}</button>
        <button class="btn" @click="emit('select')">选择弹幕来源</button>
        <template v-if="links">
        <button v-if="!links.xml_url" class="btn" :disabled="checking" @click="saveMissing">自动补齐同名 XML</button>
        <a v-if="links.danmaku_hls_url" class="btn" :href="mobilePlayerLink(platform, { ...links, danmaku_hls_url: null })">VLC 兼容播放（顺序流）</a>
        <a v-if="links.ass_url" class="btn" :href="mobilePlayerLink(platform, links, 'original')">用 VLC 播放原片</a>
        <a v-if="platform === 'ios' && links.ass_url" class="btn" :href="mobilePlayerLink(platform, links, 'external-ass')">原片 + 外挂弹幕（可拖动）</a>
        <template v-if="platform === 'android'">
          <p class="muted">如需在播放器内调节弹幕样式，可在概念版里从 SMB 打开原片并加载同目录的同名 XML。</p>
        </template>
        <a v-if="links.preferred_xml_url" class="btn" :href="links.preferred_xml_url" download>下载优先来源 XML</a>
        <a v-if="links.xml_url" class="btn" :href="links.xml_url" download>下载已保存 XML</a>
        <p v-if="links.xml_url" class="muted">使用 NipaPlay 时，在 App 里通过 SMB 打开原片，再从弹幕轨道菜单导入本集 XML。</p>
        <label>视频地址<input class="input" readonly :value="episodeAddress" @focus="$event.target.select()" /></label>
        <p class="muted">手机和播放器都需要能访问此服务器。使用代理时，请让局域网地址直连。</p>
        </template>
      </details>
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
.panel { gap: 8px; }
header { gap: 12px; }
header h2 { font-size: 1.12rem; line-height: 1.45; overflow-wrap: anywhere; }
header .btn { flex: none; }
.panel [role="status"]:empty { display: none; }
.library-setup { display: grid; gap: 6px; }
.library-setup p, details p { font-size: .84rem; color: var(--text-dim); }
details { border-top: 1px solid var(--border); }
details .btn { width: 100%; }
.mobile-player :focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
@media (max-width: 768px), (pointer: coarse) {
  .mobile-player { inset: auto 0 0; width: min(100%, 32rem); max-width: 100%; margin: 0 auto;
    max-height: 92vh; max-height: 92dvh; border-radius: 18px 18px 0 0; overscroll-behavior: contain; }
  .panel { padding-bottom: max(16px, env(safe-area-inset-bottom, 0px)); }
  .input { font-size: 1rem; }
}
</style>
