import { randomUUID } from 'node:crypto'
import { fresh } from './market.js'
export function account(initial = 1000) {
  return {
    initial,
    free: initial,
    peak: initial,
    dd: 0,
    fees: 0,
    funding: 0,
    positions: [],
    closed: 0,
    wins: 0,
  }
}
export function check(ok, why) {
  if (!ok) throw Error(why)
}
export const pnl = (p, price) => (price - p.entry) * p.qty * (p.side === 'long' ? 1 : -1)
export const equity = (a) =>
  a.free + a.positions.reduce((s, p) => s + Math.max(0, p.margin + p.funding + pnl(p, p.mark)), 0)
export function stats(a) {
  const value = equity(a)
  return {
    ...a,
    equity: value,
    roi: value / a.initial - 1,
    winRate: a.closed ? a.wins / a.closed : null,
    positions: a.positions.map((p) => ({ ...p, float: pnl(p, p.mark) })),
  }
}
function sample(a) {
  const value = equity(a)
  a.peak = Math.max(a.peak, value)
  a.dd = Math.max(a.dd, 1 - value / a.peak)
}
function tier(p, price) {
  const size = p.source === 'OKX' ? p.qty : p.qty * price
  return p.tiers.find((t) => t.max >= size - 1e-12)
}
function breached(p) {
  const t = tier(p, p.mark)
  return !t || p.margin + p.funding + pnl(p, p.mark) <= p.qty * p.mark * (t.mmr + p.fee)
}
export function open(a, q, order, tiers) {
  check(fresh(q), '行情已过期，等待刷新')
  const { side, margin, leverage } = order
  check(['long', 'short'].includes(side), '方向无效')
  check(Number.isFinite(margin) && margin > 0 && margin <= a.free, '保证金无效或余额不足')
  check(Number.isInteger(leverage) && leverage >= 1 && leverage <= q.lever, '不符合合约杠杆限制')
  check(!a.positions.some((p) => p.symbol === q.symbol), '该合约已有逐仓仓位，请先平仓')
  const entry = side === 'long' ? q.ask : q.bid
  const qty = Number((Math.floor((margin * leverage) / entry / q.step + 1e-10) * q.step).toPrecision(13))
  const value = qty * entry,
    used = value / leverage,
    openFee = value * q.fee
  check(qty >= q.min && qty <= q.max && value >= q.minValue && qty > 0, '数量低于最小值或超过市价单上限')
  check(used + openFee <= a.free, '余额不足以支付开仓手续费')
  const now = Date.now()
  const p = {
    id: randomUUID(),
    source: q.source,
    symbol: q.symbol,
    side,
    entry,
    qty,
    leverage,
    margin: used,
    fee: q.fee,
    openFee,
    mark: q.mark,
    ts: q.ts,
    opened: now,
    funded: now,
    funding: 0,
    tiers,
    reason: order.reason || '个人市价开仓',
  }
  const t = tier(p, entry)
  check(t && t.mmr > 0 && leverage <= t.lever && !breached(p), '不符合持仓档位或维持保证金要求')
  a.free -= used + openFee
  a.fees += openFee
  a.positions.push(p)
  sample(a)
  return p
}
export function settle(a, p, events, mark) {
  for (const e of events) {
    if (e.time <= p.funded || e.time > Date.now() || !Number.isFinite(e.rate)) continue
    const amount = p.qty * mark * e.rate * (p.side === 'long' ? -1 : 1)
    p.funding += amount
    a.funding += amount
    p.funded = e.time
  }
}
export function close(a, p, q, reason) {
  check(
    a.positions.includes(p) && fresh(q) && q.source === p.source && q.symbol === p.symbol,
    '持仓或行情无效',
  )
  const exit = p.side === 'long' ? q.bid : q.ask
  const gross = pnl(p, exit),
    closeFee = exit * p.qty * p.fee
  const refund = Math.max(0, p.margin + gross + p.funding - closeFee)
  const net = refund - p.margin - p.openFee
  a.free += refund
  a.fees += closeFee
  a.closed++
  if (net > 0) a.wins++
  a.positions.splice(a.positions.indexOf(p), 1)
  sample(a)
  const { tiers, ...detail } = p
  const trade = { ...detail, exit, gross, closeFee, net, closed: Date.now(), exitReason: reason }
  if (net < 0) {
    trade.summary =
      (gross < 0 ? '价格向持仓反方向变动' : '交易成本或资金费超过价差收益') +
      '，价差盈亏 ' +
      gross.toFixed(5) +
      '，手续费 ' +
      (p.openFee + closeFee).toFixed(5) +
      '，资金费净额 ' +
      p.funding.toFixed(5) +
      ' USDT。'
  }
  return trade
}
export function markAccount(a, rows) {
  const trades = []
  for (const p of [...a.positions]) {
    const q = rows.get(p.symbol)
    if (!fresh(q) || q.source !== p.source || q.ts < p.ts) continue
    p.mark = q.mark
    p.ts = q.ts
    if (breached(p)) trades.push(close(a, p, q, '逐仓强平'))
  }
  sample(a)
  return trades
}
