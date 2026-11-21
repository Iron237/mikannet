import test from 'node:test'
import assert from 'node:assert/strict'
import { mobilePlayerLink } from '../src/mobilePlayer.js'

const origin = 'https://media.example'
const links = {
  video_url: '/api/files/1/media/%E4%B8%AD%20%23.mp4',
  danmaku_hls_url: '/api/files/1/danmaku/hls/index.m3u8',
  danmaku_stream_url: '/api/files/1/danmaku/playback.mp4',
  ass_url: '/api/files/1/danmaku/playback.ass',
}

test('iOS uses rendered glyphs by default and retains the seekable ASS option', () => {
  const normal = new URL(mobilePlayerLink('ios', links, 'vlc', origin))
  assert.equal(normal.searchParams.get('url'), origin + links.danmaku_hls_url)
  assert.equal(normal.searchParams.has('sub'), false)
  const original = new URL(mobilePlayerLink('ios', links, 'external-ass', origin))
  assert.equal(original.searchParams.get('url'), origin + links.video_url)
  assert.equal(original.searchParams.get('sub'), origin + links.ass_url)
  const missing = new URL(mobilePlayerLink('ios', { video_url: links.video_url }, 'vlc', origin))
  assert.equal(missing.searchParams.get('url'), origin + links.video_url)
  assert.equal(missing.searchParams.has('sub'), false)
})

test('Android opens the time-indexed stream in VLC', () => {
  const url = mobilePlayerLink('android', links, 'vlc', origin)
  assert.ok(url.includes(links.danmaku_hls_url + '#Intent;'))
})

test('Android concept app selects the exact episode and falls back to original media', () => {
  const direct = mobilePlayerLink('android', links, 'dandan', origin)
  assert.ok(direct.endsWith('action=android.intent.action.VIEW;package=com.xyoye.dandanplay;end'))
  assert.ok(direct.includes(links.danmaku_hls_url + '#Intent;'))
  assert.ok(mobilePlayerLink('android', { video_url: links.video_url }, 'dandan', origin)
    .includes(links.video_url + '#Intent;'))
  assert.equal(mobilePlayerLink('android', { video_url: 'https://elsewhere.example/a.mp4' }, 'dandan', origin), '')
})
