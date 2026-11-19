import { spawn } from 'node:child_process';
import { createHash, randomBytes } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { createServer } from 'node:net';
import { access, mkdir, mkdtemp, open, readFile, rm, rmdir, writeFile } from 'node:fs/promises';
import { once } from 'node:events';
import { fileURLToPath } from 'node:url';
import { join, resolve } from 'node:path';
import { createInterface } from 'node:readline/promises';
import { createGateway, validPublicHost } from './tunnel-gateway.mjs';

const root = fileURLToPath(new URL('../', import.meta.url));
const folder = join(root, '.local', 'tunnel');
const lock = join(folder, 'session.json');
const imageCheck = ['ppr-hub-backend:0.1.0', 'ppr-hub-frontend:0.1.0', 'pgvector/pgvector:0.8.7-pg16-trixie', 'redis:7.4.12-alpine'];
const expectedBinary = '341deda3db5ec498a0482254d6c38c0b7cf01a30c37bb5dd95d2216d08955e35'; // 2026.11.1, Windows x64
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

async function getDocker() {
  if (process.platform === 'win32') {
    for (const path of [
      join(process.env.LOCALAPPDATA || '', 'Programs', 'DockerDesktop', 'resources', 'bin', 'docker.exe'),
      join(process.env.ProgramFiles || 'C:\\Program Files', 'Docker', 'Docker', 'resources', 'bin', 'docker.exe'),
    ]) {
      if (await access(path).then(() => true, () => false)) return path;
    }
  }
  return 'docker';
}

function checked(file, args, env = process.env, quiet = false) {
  return new Promise((resolve, reject) => {
    const proc = spawn(file, args, { cwd: root, env, windowsHide: true, stdio: quiet ? 'ignore' : 'inherit' });
    proc.once('error', reject);
    proc.once('exit', code => code === 0 ? resolve() : reject(new Error(`${file}: код ${code}`)));
  });
}

const composeFor = project => ['compose', '--env-file', '.env.example', '-p', project,
  '-f', 'compose.yaml', '-f', 'compose.offline.yaml', '-f', 'compose.tunnel.yaml'];
function composeEnv(project, upstreamPort) {
  const env = { ...process.env, PPR_PORT: String(upstreamPort), COMPOSE_PROFILES: '', COMPOSE_PROJECT_NAME: project };
  delete env.COMPOSE_ENV_FILES;
  if (process.platform === 'win32') {
    delete env.DOCKER_HOST;
    env.DOCKER_CONTEXT = 'desktop-linux';
  }
  return env;
}

async function freePort() {
  const probe = createServer();
  probe.listen(0, '127.0.0.1');
  await once(probe, 'listening');
  const port = probe.address().port;
  await new Promise((resolve, reject) => probe.close(error => error ? reject(error) : resolve()));
  return port;
}

async function confirm() {
  if (!process.stdin.isTTY) throw new Error('Запустите start-tunnel.bat в интерактивном терминале.');
  const terminal = createInterface({ input: process.stdin, output: process.stdout });
  try {
    const value = await terminal.question('Открыть временную HTTPS-ссылку на отдельный DEMO? Введите OPEN: ');
    if (value.trim() !== 'OPEN') throw new Error('Запуск отменён.');
  } finally { terminal.close(); }
}

