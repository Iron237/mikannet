const seasons = [
  ['冬季', 'WINTER', '#97ceff'], ['春季', 'SPRING', '#ffb8ca'],
  ['夏季', 'SUMMER', '#85deca'], ['秋季', 'AUTUMN', '#ffb571'],
  ['首播日期待定', 'TBA', '#c2bddd'],
]

export function groupNewShows({ year, items }) {
  const groups = seasons.map(([label, english, color]) => ({ label, english, color, shows: [] }))
  for (const show of items) {
    if ((show.period_year ?? show.year) !== year) continue
    const date = (show.air_date || '').trim().replaceAll('/', '-').slice(0, 10)
    const valid = /^\d{4}-\d{2}-\d{2}$/.test(date) && date.startsWith(year + '-') &&
      Number.isFinite(Date.parse(date)) && new Date(date).toISOString().startsWith(date)
    const quarter = show.period_quarter ? show.period_quarter - 1 :
      valid ? Math.floor((Number(date.slice(5, 7)) - 1) / 3) : 4
    groups[quarter].shows.push({ ...show, day: valid ? date.slice(5).replace('-', '.') : '' })
  }
  for (const group of groups) {
    group.shows.sort((a, b) => a.day.localeCompare(b.day) || a.title.localeCompare(b.title, 'zh-CN'))
  }
  return groups.filter(group => group.shows.length)
}

async function cover(path) {
  if (!path?.startsWith('/data/images/')) return null
  const image = new Image()
  image.src = path
  let timer
  try {
    return await Promise.race([
      image.decode().then(() => image),
      new Promise(resolve => { timer = setTimeout(() => resolve(null), 12000) }),
    ])
  } catch { return null }
  finally { clearTimeout(timer) }
}

export async function exportNewShows(report) {
  const groups = groupNewShows(report)
  if (!groups.length) throw new Error('番剧库中没有当年新番')
  const total = groups.reduce((n, g) => n + g.shows.length, 0)
  const width = 1500, margin = 60, gap = 24, inner = width - 2 * margin
  let y = 255
  for (const group of groups) {
    group.y = y
    y += 104
    group.rows = []
    // Balance the final rows so a lone poster never fills the whole width.
    let left = group.shows.length
    for (let remaining = Math.ceil(left / 5); remaining; remaining--) {
      const n = Math.ceil(left / remaining)
      const w = Math.min(444, (inner - (n - 1) * gap) / n)
      const h = Math.round(w * 1.34)
      const shows = group.shows.slice(group.shows.length - left, group.shows.length - left + n)
      group.rows.push({ y, w, h, shows })
      left -= n
      y += h + 116
    }
    group.bottom = y
    y += 12
  }
  const height = y + 90
  // Keep large libraries within a single mobile canvas and release covers row by row.
  const scale = Math.min(1, 16000 / height, Math.sqrt(15000000 / (width * height)))
  const canvas = document.createElement('canvas')
  canvas.width = Math.floor(width * scale)
  canvas.height = Math.floor(height * scale)
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('浏览器无法创建画布')
  ctx.scale(scale, scale)
  ctx.fillStyle = '#111826'
  ctx.fillRect(0, 0, width, height)
  const white = '#faf6ef', muted = '#aebad0', orange = '#ffab64'
  function text(value, x, baseline, size, color, align = 'left', limit = inner) {
    ctx.font = 'bold ' + size + 'px "Microsoft YaHei", "PingFang SC", sans-serif'
    ctx.textAlign = align
    ctx.fillStyle = color
    ctx.fillText(value, x, baseline, limit)
  }
  function line(top) {
    ctx.fillStyle = '#354259'
    ctx.fillRect(margin, top, inner, 2)
  }
  text('MIKANNET    /    ANIME COLLECTION', margin, 76, 28, orange)
  text(report.year + '  我的新番片单', margin - 3, 194, 90, white)
  text('共 ' + total + ' 部', width - margin, 191, 50, orange, 'right')
  line(244)
  for (const group of groups) {
    const { color, label, english, shows } = group
    text(label, margin, group.y + 68, 44, color)
    text(english, margin + label.length * 44 + 27, group.y + 67, 26, color)
    text(shows.length + ' 部', width - margin, group.y + 65, 31, muted, 'right')
    for (const row of group.rows) {
      const { w, h, y } = row
      const images = await Promise.all(row.shows.map(show => cover(show.poster)))
      row.shows.forEach(({ title, day }, index) => {
        const x = margin + index * (w + gap)
        const image = images[index]
        ctx.save()
        ctx.beginPath()
        ctx.roundRect(x, y, w, h, 16)
        ctx.clip()
        if (image) {
          const ratio = Math.max(w / image.naturalWidth, h / image.naturalHeight)
          const sw = w / ratio, sh = h / ratio
          ctx.drawImage(image, (image.naturalWidth - sw) / 2, (image.naturalHeight - sh) / 4,
            sw, sh, x, y, w, h)
        } else {
          ctx.fillStyle = '#222f47'
          ctx.fillRect(x, y, w, h)
          text(Array.from(title).slice(0, 2).join(''), x + w / 2, y + h / 2 + 23, 74, color, 'center')
        }
        if (day) {
          ctx.fillStyle = '#101724e8'
          ctx.fillRect(x, y + h - 46, 100, 46)
          text(day, x + 50, y + h - 13, 26, white, 'center')
        }
        ctx.restore()
        const chars = Array.from(title)
        const lines = [title]
        if (chars.length * 30 > w) {
          const split = chars.findIndex((c, i) => i >= chars.length * 0.3 && i <= chars.length * 0.7 &&
            ['“', '～', '「', ' '].includes(c))
          const mid = split > 0 ? split : Math.ceil(chars.length / 2)
          lines[0] = chars.slice(0, mid).join('').trim()
          lines.push(chars.slice(mid).join('').trim())
        }
        lines.forEach((value, i) => text(value, x, y + h + 41 + i * 37, 30, white, 'left', w))
      })
    }
    line(group.bottom)
  }
  text('按首播日期排列', margin, height - 39, 26, muted)
  text('MIKANNET    /    ' + report.year, width - margin, height - 39, 26, muted, 'right')
  const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'))
  if (!blob) throw new Error('浏览器生成图片失败')
  const link = document.createElement('a')
  link.download = 'MikanNet-' + report.year + '-新番片单.png'
  link.href = URL.createObjectURL(blob)
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 60000)
}
