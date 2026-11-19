import test from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer, request } from 'node:http';
import { createGateway } from './tunnel-gateway.mjs';

const publicHost = 'ppr-example-check.trycloudflare.com';
const auth = 'Basic ' + Buffer.from('demo:unit-test-only').toString('base64');

function send(port, path, headers = {}, method = 'GET', body) {
  return new Promise((resolve, reject) => {
    const req = request({ hostname: '127.0.0.1', port, path, method, headers, agent: false }, res => {
      res.setEncoding('utf8');
      let data = '';
      res.on('data', value => { data += value; });
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: data }));
    });
    req.once('error', reject);
    req.end(body);
  });
}

test('защищает UI и API, принимает только выданный HTTPS origin и ограничивает операции', async t => {
  const upstream = createServer((req, res) => {
    const { url, method, headers } = req;
    req.resume();
    res.setHeader('Set-Cookie', 'local-secret=1');
    res.end(JSON.stringify({ url, method, headers }));
  });
  upstream.listen(0, '127.0.0.1');
  await once(upstream, 'listening');
  const gateway = createGateway({ upstreamPort: upstream.address().port, password: 'unit-test-only' });
  gateway.server.listen(0, '127.0.0.1');
  await once(gateway.server, 'listening');
  t.after(() => { gateway.server.close(); upstream.close(); });
  const port = gateway.server.address().port;
  const tls = { host: publicHost, 'x-forwarded-proto': 'https' };
  assert.equal((await send(port, '/', { ...tls, authorization: auth })).status, 403);
  gateway.setPublicHost(publicHost);
  assert.equal((await send(port, '/', { ...tls, 'x-forwarded-proto': 'http', authorization: auth })).status, 403);
  assert.equal((await send(port, '/', tls)).status, 401);
  assert.equal((await send(port, '/api/status', tls)).status, 401);
  assert.equal((await send(port, '/api/status', { ...tls, authorization: 'Basic bad' })).status, 401);
  const owner = { ...tls, authorization: auth };
  const result = await send(port, '/api/status', { ...owner, cookie: 'ppr_admin=secret', 'x-forwarded-host': publicHost });
  const forwarded = JSON.parse(result.body).headers;
  assert.equal(result.status, 200);
  assert.equal(result.headers['cache-control'], 'no-store');
  assert.equal(result.headers['set-cookie'], undefined);
  for (const key of ['cookie', 'authorization', 'x-forwarded-host', 'x-forwarded-proto']) assert.equal(forwarded[key], undefined);
  for (const path of ['/admin', '/admin/login', '/api/admin/usage', '/health/ready', '/api/jobs']) {
    assert.equal((await send(port, path, owner)).status, 404);
  }
  assert.equal((await send(port, '/api/news/../admin/settings', owner)).status, 400);
  assert.equal((await send(port, '/api/%61dmin/settings', owner)).status, 400);
  const post = { ...owner, 'content-type': 'application/json' };
  assert.equal((await send(port, '/api/search', post, 'POST', '{}')).status, 403);
  const sameOrigin = { ...post, origin: `https://${publicHost}` };
  assert.equal((await send(port, '/api/sources', sameOrigin, 'POST', '{}')).status, 404);
  assert.equal((await send(port, '/api/search', { ...sameOrigin, 'content-length': 17000 }, 'POST')).status, 413);
  assert.equal((await send(port, '/api/search', { ...sameOrigin, 'transfer-encoding': 'chunked' }, 'POST', 'x'.repeat(17000))).status, 413);
  assert.equal((await send(port, '/api/jobs/abc/cancel', { ...owner, origin: sameOrigin.origin }, 'POST')).status, 200);
  assert.equal((await send(port, '/api/search', sameOrigin, 'POST', '{}')).status, 200);
  assert.equal((await send(port, '/api/digests/abc/files/pptx', owner)).status, 200);
  for (let index = 0; index < 26; index++) assert.equal((await send(port, '/api/search', sameOrigin, 'POST', '{}')).status, 200);
  assert.equal((await send(port, '/api/search', sameOrigin, 'POST', '{}')).status, 429);
});
