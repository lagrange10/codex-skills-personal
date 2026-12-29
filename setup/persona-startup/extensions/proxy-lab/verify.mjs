import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { get } from 'node:https';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import WebSocket, { WebSocketServer } from 'ws';

const host = '127.0.0.1';
const backendPort = Number(process.env.PERSONA_LAB_BACKEND_PORT ?? 18760);
const proxyPort = Number(process.env.PERSONA_LAB_PORT ?? 18764);
for (const port of [backendPort, proxyPort]) {
  if (!Number.isInteger(port) || port < 1024 || port > 65535) {
    throw new Error('Lab ports must be integers between 1024 and 65535');
  }
}
if (backendPort === proxyPort) throw new Error('The lab requires two different ports');
const origin = `https://${host}:${proxyPort}`;
const marker = 'PERSONA-PROXY-OK';
const labDirectory = fileURLToPath(new URL('.', import.meta.url));
const dataDirectory = resolve(labDirectory, '.state/data');
const caPath = join(dataDirectory, 'caddy/pki/authorities/local/root.crt');
const caddyPath = process.env.PERSONA_LAB_CADDY
  ? resolve(labDirectory, process.env.PERSONA_LAB_CADDY)
  : 'caddy';

const backend = createServer((request, response) => {
  response.setHeader('Content-Type', 'text/plain; charset=utf-8');
  if (request.method === 'GET' && request.url === '/health') {
    response.end(marker);
    return;
  }
  response.writeHead(404).end();
});
const sockets = new WebSocketServer({ server: backend, path: '/ws' });
sockets.on('connection', (socket) => {
  socket.once('message', () => socket.send(marker));
});

function request(path, ca) {
  return new Promise((resolveResponse, reject) => {
    const httpRequest = get(origin + path, { ca, timeout: 1000 }, (response) => {
      response.setEncoding('utf8');
      let body = '';
      response.on('data', (chunk) => { body += chunk; });
      response.on('error', reject);
      response.on('end', () => resolveResponse({ status: response.statusCode, body }));
    });
    httpRequest.on('timeout', () => httpRequest.destroy(new Error('HTTPS probe timed out')));
    httpRequest.on('error', reject);
  });
}

async function verifyWebSocket(ca) {
  const socket = new WebSocket(`wss://${host}:${proxyPort}/ws`, { ca, handshakeTimeout: 2000 });
  const signal = AbortSignal.timeout(4000);
  try {
    await once(socket, 'open', { signal });
    const reply = once(socket, 'message', { signal });
    socket.send('probe');
    const [message] = await reply;
    assert.equal(message.toString(), marker);
  } finally {
    socket.terminate();
  }
}

await mkdir(dataDirectory, { recursive: true });
let proxy;
try {
  backend.listen(backendPort, host);
  await once(backend, 'listening');
  proxy = spawn(caddyPath, ['run', '--config', 'Caddyfile', '--adapter', 'caddyfile'], {
    cwd: labDirectory,
    env: {
      ...process.env,
      PERSONA_LAB_BACKEND_PORT: String(backendPort),
      PERSONA_LAB_PORT: String(proxyPort),
      XDG_DATA_HOME: dataDirectory,
      XDG_CONFIG_HOME: resolve(labDirectory, '.state/config'),
    },
    stdio: ['ignore', 'ignore', 'inherit'],
    windowsHide: true,
  });
  await once(proxy, 'spawn');

  let ca;
  let health;
  const deadline = Date.now() + 15_000;
  while (true) {
    try {
      ca = await readFile(caPath);
      health = await request('/health', ca);
      break;
    } catch (error) {
      if (Date.now() >= deadline || proxy.exitCode !== null) {
        throw new Error('Local Caddy HTTPS ingress did not start', { cause: error });
      }
      await delay(250);
    }
  }

  assert.deepEqual(health, { status: 200, body: marker });
  console.log(`HTTPS /health -> ${health.status} ${health.body}`);
  await verifyWebSocket(ca);
  console.log(`WSS /ws -> ${marker}`);
  const unknownPath = await request('/unused', ca);
  assert.equal(unknownPath.status, 404);
  console.log(`HTTPS /unused -> ${unknownPath.status}`);
} finally {
  if (proxy?.pid && proxy.exitCode === null && proxy.signalCode === null) {
    const closed = once(proxy, 'exit');
    proxy.kill();
    await closed;
  }
  for (const socket of sockets.clients) {
    socket.terminate();
  }
  sockets.close();
  backend.close();
}
