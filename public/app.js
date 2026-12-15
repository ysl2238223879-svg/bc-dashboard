'use strict'
const $ = (id) => document.getElementById(id)
const fmt = (n, d = 2) =>
  Number.isFinite(n)
    ? n.toLocaleString('en-US', { maximumFractionDigits: d, minimumFractionDigits: d })
    : '—'
const price = (n) => (Number.isFinite(n) ? n.toLocaleString('en-US', { maximumFractionDigits: 10 }) : '—')
const esc = (x) =>
  String(x ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
const color = (n) => (n >= 0 ? 'up' : 'down')
const money = (n, d = 4) => '<span class="' + color(n) + '">' + fmt(n, d) + '</span>'
const date = (t) => new Date(t).toLocaleString('zh-CN', { hour12: false })
const name = (k) => (k === 'personal' ? '个人' : 'AI')
const pair = (s) => esc(s.slice(0, -4)) + '/USDT'
let state,
  selected = 'BTCUSDT',
  bar = '1H',
  tab = 0,
  sort = 'volume',
  direction = -1,
  favorites = false,
  sending = false
const stars = new Set(JSON.parse(localStorage.getItem('bc-fav') || '["BTCUSDT"]'))
let archive
async function request(url, body) {
  const r = await fetch(
    url,
    body
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
      : {},
  )
  const j = await r.json()
  if (!r.ok) throw Error(j.error)
  return j
}
const LC = LightweightCharts
const chart = LC.createChart($('chart'), {
  autoSize: true,
  layout: { background: { color: '#101216' }, textColor: '#9ea7b4', fontSize: 11 },
  grid: { vertLines: { color: '#1e2229' }, horzLines: { color: '#1e2229' } },
  timeScale: { timeVisible: true, secondsVisible: false, borderColor: '#323842' },
  rightPriceScale: { borderColor: '#323842' },
})
const green = '#21cc92',
  red = '#f75b70'
const bars = chart.addSeries(LC.CandlestickSeries, {
  upColor: green,
  downColor: red,
  wickUpColor: green,
  wickDownColor: red,
  borderVisible: false,
})
bars.priceScale().applyOptions({ scaleMargins: { top: 0.16, bottom: 0.24 } })
const vol = chart.addSeries(LC.HistogramSeries, {
  priceScaleId: 'volume',
  priceFormat: { type: 'volume' },
  priceLineVisible: false,
  lastValueVisible: false,
})
vol.priceScale().applyOptions({ scaleMargins: { top: 0.81, bottom: 0 } })
const avgs = [20, 60].map((period, i) => ({
  period,
  line: chart.addSeries(LC.LineSeries, {
    lineWidth: 1,
    color: i ? '#c58dfa' : '#ffd737',
    priceLineVisible: false,
    lastValueVisible: false,
    crosshairMarkerVisible: false,
  }),
}))
let lastKey = '',
  currentKey = '',
  series = [],
  showMA = true
function legend(i) {
  if (!series[i]) return
  const [, o, h, l, c] = series[i]
  $('legend').innerHTML =
    '<span class="' +
    color(c - o) +
    '">开 ' +
    price(o) +
    '　高 ' +
    price(h) +
    '　低 ' +
    price(l) +
    '　收 ' +
    price(c) +
    '</span>' +
    (!showMA
      ? ''
      : avgs
          .map(
            ({ period, values }, j) =>
              '<br><span style="color:' +
              (j ? '#ca94ff' : '#ffd737') +
              '">MA(' +
              period +
              ')　' +
              price(Number(values[i - period + 1]?.value.toPrecision(7))) +
              '</span>',
          )
          .join(''))
}
chart.subscribeCrosshairMove((p) =>
  legend(p.time ? series.findIndex((r) => r[0] + 28800 === p.time) : series.length - 1),
)
async function plot() {
  const q = state?.rows.find((x) => x.symbol === selected)
  if (!q) return
  const key = q.source + selected + bar
  if (currentKey === key) return
  currentKey = key
  if (lastKey !== key) {
    bars.setData([])
    vol.setData([])
    avgs.forEach((x) => x.line.setData([]))
    series = []
    $('legend').textContent = '读取 K 线…'
  }
  try {
    const data = await request('/api/candles?symbol=' + encodeURIComponent(selected) + '&bar=' + bar)
    if (currentKey !== key) return
    series = data
    const precision = Math.max(0, Math.ceil(-Math.log10(q.tick)))
    const priceFormat = { type: 'price', precision, minMove: q.tick }
    bars.applyOptions({ priceFormat })
    bars.setData(data.map(([t, open, high, low, close]) => ({ time: t + 28800, open, high, low, close })))
    vol.setData(
      data.map(([t, o, , , c, value]) => ({
        time: t + 28800,
        value,
        color: (c >= o ? green : red) + '88',
      })),
    )
    for (const a of avgs) {
      a.values = data
        .slice(a.period - 1)
        .map(([t], i) => ({
          time: t + 28800,
          value: data.slice(i, i + a.period).reduce((s, r) => s + r[4], 0) / a.period,
        }))
      a.line.applyOptions({ priceFormat })
      a.line.setData(a.values)
    }
    if (lastKey !== key)
      chart
        .timeScale()
        .setVisibleLogicalRange({
          from: Math.max(0, data.length - Math.min(120, Math.floor($('chart').clientWidth / 7))),
          to: data.length + 3,
        })
    lastKey = key
    legend(data.length - 1)
  } catch {
    if (currentKey === key) $('legend').textContent = 'K 线读取失败，正在重试'
  } finally {
    if (currentKey === key) currentKey = ''
  }
}
function list() {
  const term = $('search').value.toUpperCase().replace('/', '').trim()
  const rows = state.rows
    .filter((q) => q.symbol.includes(term) && (!favorites || stars.has(q.symbol)))
    .sort((a, b) => direction * (a[sort] - b[sort]))
  $('count').textContent = rows.length + ' 个合约'
  $('list').innerHTML =
    rows
      .map(
        (q) =>
          '<div class="row ' +
          (q.symbol === selected ? 'selected' : '') +
          '" data-s="' +
          esc(q.symbol) +
          '"><span><button aria-label="自选 ' +
          esc(q.symbol) +
          '" class="' +
          (stars.has(q.symbol) ? 'star' : '') +
          '">' +
          (stars.has(q.symbol) ? '★' : '☆') +
          '</button>' +
          pair(q.symbol) +
          '</span><span>' +
          price(q.last) +
          '</span><span class="' +
          color(q.change) +
          '">' +
          (q.change > 0 ? '+' : '') +
          fmt(q.change) +
          '%</span></div>',
      )
      .join('') || '<div class="empty">暂无匹配合约</div>'
}
function ticker() {
  const q = state.rows.find((r) => r.symbol === selected)
  const stale = !q || Date.now() - q.ts > 30000
  $('long').disabled = $('short').disabled = stale || sending
  if (!q) {
    $('ticker').textContent = selected + ' 暂无报价'
    $('legend').textContent = '行情不可用'
    bars.setData([])
    vol.setData([])
    avgs.forEach((x) => x.line.setData([]))
    lastKey = ''
    currentKey = ''
    return
  }
  const base = selected.slice(0, -4)
  $('ticker').innerHTML =
    '<strong><span class="coin">' +
    (base === 'BTC' ? '₿' : esc(base[0])) +
    '</span>' +
    pair(selected) +
    ' 永续</strong><b class="' +
    color(q.change) +
    '">' +
    price(q.last) +
    '</b>' +
    [
      ['24h涨跌', money(q.change, 2) + '%'],
      ['24h最高', price(q.high)],
      ['24h最低', price(q.low)],
      ['24h成交额（估）', fmt(q.volume / 1e6) + ' M'],
    ]
      .map(([k, v]) => '<div><small>' + k + '</small>' + v + '</div>')
      .join('')
  $('pair').textContent = base + '/USDT · 逐仓'
  $('max').textContent = '最高 ' + q.lever + '×'
  $('lever').max = q.lever
}
function table(labels, rows, empty) {
  return (
    '<table><thead><tr>' +
    labels
      .split(' ')
      .map((s) => '<th>' + s + '</th>')
      .join('') +
    '</tr></thead><tbody>' +
    rows.map((row) => '<tr>' + row.map((v) => '<td>' + v + '</td>').join('') + '</tr>').join('') +
    '</tbody></table>' +
    (!rows.length ? '<div class="empty">' + empty + '</div>' : '')
  )
}
const article = (title, text) => '<article><strong>' + esc(title) + '</strong>' + text + '</article>'
function records() {
  const { accounts, usage, decisions, trades, pending, reviews, calls } = state
  const positions = Object.entries(accounts).flatMap(([k, a]) =>
    a.positions.map((p) => ({ ...p, owner: k })),
  )
  $('tabs').children[0].textContent = '当前持仓 (' + positions.length + ')'
  let html = ''
  if (tab === 0)
    html = table(
      '账户 币种 方向 数量 开仓价 标记价 浮动盈亏 保证金 杠杆 操作',
      positions.map((p) => [
        name(p.owner),
        pair(p.symbol) + ' · ' + p.source,
        p.side === 'long' ? '<span class="up">多</span>' : '<span class="down">空</span>',
        price(p.qty),
        price(p.entry),
        price(p.mark) + (Date.now() - p.ts > 30000 ? '（过期）' : ''),
        money(p.float),
        fmt(p.margin, 4),
        p.leverage + '×',
        p.owner === 'personal' ? '<button data-id="' + p.id + '">平仓</button>' : 'AI 管理',
      ]),
      '暂无持仓',
    )
  if (tab === 1)
    html = table(
      '账户 币种 方向 开仓时间 平仓时间 开仓价 平仓价 数量 手续费 资金费净额 净盈亏 平仓原因',
      trades.map((t) => [
        name(t.owner),
        pair(t.symbol),
        t.side === 'long' ? '多' : '空',
        date(t.opened),
        date(t.closed),
        price(t.entry),
        price(t.exit),
        price(t.qty),
        fmt(t.openFee + t.closeFee, 6),
        fmt(t.funding, 6),
        money(t.net),
        esc(t.exitReason),
      ]),
      '暂无已平仓交易',
    )
  if (tab === 2)
    html =
      table(
        '账户 权益 可用 收益率 胜率 已平仓 最大回撤 手续费 资金费净额',
        Object.entries(accounts).map(([k, a]) => [
          name(k),
          fmt(a.equity, 4),
          fmt(a.free, 4),
          money(a.roi * 100, 3) + '%',
          a.closed ? fmt(a.winRate * 100) + '%' : '—',
          a.closed,
          fmt(a.dd * 100, 3) + '%',
          fmt(a.fees, 6),
          fmt(a.funding, 6),
        ]),
      ) +
      article('各自初始 1,000 USDT', '权益按标记价格计算，胜率以净盈利平仓笔数统计。') +
      article(
        'AI Token',
        fmt(usage.total, 0) +
          ' · 输入 ' +
          fmt(usage.input, 0) +
          ' · 输出 ' +
          fmt(usage.output, 0) +
          ' · 未知用量 ' +
          usage.unknown +
          ' 次',
      )
  if (tab === 3)
    html =
      article(
        'DeepSeek Harness',
        esc(calls[0]?.model || '等待调用') +
          ' · ' +
          usage.calls +
          ' 次 · ' +
          fmt(usage.total, 0) +
          ' Token' +
          (state.status.busy ? ' · 分析中' : ''),
      ) +
      decisions
        .map((d) => article(date(d.at) + ' · ' + d.source + ' · ' + d.result, esc(d.reason)))
        .join('')
  if (tab === 4)
    html =
      [...pending, ...reviews]
        .map((t) =>
          article(
            name(t.owner) + ' · ' + t.symbol + ' · ' + date(t.closed),
            money(t.net) +
              ' USDT<p>' +
              esc(t.summary) +
              '</p><p>' +
              esc(t.cause || '等待模型复盘') +
              '</p><p>' +
              esc(t.lesson) +
              '</p>',
          ),
        )
        .join('') || '<div class="empty">暂无亏损交易</div>'
  if (tab === 5)
    html =
      article(
        'V1.6 · 只读归档',
        '<a href="/archive" target="_blank">V11 账户快照</a>　<a href="/research" target="_blank">V12 研究报告</a>',
      ) +
      (archive
        ? table(
            '策略 快照权益 现金 订单数 最大回撤 截止时间',
            archive.accounts.map((a) => [
              esc(a.strategy),
              fmt(a.equity),
              fmt(a.cash),
              a.orders,
              fmt(a.max_drawdown_pct) + '%',
              date(a.as_of),
            ]),
          )
        : '加载中')
  $('data').innerHTML = html
}
function clock() {
  if (!state) return
  const q = state.rows.find((r) => r.symbol === selected)
  if (!q || Date.now() - q.ts > 30000) {
    $('long').disabled = $('short').disabled = true
  }
  const left = Math.max(0, Math.ceil((state.status.next - Date.now()) / 1000))
  $('timer').textContent = left
    ? [Math.floor(left / 60), left % 60].map((n) => String(n).padStart(2, '0')).join(':')
    : '扫描中'
}
function notice(msg) {
  $('alert').hidden = !msg
  $('alert').textContent = msg
}
let version = 0
async function refresh() {
  const v = ++version
  try {
    const next = await request('/api/state')
    if (v !== version) return
    const changed = next.status.source !== state?.status.source
    state = next
    const s = state.status
    $('scan').textContent = s.source ? s.source + ' 扫描 ' + s.count + '/' + s.available : '正在连接'
    $('robot').textContent = s.enabled ? (s.busy ? 'AI 分析中' : 'AI 运行中') : 'AI 已暂停'
    $('robot').className = s.enabled ? 'up' : 'sub'
    $('switch').disabled = false
    $('switch').textContent = s.enabled ? 'Ⅱ 暂停' : '启动 AI'
    $('free').textContent = fmt(state.accounts.personal.free, 4) + ' USDT'
    notice(
      [
        s.error,
        s.reviewError,
        s.fundingError,
        state.rows.length && Date.now() - state.rows[0].ts > 30000 ? '行情过期，等待重连' : '',
      ]
        .filter(Boolean)
        .join(' · '),
    )
    ticker()
    list()
    clock()
    records()
    if (changed || !lastKey) void plot()
  } catch {
    notice('本地服务连接失败，正在重连')
    $('long').disabled = $('short').disabled = true
  }
}
$('list').onclick = (e) => {
  const s = e.target.closest('[data-s]')?.dataset.s
  if (!s) return
  if (e.target.matches('button')) {
    stars.has(s) ? stars.delete(s) : stars.add(s)
    localStorage.setItem('bc-fav', JSON.stringify([...stars]))
  } else {
    selected = s
    $('hint').textContent = ''
    ticker()
    void plot()
  }
  list()
}
$('search').oninput = list
$('fav').onclick = () => {
  favorites = !favorites
  $('fav').classList.toggle('star', favorites)
  list()
}
document.querySelectorAll('[data-sort]').forEach(
  (btn) =>
    (btn.onclick = () => {
      const k = btn.dataset.sort
      direction = sort === k ? -direction : -1
      sort = k
      list()
    }),
)
$('frames').onclick = (e) => {
  const b = e.target
  if (b.tagName !== 'BUTTON') return
  if (b.id === 'expand')
    return document.fullscreenElement
      ? document.exitFullscreen()
      : document.querySelector('.market').requestFullscreen()
  if (b.id === 'ma') {
    showMA = !showMA
    avgs.forEach((a) => a.line.applyOptions({ visible: showMA }))
    legend(series.length - 1)
    return
  }
  $('frames').querySelector('.active').classList.remove('active')
  b.classList.add('active')
  bar = b.textContent
  void plot()
}
$('tabs').onclick = async (e) => {
  if (e.target.tagName !== 'BUTTON') return
  tab = [...$('tabs').children].indexOf(e.target)
  $('tabs').querySelector('.active').classList.remove('active')
  e.target.classList.add('active')
  if (tab === 5 && !archive) archive = await request('/archive')
  records()
}
async function order(body) {
  if (sending) return
  sending = true
  ticker()
  $('hint').textContent = '核实合约规则…'
  try {
    await request('/api/order', body)
    $('hint').textContent = '模拟成交成功'
  } catch (e) {
    $('hint').textContent = e.message
  } finally {
    sending = false
    await refresh()
  }
}
for (const side of ['long', 'short'])
  $(side).onclick = () =>
    order({
      type: 'open',
      source: state.status.source,
      side,
      symbol: selected,
      margin: +$('margin').value,
      leverage: +$('lever').value,
    })
$('data').onclick = (e) => {
  if (e.target.dataset.id) void order({ type: 'close', id: e.target.dataset.id })
}
$('switch').onclick = async () => {
  try {
    await request('/api/ai', { enabled: !state.status.enabled })
    await refresh()
  } catch (e) {
    notice(e.message)
  }
}
void refresh()
setInterval(refresh, 5000)
setInterval(clock, 1000)
setInterval(plot, 15000)
