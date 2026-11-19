import type { NextRequest } from 'next/server';

type Context = { params: Promise<{ parts: string[] }> };
const forwarded = ['content-type', 'cookie', 'origin', 'x-csrf-token', 'idempotency-key'];

async function proxy(request: NextRequest, context: Context) {
  const { parts } = await context.params;
  if (parts.some(segment => !segment || segment === '.' || segment === '..' || /[/\\]/.test(segment))) {
    return Response.json({ detail: { code: 'INVALID_PATH', message: 'Некорректный адрес.' } }, { status: 400 });
  }
  const base = process.env.PPR_BACKEND_URL ?? 'http://127.0.0.1:8000';
  if (base !== 'http://backend:8000' && !/^http:\/\/127\.0\.0\.1:[1-9]\d{0,4}$/.test(base)) {
    return Response.json({ detail: { code: 'API_UNAVAILABLE', message: 'Локальный сервер недоступен.' } }, { status: 503 });
  }
  const url = new URL(`/api/${parts.map(encodeURIComponent).join('/')}`, base);
  url.search = request.nextUrl.search;
  const headers = new Headers();
  for (const key of forwarded) {
    const value = request.headers.get(key);
    if (value) headers.set(key, value);
  }
  const length = Number(request.headers.get('content-length'));
  if (length > 32_000_000) return Response.json({ detail: { code: 'BODY_TOO_LARGE', message: 'Файл слишком большой.' } }, { status: 413 });
  const hasBody = request.method !== 'GET' && request.method !== 'HEAD';
  try {
    const body = hasBody ? await request.arrayBuffer() : undefined;
    if (body && body.byteLength > 32_000_000) return Response.json({ detail: { code: 'BODY_TOO_LARGE', message: 'Файл слишком большой.' } }, { status: 413 });
    const response = await fetch(url, { method: request.method, headers, body, cache: 'no-store', redirect: 'manual', signal: AbortSignal.timeout(30_000) });
    const output = new Headers({ 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' });
    for (const name of ['content-type', 'content-disposition', 'content-security-policy']) {
      const value = response.headers.get(name);
      if (value) output.set(name, value);
    }
    for (const cookie of response.headers.getSetCookie()) output.append('set-cookie', cookie);
    return new Response(response.body, { status: response.status, headers: output });
  } catch {
    return Response.json({ detail: { code: 'API_UNAVAILABLE', message: 'Локальный сервер недоступен.' } }, { status: 503 });
  }
}

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