async function run(localCheck = false) {
  const docker = await getDocker();
  const binary = resolve(process.env.PPR_CLOUDFLARED || join(root, '.local', 'cloudflared', 'cloudflared.exe'));
  if (!localCheck) {
    const hash = createHash('sha256');
    try { for await (const chunk of createReadStream(binary)) hash.update(chunk); }
    catch { throw new Error('Не найден cloudflared.exe. Подготовьте его по инструкции docs/TUNNEL.md.'); }
    if (hash.digest('hex') !== expectedBinary) throw new Error('Контрольная сумма cloudflared не совпала. Запуск запрещён.');
    await confirm();
  }
  await mkdir(folder, { recursive: true });
  let handle;
  try { handle = await open(lock, 'wx', 0o600); }
  catch { throw new Error('Сеанс уже существует. Сначала выполните stop-tunnel.bat.'); }
  const project = `ppr-tunnel-${randomBytes(6).toString('hex')}`;
  const token = randomBytes(32).toString('hex');
  let controller, gateway, cloudflared, stopping = false, stopRequested, stopComplete, stopError, directory;
  const stopped = new Promise(resolve => { stopRequested = resolve; });
  const complete = new Promise(resolve => { stopComplete = resolve; });
  process.once('SIGINT', stopRequested);
  process.once('SIGTERM', stopRequested);
  let composeArgs = null;
  let env;
  try {
    const upstreamPort = await freePort();
    env = composeEnv(project, upstreamPort);
    composeArgs = composeFor(project);
    controller = createServer(socket => {
      socket.setEncoding('utf8');
      socket.setTimeout(5000, () => socket.destroy());
      let received = '';
      socket.on('error', () => {});
      socket.on('data', part => {
        received += part;
        if (received.length > 65) { socket.destroy(); return; }
        if (!received.endsWith('\n')) return;
        if (received.trim() !== token) { socket.destroy(); return; }
        socket.setTimeout(0);
        stopRequested();
        void complete.then(() => socket.end(stopError ? 'error\n' : 'ok\n'));
      });
    });
    controller.listen(0, '127.0.0.1');
    await once(controller, 'listening');
    await handle.writeFile(JSON.stringify({ project, upstreamPort, control: controller.address().port, token }));
    await handle.close();
    handle = null;
    // No pull/build, no .env, no mounting of files from the local installation.
    await checked(docker, ['image', 'inspect', ...imageCheck], env, true)
      .catch(() => { throw new Error('Нет готовых образов DEMO. Сначала соберите их обычным локальным запуском.'); });
    await checked(docker, [...composeArgs, 'up', '-d', '--no-build', '--pull', 'never', '--wait', '--wait-timeout', '120'], env);
    if (await Promise.race([stopped.then(() => true), pause(5).then(() => false)])) return;
    const status = await fetch(`http://127.0.0.1:${upstreamPort}/api/status`, { redirect: 'error', signal: AbortSignal.timeout(5000) });
    const state = await status.json();
    if (!status.ok || state.mode !== 'DEMO' || state.paid_enabled !== false) throw new Error('Запуск заблокирован: не подтверждён DEMO без расходов.');

    const password = randomBytes(18).toString('base64url');
    const proxy = createGateway({ upstreamPort, password, allowLocal: localCheck });
    gateway = proxy.server;
    gateway.listen(0, '127.0.0.1');
    await once(gateway, 'listening');
    const address = `http://127.0.0.1:${gateway.address().port}`;
    if (localCheck) {
      console.log(`Локальный тест без Cloudflare: ${address}\nЛогин: demo\nПароль: ${password}`);
      await stopped;
      return;
    }
    directory = await mkdtemp(join(folder, 'quick-'));
    const config = join(directory, 'config.yml');
    await writeFile(config, '{}\n');
    if (await Promise.race([stopped.then(() => true), pause(5).then(() => false)])) return;
    const tunnelEnv = Object.fromEntries(Object.entries(process.env).filter(([key]) => !/^(?:TUNNEL_|NO_AUTOUPDATE$)/i.test(key)));
    cloudflared = spawn(binary, ['tunnel', '--config', config, '--no-autoupdate', '--url', address, '--metrics', '127.0.0.1:0'],
      { cwd: directory, env: tunnelEnv, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    const publicUrl = new Promise((resolve, reject) => {
      let buffer = '';
      const timer = setTimeout(() => reject(new Error('Cloudflare не выдал URL за 60 секунд.')), 60000);
      const read = chunk => {
        buffer = (buffer + chunk.toString()).slice(-8192);
        const host = buffer.match(/https:\/\/([a-z0-9-]+\.trycloudflare\.com)(?![a-z0-9.-])/i)?.[1]?.toLowerCase();
        if (host && validPublicHost(host)) { clearTimeout(timer); resolve(host); }
      };
      cloudflared.stdout.on('data', read);
      cloudflared.stderr.on('data', read);
      cloudflared.once('error', error => { clearTimeout(timer); reject(error); stopRequested(); });
      cloudflared.once('exit', code => {
        clearTimeout(timer);
        reject(new Error(`cloudflared завершился: код ${code}.`));
        if (!stopping && code) console.error(`cloudflared завершился: код ${code}.`);
        stopRequested();
      });
      void stopped.then(() => clearTimeout(timer));
    });
    const host = await Promise.race([publicUrl, stopped.then(() => null)]);
    if (!host) return;
    proxy.setPublicHost(host);
    console.log(`Временный DEMO: https://${host}\nЛогин: demo\nПароль: ${password}\nБез автоматического ограничения времени. Остановка: stop-tunnel.bat или Ctrl+C.`);
    await stopped;
  } finally {
    stopping = true;
    gateway?.close();
    gateway?.closeAllConnections();
    if (cloudflared && cloudflared.exitCode === null && cloudflared.signalCode === null) {
      const ended = once(cloudflared, 'exit').catch(() => {});
      cloudflared.kill();
      await Promise.race([ended, pause(3000)]);
    }
    try {
      if (composeArgs) await checked(docker, [...composeArgs, 'down', '--volumes', '--timeout', '10'], env);
      if (directory) {
        await rm(join(directory, 'config.yml'), { force: true });
        await rmdir(directory);
      }
      if (handle) await handle.close();
      await rm(lock, { force: true });
    } catch (error) {
      stopError = error;
      throw error;
    } finally {
      stopComplete();
      controller?.close();
    }
  }
}

async function stop() {
  let state;
  try { state = JSON.parse(await readFile(lock, 'utf8')); }
  catch (error) {
    if (error.code === 'ENOENT') { console.log('Туннель не запущен.'); return; }
    throw error;
  }
  const validPort = port => Number.isInteger(port) && port > 1023 && port <= 65535;
  if (!/^ppr-tunnel-[0-9a-f]{12}$/.test(state.project) || !validPort(state.control) ||
      !validPort(state.upstreamPort) || !/^[a-f0-9]{64}$/.test(state.token)) {
    throw new Error('Некорректный файл сеанса.');
  }
  const { createConnection } = await import('node:net');
  const socket = createConnection({ host: '127.0.0.1', port: state.control });
  await new Promise((resolve, reject) => {
    socket.on('error', reject);
    socket.setTimeout(160000, () => socket.destroy(new Error('Истекло время остановки.')));
    socket.once('connect', () => socket.write(state.token + '\n'));
    let result = '';
    socket.on('data', chunk => { result += chunk; });
    socket.once('end', () => result.trim() === 'ok' ? resolve() : reject(new Error('Не удалось остановить DEMO полностью.')));
  }).catch(async error => {
    if (error.code !== 'ECONNREFUSED') throw error;
    // После аварийного выхода шлюза уже нет. Очищаем только собственный временный проект.
    const docker = await getDocker();
    await checked(docker, [...composeFor(state.project), 'down', '--volumes', '--timeout', '10'],
      composeEnv(state.project, state.upstreamPort));
    await rm(lock, { force: true });
  });
  console.log('Туннель закрыт.');
}

try {
  if (process.argv[2] === 'start') await run();
  else if (process.argv[2] === 'check-local') await run(true);
  else if (process.argv[2] === 'stop') await stop();
  else throw new Error('Укажите start, stop или check-local.');
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
