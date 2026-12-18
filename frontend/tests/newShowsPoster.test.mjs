import test from 'node:test'
import assert from 'node:assert/strict'
import { groupNewShows } from '../src/newShowsPoster.js'

test('all library premieres including non-RSS shows, sorted by premiere, independent of nominations', () => {
  const show = { subscribed: true, year: 2026, title: 'A', air_date: '2026-04-01' }
  const items = [show, { ...show, year: 2025 }, { ...show, subscribed: false, finished: true, year: null, period_year: 2026, period_quarter: 1, air_date: null },
    { ...show, air_date: null }, { ...show, air_date: '2026-03-31' },
    { ...show, air_date: '2026-02-30' }, { ...show, air_date: '2026-01-01' }]
  const groups = groupNewShows({ year: 2026, items, picks: {} })
  assert.deepEqual(groups.map(g => g.shows.map(b => b.day)), [['', '01.01', '03.31'], ['04.01'], ['', '']])
  assert.deepEqual(groupNewShows({ year: 2023, items }), [])
})

test('no nine or twelve title limit', () => {
  const items = Array.from({ length: 137 }, (_, id) => ({ id, year: 2026, title: 'A', subscribed: true }))
  assert.equal(groupNewShows({ year: 2026, items })[0].shows.length, items.length)
})
