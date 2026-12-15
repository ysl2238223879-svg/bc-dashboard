import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { account, open, close, markAccount, stats, settle } from '../server/ledger.js'
import { Runtime } from '../server/runtime.js'
import { scan } from '../server/market.js'
const quote = (price = 100) => ({
  symbol: 'BTCUSDT',
  source: 'OKX',
  bid: price,
  ask: price,
  mark: price,
  last: price,
  ts: Date.now(),
  step: 0.01,
  min: 0.01,
  max: 500,
  minValue: 0,
  lever: 100,
  fee: 0.0005,
  change: 0,
  volume: 123,
})
const levels = [
  { max: 10, lever: 100, mmr: 0.004 },
  { max: 500, lever: 25, mmr: 0.01 },
]
const order = { side: 'long', margin: 20, leverage: 5 }
const near = (value, expected) => assert.ok(Math.abs(value - expected) < 1e-8, value + ' vs ' + expected)
test('long: spread, fee, profit, equity and win rate', () => {
  const a = account(),
    p = open(a, { ...quote(), bid: 99 }, order, levels)
  near(a.free, 979.95)
  near(p.qty, 1)
  const t = close(a, p, { ...quote(110), ask: 111 }, 'test')
  near(t.net, 9.895)
  near(a.free, 1009.895)
  near(stats(a).winRate, 1)
  assert.throws(() => close(a, p, quote()))
})
test('short, step rounding and signed funding charged once', () => {
  const a = account(),
    p = open(a, quote(), { ...order, side: 'short', margin: 20.01 }, levels)
  p.funded -= 1000
  const f = { time: Date.now(), rate: 0.001 }
  settle(a, p, [f, f], 100)
  near(p.funding, 0.1)
  near(p.margin, 20)
  near(close(a, p, quote(90)).net, 10.005)
})
test('reject invalid and insufficient orders without mutating the account', () => {
  for (const change of [
    { margin: NaN },
    { margin: -10 },
    { margin: 1000 },
    { margin: 1001 },
    { leverage: 101 },
    { leverage: 1.5 },
    { side: 'buy' },
    { margin: 0.001 },
    { leverage: 50, margin: 50 },
  ]) {
    const a = account()
    assert.throws(() => open(a, quote(), { ...order, ...change }, levels))
    assert.deepEqual(a, account())
  }
})
test('stale or mismatched feed cannot fill, no duplicate position', () => {
  const a = account()
  assert.throws(() => open(a, { ...quote(), ts: 0 }, order, levels))
  const p = open(a, quote(), order, levels)
  assert.throws(() => open(a, quote(), order, levels))
  assert.throws(() => close(a, p, { ...quote(), source: 'Bitget' }))
  assert.equal(a.positions.length, 1)
})
test('liquidation on mark at maintenance margin, isolated loss floor', () => {
  const a = account(),
    p = open(a, quote(), order, levels)
  markAccount(a, new Map([[p.symbol, quote(120)]]))
  const [t] = markAccount(a, new Map([[p.symbol, { ...quote(1), mark: 80.3 }]]))
  near(t.net, -20.05)
  near(a.free, 979.95)
  assert.equal(t.exitReason, '逐仓强平')
  assert.ok(t.summary)
  near(a.dd, 1 - 979.95 / 1019.95)
})
test('primary is preferred, fallback only when primary fails, double failure rejects', async () => {
  assert.equal(await scan(async (s) => s), 'OKX')
  assert.equal(
    await scan(async (s) => {
      if (s === 'OKX') throw Error()
      return s
    }),
    'Bitget',
  )
  await assert.rejects(
    scan(async () => {
      throw Error()
    }),
  )
})
test('pending losses, stats and pause survive restart, review reused by model', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'bc-test-')),
    file = join(dir, 'test.db')
  const first = new Runtime(file, async () => {
    throw Error('offline')
  })
  const a = first.s.accounts.personal
  first.record('personal', close(a, open(a, quote(), order, levels), quote(98)))
  await first.review()
  assert.equal(first.s.queue.length, 1)
  first.toggle(false)
  first.db.close()
  const prompts = []
  const second = new Runtime(file, async (prompt, use) => {
    prompts.push(prompt)
    use({ total: 12, input: 8, output: 4 })
    return { cause: '价格下跌', lesson: '复核方向', actions: [], reason: '观望' }
  })
  assert.equal(second.s.enabled, false)
  assert.equal(second.s.accounts.personal.closed, 1)
  assert.deepEqual(second.s.accounts.ai, account())
  second.toggle(true)
  await second.review()
  await second.decide([quote()], 'OKX', new Map())
  assert.equal(second.s.queue.length, 0)
  assert.equal(second.s.usage.total, 24)
  assert.match(prompts[1], /复核方向/)
  assert.equal(second.recent('review').length, 1)
  second.db.close()
  rmSync(dir, { recursive: true })
})
test('AI cannot alter personal account or fill after pause', async () => {
  let resume
  const r = new Runtime(
    ':memory:',
    () =>
      new Promise((resolve) => {
        resume = resolve
      }),
  )
  const a = r.s.accounts.personal,
    p = open(a, quote(), order, levels)
  const task = r.decide([quote()], 'OKX', new Map())
  r.toggle(false)
  resume({ actions: [{ type: 'close', id: p.id }], reason: 'test' })
  await task
  assert.equal(a.positions.length, 1)
  r.toggle(true)
  await assert.rejects(r.order('ai', { type: 'close', id: p.id }))
  r.db.close()
})
test('malformed model reply never executes', async () => {
  const r = new Runtime(':memory:', async () => ({ actions: 'buy', reason: 'test' }))
  await r.decide([quote()], 'OKX', new Map())
  assert.equal(r.recent('decision')[0].result, '未执行')
  assert.deepEqual(r.s.accounts.ai, account())
  r.db.close()
})
