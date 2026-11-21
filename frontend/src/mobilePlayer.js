export function mobilePlatform(device = navigator) {
  if (/Android/i.test(device.userAgent)) return 'android'
  if (/iPad|iPhone|iPod/i.test(device.userAgent) ||
      (device.platform === 'MacIntel' && device.maxTouchPoints > 1)) return 'ios'
  return ''
}

export function mobilePlayerLink(platform, links, player = 'vlc', origin = window.location.origin) {
  if (!links?.video_url || !platform) return ''
  const embedded = player === 'vlc' && (links.danmaku_hls_url || links.danmaku_stream_url)
  const video = new URL(embedded || links.video_url, origin)
  if (!['http:', 'https:'].includes(video.protocol) || video.origin !== origin) return ''
  const track = links.ass_url && new URL(links.ass_url, origin)
  if (track && track.origin !== origin) return ''
  if (platform === 'ios') {
    return 'vlc-x-callback://x-callback-url/stream?url=' + encodeURIComponent(video.href) +
      (!embedded && player !== 'original' && track ? '&sub=' + encodeURIComponent(track.href) : '')
  }
  const dandan = player === 'dandan'
  const options = dandan ? 'package=com.xyoye.dandanplay' : 'package=org.videolan.vlc;type=video/*'
  return 'intent://' + video.host + video.pathname + video.search + '#Intent;scheme=' +
    video.protocol.slice(0, -1) + ';action=android.intent.action.VIEW;' + options + ';end'
}

export function preferredMobilePlayer(platform) {
  try {
    const legacy = localStorage.getItem('mikannet.player.' + platform)
    const saved = localStorage.getItem('mikannet.nativePlayer.' + platform) || (legacy === 'vlc' ? '' : legacy)
    if (saved === 'vlc' || (platform === 'android' && saved === 'dandan') ||
        (['ios', 'android'].includes(platform) && saved === 'nipaplay')) return saved
  } catch { /* Private browsing may disable storage. */ }
  return ''
}

export function rememberMobilePlayer(platform, player) {
  try { localStorage.setItem('mikannet.nativePlayer.' + platform, player) } catch { /* optional */ }
}
