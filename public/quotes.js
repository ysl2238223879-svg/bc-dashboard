'use strict'
const $ = (id) => document.getElementById(id)
let source,
  rows = [],
  symbol = 'BTCUSDT',
  bar = '1H',
  data = [],
  revision = 0
const fmt = (n) => Number(n).toLocaleString('en-US', { maximumFractionDigits: 10 })
const ok = 'https://www.okx.com/api/v5/',
  bg = 'https://api.bitget.com/api/v2/mix/market/'
async function get(url) {
  const j = await (await fetch(url, { signal: AbortSignal.timeout(12000), credentials: 'omit' })).json()
  if (!['0', '00000'].includes(j.code) || !j.data?.length) throw Error()
  return j.data
}
function renderList() {
  const query = $('search').value.toUpperCase().trim().replace('/', '')
  $('list').replaceChildren()
  for (const q of rows.filter((x) => x.s.includes(query))) {
    const btn = document.createElement('button')
    btn.className = symbol === q.s ? 'selected' : ''
    for (const label of [q.s.slice(0, -4) + '/USDT', fmt(q.last), q.change.toFixed(2) + '%']) {
      const span = document.createElement('span')
      span.textContent = label
      btn.append(span)
    }
    btn.lastChild.className = q.change >= 0 ? 'up' : 'down'
    btn.onclick = () => {
      symbol = q.s
      renderList()
      void chart()
    }
    $('list').append(btn)
  }
}
function draw() {
  const canvas = $('graph'),
    ctx = canvas.getContext('2d'),
    ratio = devicePixelRatio || 1
  const w = canvas.clientWidth,
    h = canvas.clientHeight
  canvas.width = w * ratio
  canvas.height = h * ratio
  ctx.scale(ratio, ratio)
  if (!data.length) return
  const points = data.slice(-Math.max(20, Math.floor((w - 78) / 8)))
  const hi = Math.max(...points.map((c) => c[2])),
    lo = Math.min(...points.map((c) => c[3])),
    vol = Math.max(...points.map((c) => c[5]), 1)
  const x = (w - 78) / points.length,
    y = (n) => 34 + ((hi - n) / (hi - lo || 1)) * (h * 0.72 - 34)
  ctx.font = '11px Segoe UI'
  for (let i = 0; i <= 6; i++) {
    const n = hi - (i * (hi - lo)) / 6
    ctx.fillStyle = '#232930'
    ctx.fillRect(0, y(n), w - 78, 1)
    ctx.fillStyle = '#a0a9b6'
    ctx.fillText(fmt(+n.toPrecision(6)), w - 74, y(n) + 4)
  }
  points.forEach(([t, o, high, low, c, v], i) => {
    ctx.fillStyle = c >= o ? '#22d393' : '#ff6876'
    ctx.fillRect(i * x + x / 2, y(high), 1, Math.max(1, y(low) - y(high)))
    ctx.fillRect(i * x + 1, Math.min(y(c), y(o)), x - 2, Math.max(1, Math.abs(y(o) - y(c))))
    ctx.globalAlpha = 0.55
    ctx.fillRect(i * x + 1, h - 24, x - 2, (-v / vol) * h * 0.18)
    ctx.globalAlpha = 1
    if (i % Math.ceil(100 / x) === 0) {
      ctx.fillStyle = '#a0a9b6'
      ctx.fillText(
        new Date(t).toLocaleString('zh-CN', {
          month: '2-digit',
          day: '2-digit',
          hour: '2-digit',
          minute: '2-digit',
        }),
        i * x,
        h - 5,
      )
    }
  })
}
async function chart() {
  const id = ++revision,
    q = rows.find((x) => x.s === symbol)
  data = []
  draw()
  $('legend').textContent = '加载中…'
  if (!q) {
    $('ticker').textContent = '暂无该合约'
    return
  }
  $('ticker').textContent =
    symbol.slice(0, -4) + '/USDT 永续　' + fmt(q.last) + '　24h ' + q.change.toFixed(2) + '%'
  try {
    const raw = await get(
      source === 'OKX'
        ? ok +
            'market/candles?instId=' +
            encodeURIComponent(symbol.slice(0, -4)) +
            '-USDT-SWAP&bar=' +
            bar +
            '&limit=200'
        : bg +
            'candles?productType=USDT-FUTURES&symbol=' +
            encodeURIComponent(symbol) +
            '&granularity=' +
            bar +
            '&limit=200',
    )
    if (id !== revision) return
    data = raw.map((r) => r.slice(0, 6).map(Number)).sort((a, b) => a[0] - b[0])
    const [, o, h, l, c] = data.at(-1)
    $('legend').textContent = '开 ' + fmt(o) + '　高 ' + fmt(h) + '　低 ' + fmt(l) + '　收 ' + fmt(c)
    draw()
  } catch {
    if (id === revision) $('legend').textContent = 'K 线不可用，请检查本地网络'
  }
}
async function refresh() {
  for (const exchange of ['OKX', 'Bitget']) {
    try {
      const raw = await get(
        exchange === 'OKX'
          ? ok + 'market/tickers?instType=SWAP'
          : bg + 'tickers?productType=USDT-FUTURES',
      )
      const items = raw
        .filter((i) => (exchange === 'OKX' ? i.instId.endsWith('-USDT-SWAP') : i.symbol.endsWith('USDT')))
        .map((i) => {
          const last = +(i.last ?? i.lastPr)
          return {
            s: i.symbol || i.instId.replace('-USDT-SWAP', 'USDT'),
            last,
            ts: +i.ts,
            change: (last / i.open24h - 1) * 100,
            volume: +i.quoteVolume || +i.volCcy24h * last,
          }
        })
        .filter((q) => q.last > 0 && Number.isFinite(q.change) && Math.abs(Date.now() - q.ts) < 120000)
      if (!items.length) continue
      rows = items.sort((a, b) => b.volume - a.volume)
      source = exchange
      $('source').textContent = source + ' · ' + new Date().toLocaleTimeString('zh-CN')
      $('count').textContent = rows.length + ' 个合约'
      renderList()
      void chart()
      return
    } catch {}
  }
  $('source').textContent = '公开行情连接失败'
  $('ticker').textContent = '当前网络无法读取交易所行情，可打开本机交易台。'
  revision++
  data = []
  rows = []
  draw()
  renderList()
  $('legend').textContent = ''
  $('count').textContent = ''
}
$('frames').onclick = (e) => {
  if (e.target.tagName !== 'BUTTON') return
  $('frames').querySelector('.active').classList.remove('active')
  e.target.classList.add('active')
  bar = e.target.textContent
  void chart()
}
$('search').oninput = renderList
new ResizeObserver(draw).observe($('graph'))
void refresh()
setInterval(refresh, 120000)
try {
  const old = localStorage.getItem('btc-v16-signals')
  if (old) {
    $('export').hidden = false
    $('export').onclick = () => {
      const a = document.createElement('a')
      a.download = 'btc-v16-signals.json'
      a.href = URL.createObjectURL(new Blob([old], { type: 'application/json' }))
      a.click()
      setTimeout(() => URL.revokeObjectURL(a.href), 5000)
    }
  }
} catch {}
