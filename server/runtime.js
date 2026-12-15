import { DatabaseSync } from 'node:sqlite'
import * as market from './market.js'
import { account, stats, check, open, close, settle, markAccount } from './ledger.js'
import { ask, decisionPrompt, reviewPrompt } from './model.js'

const now = () => Date.now()
const message = (e) => (/^[\u4e00-\u9fff]/.test(e.message) ? e.message : '服务暂时不可用')
export class Runtime {
  constructor(path, model = ask, enabled = true) {
    this.db = new DatabaseSync(path)
    this.model = model
    this.db.exec(`PRAGMA journal_mode=WAL;
      CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY,value TEXT);
      CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY,kind TEXT,at INTEGER,data TEXT);
      CREATE INDEX IF NOT EXISTS by_kind ON events(kind,id);`)
    const saved = this.db.prepare('SELECT value FROM state WHERE id=1').get()
    this.s = saved
      ? JSON.parse(saved.value)
      : {
          accounts: { personal: account(), ai: account() },
          enabled,
          usage: { input: 0, output: 0, total: 0, unknown: 0, calls: 0 },
          queue: [],
          lessons: [],
          scans: 0,
        }
    this.markets = {}
    this.status = { next: now(), error: '', phase: '等待扫描' }
    this.epoch = 0
    this.prior = new Map()
    this.busy = false
  }
  save(kind, data) {
    this.db.exec('BEGIN IMMEDIATE')
    try {
      this.db.prepare('INSERT OR REPLACE INTO state VALUES (1,?)').run(JSON.stringify(this.s))
      if (kind)
        this.db
          .prepare('INSERT INTO events(kind,at,data) VALUES(?,?,?)')
          .run(kind, now(), JSON.stringify(data))
      this.db.exec('COMMIT')
    } catch (e) {
      this.db.exec('ROLLBACK')
      // Never continue trading an unpersisted balance.
      process.exit(1)
    }
  }
  recent(kind, limit = 60) {
    return this.db
      .prepare('SELECT * FROM events WHERE kind=? ORDER BY id DESC LIMIT ?')
      .all(kind, limit)
      .map((x) => ({ at: x.at, ...JSON.parse(x.data) }))
  }
  toggle(enabled) {
    check(typeof enabled === 'boolean', '开关无效')
    this.s.enabled = enabled
    this.epoch++
    this.save('switch', { enabled })
  }
  usage(kind, u) {
    const agg = this.s.usage
    agg.calls++
    if (!Number.isFinite(u.total)) agg.unknown++
    for (const k of ['input', 'output', 'total']) agg[k] += Number(u[k]) || 0
    this.save('usage', { kind, ...u })
  }
  record(owner, t) {
    t.owner = owner
    if (t.net < 0) this.s.queue.push(t)
    this.save('trade', t)
  }
  async review() {
    if (this.reviewing || !this.s.queue.length || !this.s.enabled) return
    this.reviewing = true
    try {
      const count = this.s.queue.length
      for (let index = 0; index < count && this.s.queue.length && this.s.enabled; index++) {
        const t = this.s.queue[0]
        const obj = await this.model(reviewPrompt(t), (u) => this.usage('review', u))
        check(
          typeof obj.cause === 'string' &&
            obj.cause.trim() &&
            typeof obj.lesson === 'string' &&
            obj.lesson.trim(),
          '复盘内容无效',
        )
        const item = { ...t, cause: obj.cause.slice(0, 600), lesson: obj.lesson.slice(0, 600) }
        this.s.lessons = [item.symbol + ' ' + item.lesson, ...this.s.lessons].slice(0, 15)
        this.s.queue.shift()
        this.save('review', item)
        this.status.reviewError = ''
      }
    } catch (e) {
      this.status.reviewError = message(e)
      if (this.s.queue.length > 1) this.s.queue.push(this.s.queue.shift())
      this.save()
    } finally {
      this.reviewing = false
    }
  }
  async order(owner, o, epoch = this.epoch) {
    const a = this.s.accounts[owner]
    const guard = () =>
      check(owner === 'personal' || (this.s.enabled && epoch === this.epoch), '自动决策已暂停')
    guard()
    if (o.type === 'close') {
      const p = a.positions.find((x) => x.id === o.id)
      check(p, '找不到持仓')
      const q = this.markets[p.source]?.rows.get(p.symbol)
      const trade = close(a, p, q, o.reason || '个人市价平仓')
      this.record(owner, trade)
      void this.review()
      return trade
    }
    check(o.type === 'open', '未知交易操作')
    const m = this.markets[this.status.source],
      q = m?.rows.get(o.symbol)
    check(market.fresh(q) && q.source === o.source, '行情过期或来源变更')
    const levels = await market.tiers(q).catch(() => {
      throw Error('无法核实持仓档位')
    })
    guard()
    check(this.status.source === q.source, '行情源已切换')
    const p = open(a, this.markets[q.source].rows.get(o.symbol), o, levels)
    this.save('open', { owner, ...p, tiers: undefined })
    return p
  }
  async decide(rows, source, previous) {
    if (this.busy || !this.s.enabled) return
    this.busy = true
    const epoch = this.epoch
    try {
      const prompt = decisionPrompt(rows, this.s.accounts.ai, this.s.lessons, previous)
      const d = await this.model(prompt, (u) => this.usage('decision', u))
      check(
        Array.isArray(d.actions) && typeof d.reason === 'string' && d.reason.trim(),
        '模型决策格式无效',
      )
      const reason = d.reason.slice(0, 800),
        result = []
      for (const action of d.actions) {
        if (epoch !== this.epoch || !this.s.enabled) {
          result.push('已暂停')
          break
        }
        try {
          const p = await this.order('ai', { ...action, source, reason }, epoch)
          result.push(
            p.symbol + (action.type === 'close' ? ' 平仓' : p.side === 'long' ? ' 开多' : ' 开空'),
          )
        } catch (e) {
          result.push('拒绝 ' + message(e))
        }
      }
      this.save('decision', { source, reason, result: result.join(' · ') || '观望' })
    } catch (e) {
      this.save('decision', { source, reason: message(e), result: '未执行' })
    } finally {
      this.busy = false
    }
  }
  async refreshFunding() {
    if (this.fundingBusy) return
    this.fundingBusy = true
    try {
      let failed = false
      for (const a of Object.values(this.s.accounts)) {
        for (const p of [...a.positions]) {
          try {
            const events = await market.funding(p)
            if (!a.positions.includes(p)) continue
            const before = p.funding
            settle(a, p, events, p.mark)
            if (before !== p.funding) this.save('funding', { id: p.id, amount: p.funding - before })
          } catch {
            failed = true
          }
        }
      }
      this.status.fundingError = failed ? '部分资金费待重试' : ''
    } finally {
      this.fundingBusy = false
    }
  }
  apply(m) {
    if ((this.markets[m.source]?.stamp || 0) > m.stamp) return
    this.markets[m.source] = m
    for (const [owner, a] of Object.entries(this.s.accounts)) {
      for (const trade of markAccount(a, m.rows)) this.record(owner, trade)
    }
    this.save()
  }
  async tick() {
    if (this.ticking) return
    this.ticking = true
    try {
      const sources = new Set([
        this.status.source,
        ...Object.values(this.s.accounts).flatMap((a) => a.positions.map((p) => p.source)),
      ])
      await Promise.all(
        [...sources].filter(Boolean).map(async (source) => {
          try {
            const stamp = now(),
              rules = this.markets[source]?.rules || (await market.universe(source))
            const rows = await market.quotes(source, rules)
            this.apply({ source, rules, rows, stamp })
          } catch {
            /* never replace a failed feed with synthetic quotes */
          }
        }),
      )
      if (this.s.queue.length && !this.status.reviewError) void this.review()
    } finally {
      this.ticking = false
    }
  }
  async scan() {
    if (this.scanning) return
    this.scanning = true
    const stamp = now()
    this.status.next = stamp + 120000
    try {
      const m = await market.scan()
      this.apply({ ...m, stamp: now() })
      this.s.scans++
      Object.assign(this.status, {
        last: now(),
        source: m.source,
        count: m.rows.size,
        available: m.rules.size,
        error: '',
        phase: '扫描完成',
      })
      this.save('scan', { source: m.source, count: m.rows.size, available: m.rules.size, start: stamp })
      const rows = [...m.rows.values()]
      const previous = this.status.source === this.lastSource ? this.prior : new Map()
      this.prior = new Map(rows.map((x) => [x.symbol, x.last]))
      this.lastSource = m.source
      void this.refreshFunding()
      void this.review()
      void this.decide(rows, m.source, previous)
    } catch {
      this.status.error = '双源行情不可用，暂停新决策'
    } finally {
      this.scanning = false
    }
  }
  view() {
    const rows = [...(this.markets[this.status.source]?.rows.values() || [])]
    const { accounts, usage, enabled, queue, scans } = this.s
    return {
      status: { ...this.status, busy: this.busy, enabled, scans },
      rows,
      usage,
      accounts: Object.fromEntries(
        Object.entries(accounts).map(([k, a]) => [
          k,
          { ...stats(a), positions: stats(a).positions.map(({ tiers, ...p }) => p) },
        ]),
      ),
      pending: queue,
      reviews: this.recent('review'),
      decisions: this.recent('decision'),
      trades: this.recent('trade'),
      calls: this.recent('usage', 5),
    }
  }
}
