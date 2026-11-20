import { createHash, scrypt, timingSafeEqual } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { createServer, request as httpRequest } from 'node:http';
import { pathToFileURL } from 'node:url';
import { promisify } from 'node:util';

const derive = promisify(scrypt);
const maxBody = 32_000_000;
const safeHeaders = ['accept', 'accept-language', 'content-type', 'origin', 'x-csrf-token', 'idempotency-key',
  'rsc', 'next-router-state-tree', 'next-router-prefetch', 'next-url'];

export function publicAppPath(raw) {
  const pathname = raw.split('?', 1)[0];
  if (pathname.length > 4096 || /%(?:2f|5c|00)/i.test(pathname)) return false;
  let decoded;
  try { decoded = decodeURIComponent(pathname); } catch { return false; }
  if (/[\\\x00-\x20%]/.test(decoded) || decoded.split('/').some(part => part.startsWith('.'))) return false;
  if (decoded === '/') return true;
  if (/^\/(?:news|search|digests|archive|sources|competitors|calendar|admin)\/?$/.test(decoded)) return true;
  if (decoded === '/admin/login') return true;
  if (/^\/(?:news|archive)\/[A-Za-z0-9_-]{1,128}\/?$/.test(decoded)) return true;
  if (/^\/api\/[A-Za-z0-9_-]+(?:\/[A-Za-z0-9_-]+)*\/?$/.test(decoded)) return true;
  return decoded.startsWith('/_next/static/') && !decoded.endsWith('.map') &&
    /^\/_next\/static\/[A-Za-z0-9_@.()[\]-]+(?:\/[A-Za-z0-9_@.()[\]-]+)*$/.test(decoded);
}


