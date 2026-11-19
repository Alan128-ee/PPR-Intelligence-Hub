import { createServer, request as httpRequest } from 'node:http';
import { createHash, timingSafeEqual } from 'node:crypto';

const maxBody = 16384;
const read = /^\/(?:|news(?:\/[a-zA-Z0-9-]+)?|search|digests|archive(?:\/[a-zA-Z0-9-]+)?|sources|competitors|calendar|favicon\.ico|_next\/static\/[A-Za-z0-9._/-]+)$/;
const apiRead = /^\/api\/(?:status|news(?:\/[A-Za-z0-9-]+(?:\/versions)?)?|coverage|sources|competitors|calendar|jobs\/[A-Za-z0-9-]+|demo\/evidence\/[A-Za-z0-9-]+|digests(?:\/[A-Za-z0-9-]+(?:\/files\/(?:html|pptx))?)?)$/;
const apiPost = /^\/api\/(?:search|news\/refresh|digests(?:\/[A-Za-z0-9-]+\/export)?|jobs\/[A-Za-z0-9-]+\/cancel)$/;
const digest = value => createHash('sha256').update(value).digest();
export const validPublicHost = value => /^[a-z0-9]+(?:-[a-z0-9]+)*\.trycloudflare\.com$/.test(value);

export function createGateway({ upstreamPort, password, allowLocal = false }) {
  const credential = digest(`Basic ${Buffer.from(`demo:${password}`).toString('base64')}`);
  let publicHost = null;
  let windowStart = Date.now(), writes = 0, failures = 0;
  const server = createServer({ maxHeaderSize: 16384, headersTimeout: 10000, requestTimeout: 20000 }, async (req, res) => {
    const send = (code, message, extra = {}) => {
      if (!res.writableEnded) {
        res.writeHead(code, { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store',
          'X-Content-Type-Options': 'nosniff', ...extra });
        res.end(message);
      }
    };
    const isLocal = allowLocal && req.headers.host === `127.0.0.1:${server.address()?.port}`;
    if (!isLocal && (!publicHost || req.headers.host !== publicHost || req.headers['x-forwarded-proto'] !== 'https')) {
      send(403, 'Откройте выданную HTTPS-ссылку.'); return;
    }
    if (Date.now() - windowStart >= 60000) { windowStart = Date.now(); failures = writes = 0; }
    if (!timingSafeEqual(digest(req.headers.authorization ?? ''), credential)) {
      failures++;
      if (failures > 120) send(429, 'Слишком много попыток. Повторите через минуту.', { 'Retry-After': '60' });
      else send(401, 'Нужен пароль временного DEMO.', { 'WWW-Authenticate': 'Basic realm="PPR DEMO", charset="UTF-8"' });
      return;
    }
    // Проверяем именно исходный путь. Не даём прокси нормализовать закодированные разделители.
    const raw = req.url ?? '';
    const path = raw.split('?', 1)[0];
    if (!raw.startsWith('/') || raw.startsWith('//') || path.includes('%') || path.includes('\\')
        || path.split('/').some(part => part === '.' || part === '..')) {
      send(400, 'Недопустимый адрес.'); return;
    }
    const post = req.method === 'POST';
    if (!(post ? apiPost.test(path) : ['GET', 'HEAD'].includes(req.method) && (read.test(path) || apiRead.test(path)))) {
      send(404, 'Этот раздел недоступен в удалённом DEMO.'); return;
    }
    const headers = {};
    for (const key of ['accept', 'content-type']) {
      if (req.headers[key]) headers[key] = req.headers[key];
    }
    let body;
    if (post) {
      const origin = `${isLocal ? 'http' : 'https'}://${req.headers.host}`;
      if (req.headers.origin !== origin || req.headers['sec-fetch-site'] === 'cross-site') {
        send(403, 'Запрос разрешён только со страницы этого DEMO.'); return;
      }
      if (++writes > 30) { send(429, 'Лимит учебных действий: 30 в минуту.', { 'Retry-After': '60' }); return; }
      if (Number(req.headers['content-length']) > maxBody) { send(413, 'Запрос слишком большой.', { Connection: 'close' }); return; }
      const cancelling = /^\/api\/jobs\/[A-Za-z0-9-]+\/cancel$/.test(path);
      if (!cancelling && !/^application\/json(?:;|$)/i.test(headers['content-type'] ?? '')) {
        send(415, 'Нужен запрос в формате JSON.'); return;
      }
      try {
        body = await new Promise((resolve, reject) => {
          const bytes = [];
          let size = 0;
          req.on('data', chunk => {
            size += chunk.length;
            if (size > maxBody) { resolve(null); return; }
            bytes.push(chunk);
          });
          req.once('end', () => resolve(Buffer.concat(bytes)));
          req.once('error', reject);
        });
      } catch { send(400, 'Не удалось прочитать запрос.'); return; }
      if (body === null) { send(413, 'Запрос слишком большой.', { Connection: 'close' }); return; }
      if (cancelling && body.length !== 0) { send(415, 'Запрос отмены должен быть без тела.'); return; }
      headers['content-length'] = body.length;
    }
    // Не переносим Basic, cookie, forwarded headers и служебные заголовки Next.js к приложению.
    for (const key of ['rsc', 'next-router-state-tree', 'next-router-prefetch', 'next-router-segment-prefetch']) {
      if (!path.startsWith('/api/') && req.headers[key]) headers[key] = req.headers[key];
    }
    const target = httpRequest({ hostname: '127.0.0.1', port: upstreamPort, path: raw,
      method: req.method, headers, timeout: 30000 }, upstream => {
      if (upstream.statusCode >= 300 && upstream.statusCode < 400) {
        upstream.resume();
        send(502, 'Переадресация приложения недоступна.'); return;
      }
      const out = { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY', 'X-Robots-Tag': 'noindex, nofollow' };
      for (const key of ['content-type', 'content-disposition', 'content-security-policy', 'vary']) {
        if (upstream.headers[key]) out[key] = upstream.headers[key];
      }
      res.writeHead(upstream.statusCode ?? 502, out);
      upstream.on('error', () => res.destroy());
      upstream.pipe(res);
    });
    target.on('timeout', () => target.destroy());
    target.on('error', () => res.headersSent ? res.destroy() : send(502, 'Учебное приложение недоступно.'));
    res.on('close', () => target.destroy());
    target.end(body);
  });
  server.maxConnections = 64;
  return { server, setPublicHost(host) {
    if (!validPublicHost(host)) throw new Error('Недопустимый адрес Quick Tunnel.');
    publicHost = host;
  } };
}
