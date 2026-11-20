import { strict as assert } from 'node:assert';
import { scryptSync } from 'node:crypto';
import { once } from 'node:events';
import { createServer, request } from 'node:http';
import { test } from 'node:test';
import { createAccessGateway, publicAppPath } from './gateway.mjs';

test('Codespaces: пароль на UI/API/файлы, CSRF, админ-сессия и безопасное проксирование', async () => {
  const origin = 'https://ppr-test-local-3000.app.github.dev';
  const password = 'fixture-team-password-for-tests';
  const salt = 'ab'.repeat(16);
  const credentials = { username: 'team', salt, hash: scryptSync(password, Buffer.from(salt, 'hex'), 64).toString('hex') };
  const seen = [];
  const upstream = createServer((req, res) => {
    const data = [];
    req.on('data', part => data.push(part));
    req.on('end', () => {
      seen.push({ path: req.url, headers: req.headers, data: Buffer.concat(data) });
      if (req.url === '/news/redirect-out') res.writeHead(302, { Location: 'https://example.org' });
      else if (req.url === '/news/redirect') res.writeHead(307, { Location: '/news' });
      else res.writeHead(200, { 'Content-Type': 'application/json', 'Set-Cookie': 'ppr_admin=fixture; Secure; HttpOnly; SameSite=Strict; Path=/api/admin',
        'Content-Disposition': 'attachment; filename="demo.pptx"' });
      res.end('{"mode":"DEMO"}');
    });
  });
  upstream.listen(0, '127.0.0.1'); await once(upstream, 'listening');
  const server = createAccessGateway({ origin, credentials, upstream: `http://127.0.0.1:${upstream.address().port}` });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  const authorization = 'Basic ' + Buffer.from('team:' + password).toString('base64');
  const call = (path, options = {}) => new Promise((resolve, reject) => {
    const req = request({ hostname: '127.0.0.1', port: server.address().port, path, method: options.method ?? 'GET',
      headers: { host: new URL(origin).host, ...(options.auth === false ? {} : { authorization }), ...options.headers } }, res => {
      const data = [];
      res.on('data', part => data.push(part));
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, data: Buffer.concat(data) }));
    });
    req.on('error', reject); req.end(options.body);
  });
  try {
    assert.throws(() => createAccessGateway({ origin: 'https://example.org', credentials }));
    assert.throws(() => createAccessGateway({ origin, credentials: {} }));
    for (const path of ['/', '/_next/static/x.js', '/api/status', '/api/admin/me', '/api/digests/fixture/files/pptx']) {
      assert.equal((await call(path, { auth: false })).status, 401);
    }
    assert.equal((await call('/', { headers: { authorization: 'Basic Zm9vOmJhcg==' } })).status, 401);
    assert.equal((await call('/', { headers: { host: 'example.org' } })).status, 421);
    const denied = await call('/api/search', { method: 'POST', headers: { origin: 'https://example.org' }, body: '{}' });
    assert.equal(denied.status, 403);
    assert.match(denied.headers['content-type'], /application\/json/);
    assert.match(JSON.parse(denied.data).detail.message, /HTTPS/);

    assert.equal((await call('//example.org')).status, 400);
    const before = seen.length;
    for (const path of ['/backend/main.py', '/backend/config.py', '/compose.yaml', '/.env', '/.git/config',
      '/.devcontainer/prepare.py', '/materials/private.pdf', '/storage/demo.sqlite3', '/backups/test.zip',
      '/api/../.env', '/%2e%2e/.env', '/%252eenv', '/_next/static/test.js.map', '/openapi.json', '/docs']) {
      assert.equal((await call(path)).status, 404, path);
    }
    assert.equal(seen.length, before, 'Закрытые пути не должны доходить до приложения');
    assert.equal(publicAppPath('/_next/static/chunks/%5Broot%5D__abc.js'), true);
    assert.equal(publicAppPath('/api/search?query=%D1%82%D0%B5%D1%81%D1%82'), true);
    const login = await call('/api/admin/login', { method: 'POST', headers: { origin, 'content-type': 'application/json',
      'x-forwarded-host': 'example.org', 'x-github-token': 'fixture-never-forward', cookie: `github_session=never-forward; ppr_admin=${'a'.repeat(64)}` }, body: '{"login":"fixture"}' });
    assert.equal(login.status, 200);
    assert.match(login.headers['set-cookie'][0], /Secure; HttpOnly/);
    assert.equal(seen.at(-1).headers.authorization, undefined);
    assert.equal(seen.at(-1).headers['x-github-token'], undefined);
    assert.equal(seen.at(-1).headers['x-forwarded-host'], undefined);
    assert.equal(seen.at(-1).headers.cookie, 'ppr_admin=' + 'a'.repeat(64));
    assert.equal(seen.at(-1).data.toString(), '{"login":"fixture"}');
    assert.equal((await call('/api/news/refresh', { method: 'POST' })).status, 403);
    assert.equal((await call('/api/news/refresh', { method: 'POST', headers: { origin: 'https://example.org' } })).status, 403);
    const rewritten = { host: 'localhost:3000', origin: 'http://localhost:3000',
      'x-forwarded-host': new URL(origin).host, 'x-forwarded-proto': 'https' };
    assert.equal((await call('/api/search', { method: 'POST', headers: rewritten, body: '{}' })).status, 200);
    assert.equal(seen.at(-1).headers.origin, origin);
    for (const localOrigin of ['https://localhost:3000', 'https://127.0.0.1:3000']) {
      assert.equal((await call('/api/admin/login', { method: 'POST', headers: { ...rewritten, origin: localOrigin }, body: '{}' })).status, 200);
      assert.equal(seen.at(-1).headers.origin, origin);
    }
    for (const headers of [{ ...rewritten, 'x-forwarded-host': 'example.org' },
      { ...rewritten, 'x-forwarded-proto': 'http' }, { ...rewritten, origin: 'https://example.org' }]) {
      assert.equal((await call('/api/search', { method: 'POST', headers, body: '{}' })).status, 403);
    }
    const file = await call('/api/digests/id/files/pptx');
    assert.equal(file.status, 200); assert.match(file.headers['content-disposition'], /demo.pptx/);
    assert.equal((await call('/news/redirect-out')).status, 502);
    assert.equal((await call('/news/redirect')).headers.location, '/news');
    assert.equal((await call('/api/admin/documents', { method: 'POST', headers: { origin, 'content-length': '32000001' } })).status, 413);
    assert.equal((await call('/api/admin/settings', { method: 'PATCH', headers: { origin, 'x-csrf-token': 'fixture' }, body: '{}' })).status, 200);
    assert.equal(seen.at(-1).headers['x-csrf-token'], 'fixture');
    let limited;
    for (let i = 0; i < 31; i++) limited = await call('/api/search', { method: 'POST', headers: { origin }, body: '{}' });
    assert.equal(limited.status, 429);
    for (let i = 0; i < 31; i++) limited = await call('/', { auth: false });
    assert.equal(limited.status, 429);
  } finally {
    server.closeAllConnections(); upstream.closeAllConnections();
    await Promise.all([new Promise(resolve => server.close(resolve)), new Promise(resolve => upstream.close(resolve))]);
  }
});
