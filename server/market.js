import { fetch, ProxyAgent } from 'undici'
import { execFileSync } from 'node:child_process'

function systemProxy() {
  if (process.platform !== 'win32') return
  try {
    const settings = execFileSync(
      'reg.exe',
      ['query', 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings'],
      { windowsHide: true, encoding: 'utf8' },
    )
    const local = settings.match(/ProxyServer\s+REG_SZ\s+(127\.0\.0\.1:\d+)/)
    if (local && /ProxyEnable\s+REG_DWORD\s+0x1/.test(settings))
      return new ProxyAgent('http://' + local[1])
  } catch {}
}
const proxy = systemProxy()
const bases = { OKX: 'https://www.okx.com/api/v5/', Bitget: 'https://api.bitget.com/api/v2/mix/market/' }
async function get(source, path) {
  if (!/^(market\/|public\/)/.test(path) && source === 'OKX') throw Error('仅支持公共行情')
  const r = await fetch(bases[source] + path, {
    dispatcher: proxy,
    redirect: 'error',
    signal: AbortSignal.timeout(14000),
  })
  if (!r.ok) throw Error(source + ' HTTP ' + r.status)
  const j = await r.json()
  if (!['0', '00000'].includes(j.code) || !Array.isArray(j.data) || !j.data.length)
    throw Error(source + ' 数据缺失')
  return j.data
}
const mix = 'productType=USDT-FUTURES'
export const inst = (s) => s.slice(0, -4) + '-USDT-SWAP'
const key = (i) => i.instId.replace('-USDT-SWAP', 'USDT')
const valid = (s) => /^[\p{L}0-9]+USDT$/u.test(s)
export const fresh = (q) => q && Math.abs(Date.now() - q.ts) < 30000
const positive = (n) => Number.isFinite(n) && n > 0
export async function universe(source) {
  const ok = source === 'OKX'
  const data = await get(source, ok ? 'public/instruments?instType=SWAP' : 'contracts?' + mix)
  const rules = new Map()
  for (const i of data) {
    if (
      ok
        ? i.state !== 'live' || i.settleCcy !== 'USDT' || i.ctType !== 'linear'
        : i.symbolStatus !== 'normal' || i.symbolType !== 'perpetual'
    )
      continue
    const symbol = ok ? key(i) : i.symbol
    const unit = ok ? +i.ctVal * (+i.ctMult || 1) : 1
    const rule = ok
      ? {
          step: +i.lotSz * unit,
          min: +i.minSz * unit,
          max: +i.maxMktSz * unit,
          lever: +i.lever,
          fee: 0.0005,
          tick: +i.tickSz,
          minValue: 0,
        }
      : {
          step: +i.sizeMultiplier,
          min: +i.minTradeNum,
          max: +i.maxMarketOrderQty,
          lever: +i.maxLever,
          fee: +i.takerFeeRate,
          tick: +i.priceEndStep * 10 ** -i.pricePlace,
          minValue: +i.minTradeUSDT,
        }
    if (
      valid(symbol) &&
      [unit, rule.step, rule.min, rule.max, rule.lever, rule.tick, rule.fee].every(positive)
    )
      rules.set(symbol, { ...rule, symbol, unit, source })
  }
  if (!rules.size) throw Error('无有效合约')
  return rules
}
export async function quotes(source, rules) {
  const ok = source === 'OKX'
  const [data, marks] = await Promise.all(
    ok
      ? [get(source, 'market/tickers?instType=SWAP'), get(source, 'public/mark-price?instType=SWAP')]
      : [get(source, 'tickers?' + mix), []],
  )
  const prices = new Map(marks.map((i) => [i.instId, i]))
  const result = new Map()
  for (const i of data) {
    const symbol = ok ? key(i) : i.symbol,
      rule = rules.get(symbol)
    if (!rule) continue
    const m = prices.get(i.instId)
    const last = +(i.last ?? i.lastPr),
      bid = +(i.bidPx ?? i.bidPr),
      ask = +(i.askPx ?? i.askPr)
    const mark = +(m?.markPx ?? i.markPrice),
      ts = Math.min(+i.ts, +(m?.ts ?? i.ts))
    const q = {
      ...rule,
      last,
      bid,
      ask,
      mark,
      ts,
      high: +i.high24h,
      low: +i.low24h,
      change: (last / +i.open24h - 1) * 100,
      volume: ok ? +i.volCcy24h * last : +i.quoteVolume,
    }
    if (fresh(q) && [last, bid, ask, mark].every(positive) && ask >= bid) result.set(symbol, q)
  }
  if (!result.size) throw Error('无新鲜报价')
  return result
}
export async function scan(
  load = async (source) => {
    const rules = await universe(source)
    return { source, rules, rows: await quotes(source, rules) }
  },
) {
  try {
    return await load('OKX')
  } catch {
    return await load('Bitget')
  }
}
export async function tiers(q) {
  const ok = q.source === 'OKX'
  const data = await get(
    q.source,
    ok
      ? 'public/position-tiers?tdMode=isolated&instType=SWAP&instFamily=' + inst(q.symbol).slice(0, -5)
      : 'query-position-lever?' + mix + '&symbol=' + encodeURIComponent(q.symbol),
  )
  return data
    .map((i) => ({
      max: ok ? +i.maxSz * q.unit : +i.endUnit,
      lever: +(i.maxLever ?? i.leverage),
      mmr: +(i.mmr ?? i.keepMarginRate),
    }))
    .sort((a, b) => a.max - b.max)
}
export async function funding(p) {
  const data = await get(
    p.source,
    p.source === 'OKX'
      ? 'public/funding-rate-history?instId=' + inst(p.symbol) + '&limit=100'
      : 'history-fund-rate?' + mix + '&symbol=' + encodeURIComponent(p.symbol) + '&pageSize=100',
  )
  return data
    .map((i) => ({ time: +i.fundingTime, rate: +(i.realizedRate || i.fundingRate) }))
    .sort((a, b) => a.time - b.time)
}
const frames = { '1m': '1m', '5m': '5m', '15m': '15m', '1H': '1H', '4H': '4H', '1D': '1D' }
export async function candles(q, bar) {
  if (!Object.hasOwn(frames, bar)) throw Error('周期无效')
  const ok = q.source === 'OKX'
  const data = await get(
    q.source,
    ok
      ? 'market/candles?instId=' + inst(q.symbol) + '&bar=' + bar + '&limit=200'
      : 'candles?' +
          mix +
          '&symbol=' +
          encodeURIComponent(q.symbol) +
          '&granularity=' +
          bar +
          '&limit=200',
  )
  const rows = new Map()
  for (const [t, o, h, l, c, v, base] of data) rows.set(+t, [+t / 1000, +o, +h, +l, +c, ok ? +base : +v])
  return [...rows.values()].sort((a, b) => a[0] - b[0])
}
