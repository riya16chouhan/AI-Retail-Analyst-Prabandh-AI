import fs from 'node:fs'
import http from 'node:http'
import https from 'node:https'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = path.dirname(__filename)
const DIST_DIR = path.join(__dirname, 'dist')

const HOST = process.env.HOST || (process.env.RENDER ? '0.0.0.0' : '127.0.0.1')
const PORT = Number(process.env.PORT || 4173)
const rawApiTarget = process.env.API_TARGET || 'http://127.0.0.1:8000'
const API_TARGET = new URL(
  rawApiTarget.startsWith('http://') || rawApiTarget.startsWith('https://')
    ? rawApiTarget
    : `http://${rawApiTarget}`,
)

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.csv': 'text/csv; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
}

// Forward /api/* requests to FastAPI while preserving headers, query params, and streaming bodies
function proxyApiRequest(req, res) {
  const client = API_TARGET.protocol === 'https:' ? https : http
  const targetPath = req.url || '/api'
  const headers = { ...req.headers, host: API_TARGET.host }

  const proxyReq = client.request(
    {
      hostname: API_TARGET.hostname,
      port: API_TARGET.port || (API_TARGET.protocol === 'https:' ? 443 : 80),
      path: targetPath,
      method: req.method,
      headers,
    },
    (proxyRes) => {
      res.writeHead(proxyRes.statusCode || 502, proxyRes.headers)
      proxyRes.pipe(res)
    },
  )

  proxyReq.on('error', (err) => {
    if (!res.headersSent) {
      res.writeHead(502, { 'Content-Type': 'application/json; charset=utf-8' })
    }
    res.end(JSON.stringify({ detail: `Backend API proxy error: ${err.message}` }))
  })

  req.pipe(proxyReq)
}

// Resolve a static asset path inside dist/ with path-traversal protection and SPA fallback
function resolveStaticFile(requestUrl) {
  const pathname = decodeURIComponent((requestUrl || '/').split('?')[0])
  const relPath = pathname === '/' ? 'index.html' : pathname.replace(/^\/+/, '')
  const candidate = path.resolve(DIST_DIR, relPath)

  if (!candidate.startsWith(DIST_DIR)) {
    return null
  }
  if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
    return candidate
  }
  const fallback = path.join(DIST_DIR, 'index.html')
  return fs.existsSync(fallback) ? fallback : null
}

function serveStaticAsset(req, res) {
  if (!fs.existsSync(DIST_DIR)) {
    res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' })
    res.end('Frontend build directory (dist/) not found. Run "npm run build" first.')
    return
  }

  const filePath = resolveStaticFile(req.url)
  if (!filePath) {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' })
    res.end('Not found')
    return
  }

  const ext = path.extname(filePath).toLowerCase()
  const contentType = MIME_TYPES[ext] || 'application/octet-stream'
  const isIndexHtml = path.basename(filePath) === 'index.html'
  const cacheControl = isIndexHtml ? 'no-cache' : 'public, max-age=31536000, immutable'

  res.writeHead(200, {
    'Content-Type': contentType,
    'Cache-Control': cacheControl,
  })
  fs.createReadStream(filePath).pipe(res)
}

const server = http.createServer((req, res) => {
  if ((req.url || '').startsWith('/api')) {
    proxyApiRequest(req, res)
    return
  }
  serveStaticAsset(req, res)
})

server.listen(PORT, HOST, () => {
  console.log(`Prabandh AI Node.js server listening at http://${HOST}:${PORT}`)
  console.log(`Proxying /api requests to ${API_TARGET.origin}`)
})
