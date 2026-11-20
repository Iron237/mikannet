export const workKinds = { tv: 'TV 动画', web: '网络动画', movie: '剧场版', ova: 'OVA / OAD' }

export const chapterCategories = {
  regular: '正片', special: '特别篇', credits: 'OP / ED', trailer: '预告 / PV', other: '其他特典',
}

export const chapterRoles = {
  ...chapterCategories, opening: '片头 OP', ending: '片尾 ED', mad: 'MAD',
  bonus_ova: '附篇 OVA / OAD', bonus_movie: '附带剧场版',
}
