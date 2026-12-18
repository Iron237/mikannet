// Render locally. Neither journal text nor server addresses go into the shared image.
export async function exportPoster(report, cards) {
  const canvas = document.createElement('canvas')
  canvas.width = 1200
  canvas.height = 292 + Math.ceil(cards.length / 3) * 542
  const ctx = canvas.getContext('2d')
  const bg = ctx.createLinearGradient(0, 0, 1200, canvas.height)
  bg.addColorStop(0, '#352538')
  bg.addColorStop(0.48, '#171d30')
  bg.addColorStop(1, '#10141f')
  ctx.fillStyle = bg
  ctx.fillRect(0, 0, 1200, canvas.height)
  function text(value, x, y, size, color, width = 1100) {
    ctx.fillStyle = color
    ctx.textAlign = 'center'
    ctx.font = 'bold ' + size + 'px "Microsoft YaHei", sans-serif'
    ctx.fillText(value, x, y, width)
  }
  text(report.year + '  年度追番', 600, 105, 70, '#fff3e2')
  text(`订阅 ${report.subscribed} 部　·　库内新番 ${report.library_new} 部　·　看完 ${report.finished} 部`, 600, 176, 32, '#ffbe87')
  await Promise.all(cards.map(async ({ label, show }, i) => {
    const x = 48 + i % 3 * 376
    const y = 225 + Math.floor(i / 3) * 542
    ctx.fillStyle = '#262d40'
    ctx.fillRect(x, y, 352, 518)
    text(label, x + 176, y + 45, 32, '#ffc79d')
    const image = new Image()
    if (show?.poster) {
      image.src = show.poster
      await image.decode().catch(() => {})
    }
    if (image.naturalWidth) {
      const scale = Math.max(352 / image.width, 390 / image.height)
      ctx.drawImage(image, (image.width - 352 / scale) / 2, (image.height - 390 / scale) / 4,
        352 / scale, 390 / scale, x, y + 64, 352, 390)
    } else {
      text(show ? '暂无海报' : '＋', x + 176, y + 270, 32, '#8790a3')
    }
    const title = Array.from(show?.title || '未提名')
    if (title.length > 13) {
      const mid = Math.ceil(title.length / 2)
      text(title.slice(0, mid).join(''), x + 176, y + 480, 22, '#ffffff', 330)
      text(title.slice(mid).join(''), x + 176, y + 506, 22, '#ffffff', 330)
    } else text(title.join(''), x + 176, y + 496, 26, '#ffffff', 330)
  }))
  text('MIKANNET   /   ' + report.year, 600, canvas.height - 40, 24, '#ffbe87')
  const link = document.createElement('a')
  link.download = 'MikanNet-' + report.year + '.png'
  link.href = canvas.toDataURL('image/png')
  link.click()
}