export function createAccessGateway({ origin, credentials, upstream = 'http://frontend:3000' }) {
  if (!/^https:\/\/[a-z0-9]+(?:-[a-z0-9]+)*-3000\.app\.github\.dev$/.test(origin)) throw new Error('Неверный HTTPS-адрес Codespaces.');
  if (credentials.username !== 'team' || !/^[0-9a-f]{32}$/.test(credentials.salt) || !/^[0-9a-f]{128}$/.test(credentials.hash)) {
    throw new Error('Не подготовлен пароль доступа.');
  }
  if (upstream !== 'http://frontend:3000' && !/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/.test(upstream)) throw new Error('Неверный внутренний сервер.');
  const host = new URL(origin).host;
  const known = new Map();
  let attempts = 0, changes = 0, windowEnd = Date.now() + 60_000, pending = 0;
  const server = createServer({ maxHeaderSize: 16384, requestTimeout: 45000, headersTimeout: 10000 }, async (req, res) => {
    const finish = (status, message, extra = {}) => {
      res.writeHead(status, { 'Content-Type': status >= 400 ? 'application/json; charset=utf-8' : 'text/plain; charset=utf-8', 'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer',
        'X-Robots-Tag': 'noindex, nofollow', ...extra });
      res.end(status >= 400 ? JSON.stringify({ detail: { code: 'ACCESS_' + status, message } }) : message);
    };
    const localHost = ['127.0.0.1:3000', 'localhost:3000'].includes(req.headers.host);
    if (req.url === '/health/ready' && req.method === 'GET' && localHost &&
        ['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress)) {
      finish(200, 'ok'); return;
    }
    if (req.headers.host !== host && !localHost) { finish(421, 'Неверный адрес приложения.'); return; }
    if (!req.url?.startsWith('/') || req.url.startsWith('//') || /[\\\x00-\x20]/.test(req.url)) {
      finish(400, 'Некорректный адрес.'); return;
    }
    if (Date.now() >= windowEnd) { windowEnd = Date.now() + 60_000; attempts = 0; changes = 0; }
    const authorization = req.headers.authorization ?? '';
    const digest = createHash('sha256').update(authorization).digest('hex');
    if ((known.get(digest) ?? 0) <= Date.now()) {
      if (++attempts > 30 || pending >= 2) { finish(429, 'Слишком много попыток входа.', { 'Retry-After': '60' }); return; }
      let valid = false;
      if (/^Basic [A-Za-z0-9+/=]{1,512}$/.test(authorization)) {
        const text = Buffer.from(authorization.slice(6), 'base64').toString('utf8');
        const index = text.indexOf(':');
        if (text.slice(0, index) === credentials.username && text.length - index - 1 <= 128) {
          pending++;
          try {
            const hash = await derive(text.slice(index + 1), Buffer.from(credentials.salt, 'hex'), 64);
            valid = timingSafeEqual(hash, Buffer.from(credentials.hash, 'hex'));
          } finally { pending--; }
        }
      }
      if (!valid) { finish(401, 'Введите логин и пароль команды.', { 'WWW-Authenticate': 'Basic realm="PPR DEMO", charset="UTF-8"' }); return; }
      if (known.size >= 16) known.clear();
      known.set(digest, Date.now() + 30 * 60_000);
    }
    if (!publicAppPath(req.url)) { finish(404, 'Страница не найдена.'); return; }
    if (!['GET', 'HEAD', 'POST', 'PATCH', 'DELETE'].includes(req.method)) { finish(405, 'Метод недоступен.'); return; }
    if (!['GET', 'HEAD'].includes(req.method)) {
      // GitHub переписывает Origin вместе с Host для forwarded-порта.
      const codespacesOrigin = localHost && req.headers['x-forwarded-host'] === host &&
        req.headers['x-forwarded-proto'] === 'https' &&
        ['http://localhost:3000', 'http://127.0.0.1:3000',
          'https://localhost:3000', 'https://127.0.0.1:3000'].includes(req.headers.origin);
      if (req.headers.origin !== origin && !codespacesOrigin) { finish(403, 'Откройте сайт по единой HTTPS-ссылке.'); return; }
      if (++changes > 30) { finish(429, 'Лимит: 30 изменений в минуту на команду.', { 'Retry-After': '60' }); return; }
    }
    if (Number(req.headers['content-length'] ?? 0) > maxBody) { finish(413, 'Файл слишком большой.', { Connection: 'close' }); return; }
    const headers = {};
    for (const name of safeHeaders) if (req.headers[name]) headers[name] = req.headers[name];
    const session = req.headers.cookie?.split(';').map(value => value.trim()).find(value => /^ppr_admin=[a-f0-9]{64}$/.test(value));
    if (session) headers.cookie = session;
    if (!['GET', 'HEAD'].includes(req.method)) headers.origin = origin;
    // Ни Basic-пароль, ни заголовки GitHub, ни адрес клиента не передаются приложению.
    const target = new URL(upstream);
    const remote = httpRequest({ hostname: target.hostname, port: target.port, path: req.url, method: req.method, headers,
      timeout: 35000 }, reply => {
      if (res.destroyed) { reply.destroy(); return; }
      const output = { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY',
        'Referrer-Policy': 'no-referrer', 'X-Robots-Tag': 'noindex, nofollow' };
      for (const name of ['content-type', 'content-disposition', 'content-security-policy', 'set-cookie', 'vary']) {
        if (reply.headers[name]) output[name] = reply.headers[name];
      }
      if (reply.statusCode >= 300 && reply.statusCode < 400) {
        // Только относительные редиректы остаются в пределах защищённого сайта.
        const location = reply.headers.location;
        if (!location?.startsWith('/') || location.startsWith('//') || /[\\\x00-\x20]/.test(location)) {
          reply.destroy(); finish(502, 'Недопустимое перенаправление.'); return;
        }
        output.location = location;
      }
      res.writeHead(reply.statusCode, output);
      reply.on('error', () => res.destroy());
      reply.pipe(res);
    });
    remote.on('timeout', () => remote.destroy());
    remote.on('error', () => { if (!res.headersSent) finish(502, 'Сервер временно недоступен.'); else res.destroy(); });
    let size = 0;
    req.on('data', chunk => {
      size += chunk.length;
      if (size > maxBody) {
        if (!res.headersSent) finish(413, 'Файл слишком большой.', { Connection: 'close' });
        remote.destroy(); req.resume(); return;
      }
      if (!remote.destroyed && !remote.write(chunk)) { req.pause(); remote.once('drain', () => req.resume()); }
    });
    req.on('end', () => remote.end());
    req.on('error', () => remote.destroy());
    res.on('close', () => remote.destroy());
  });
  server.maxConnections = 64;
  server.keepAliveTimeout = 5000;
  return server;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const credentials = JSON.parse(await readFile('/run/secrets/team_access', 'utf8'));
  const server = createAccessGateway({ origin: process.env.PPR_PUBLIC_ORIGIN, credentials });
  server.listen(3000, '0.0.0.0');
  const stop = () => { server.close(); server.closeAllConnections(); };
  process.once('SIGTERM', stop);
  process.once('SIGINT', stop);
}
