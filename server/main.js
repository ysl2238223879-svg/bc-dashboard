import { createServer } from 'node:http'
import { join } from 'node:path'
import { homedir } from 'node:os'
import { readFileSync, mkdirSync } from 'node:fs'
import { Runtime } from './runtime.js'
import { candles } from './market.js'
import { check } from './ledger.js'
const demo = process.argv.includes('--qa')
const port = demo ? 18766 : 18765,
  host = '127.0.0.1:' + port
const dir = join(process.env.LOCALAPPDATA || homedir(), 'BC-Dashboard-V2')
mkdirSync(dir, { recursive: true })
const app = new Runtime(demo ? ':memory:' : join(dir, 'paper.db'), undefined, !demo)
const files = new Map([
  ['/', ['public/index.html', 'text/html']],
  ['/app.js', ['public/app.js', 'text/javascript']],
  ['/style.css', ['public/style.css', 'text/css']],
  [
    '/charts.js',
    [
      'node_modules/lightweight-charts/dist/lightweight-charts.standalone.production.js',
      'text/javascript',
    ],
  ],
  ['/archive', ['archive/quant-v11-state.json', 'application/json']],
  ['/research', ['archive/research/quant-v12-report/latest.md', 'text/plain']],
])
const chartCache = new Map()
const server = createServer(async (req, res) => {
  res.setHeader(
    'Content-Security-Policy',
    "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; base-uri 'none'; form-action 'none'",
  )
  res.setHeader('X-Content-Type-Options', 'nosniff')
  res.setHeader('Cache-Control', 'no-store')
  res.setHeader('Content-Type', 'application/json; charset=utf-8')
  const send = (x) => res.end(JSON.stringify(x))
  try {
    check(
      req.headers.host === host && (!req.headers.origin || req.headers.origin === 'http://' + host),
      '仅允许本机访问',
    )
    const { pathname, searchParams } = new URL(req.url, 'http://' + host)
    if (req.method === 'GET') {
      if (files.has(pathname)) {
        const [file, type] = files.get(pathname)
        const body = readFileSync(new URL('../' + file, import.meta.url))
        res.setHeader('Content-Type', type + '; charset=utf-8')
        return res.end(body)
      }
      if (pathname === '/api/state') return send(app.view())
      if (pathname === '/api/candles') {
        const q = app.markets[app.status.source]?.rows.get(searchParams.get('symbol')),
          bar = searchParams.get('bar')
        check(q, '合约不可用')
        const key = [q.source, q.symbol, bar].join('/')
        if (Date.now() - (chartCache.get(key)?.time || 0) > 8000) {
          const data = await candles(q, bar)
          if (chartCache.size >= 80) chartCache.delete(chartCache.keys().next().value)
          chartCache.set(key, { time: Date.now(), data })
        }
        return send(chartCache.get(key).data)
      }
    }
    if (req.method === 'POST') {
      check(
        req.headers.origin === 'http://' + host && req.headers['content-type'] === 'application/json',
        '请求来源无效',
      )
      let body = ''
      for await (const b of req) {
        body += b
        check(body.length <= 2048, '请求过长')
      }
      const { type, side, symbol, source, margin, leverage, id, enabled } = JSON.parse(body)
      if (pathname === '/api/order') {
        await app.order('personal', { type, side, symbol, source, margin, leverage, id })
        return send({ ok: true })
      }
      if (pathname === '/api/ai' && !demo) {
        app.toggle(enabled)
        if (enabled) void app.review()
        return send({ ok: true })
      }
    }
    res.statusCode = 404
    send({ error: '未知请求' })
  } catch (e) {
    res.statusCode = 400
    send({ error: /^[\u4e00-\u9fff]/.test(e.message) ? e.message : '请求失败，请重试' })
  }
})
server.listen(port, '127.0.0.1', () => {
  void app.scan()
  setInterval(() => void app.scan(), 120000)
  setInterval(() => void app.tick(), 10000)
  setInterval(() => void app.refreshFunding(), 60000)
})
