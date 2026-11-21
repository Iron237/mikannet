export function mobilePlatform(device = navigator) {
  if (/Android/i.test(device.userAgent)) return 'android'
  if (/iPad|iPhone|iPod/i.test(device.userAgent) ||
      (device.platform === 'MacIntel' && device.maxTouchPoints > 1)) return 'ios'
  return ''
}

export function mobilePlayerLink(platform, links, player = 'vlc', origin = window.location.origin) {
  if (!links?.video_url || !platform) return ''
  const video = new URL(links.video_url, origin)
  if (!['http:', 'https:'].includes(video.protocol) || video.origin !== origin) return ''
  const track = links.ass_url && new URL(links.ass_url, origin)
  if (track && track.origin !== origin) return ''
  if (platform === 'ios') {
    return 'vlc-x-callback://x-callback-url/stream?url=' + encodeURIComponent(video.href) +
      (track ? '&sub=' + encodeURIComponent(track.href) : '')
  }
  const dandan = player === 'dandan'
  const options = dandan ? 'package=com.xyoye.dandanplay' : 'package=org.videolan.vlc;type=video/*'
  const subtitle = !dandan && track ? ';S.subtitles_location=' + encodeURIComponent(track.href) : ''
  return 'intent://' + video.host + video.pathname + video.search + '#Intent;scheme=' +
    video.protocol.slice(0, -1) + ';action=android.intent.action.VIEW;' + options + subtitle + ';end'
}
