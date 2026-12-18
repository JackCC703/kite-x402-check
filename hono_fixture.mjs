// Run the actual project's Hono gateway. Unsigned discovery and challenge only.
import { execFile } from 'node:child_process';
import { once } from 'node:events';
import { promisify } from 'node:util';
import { createServer } from 'node:http';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { resolve } from 'node:path';

const [file, mode, ...reportArgs] = process.argv.slice(2);
const oneShot = mode === '--check';
const validReport = reportArgs.length === 0
  || (reportArgs.length === 2 && reportArgs[0] === '--report' && !reportArgs[1].startsWith('--'));
if (!file || (mode !== undefined && !oneShot) || !validReport) {
  console.error('Usage: node hono_fixture.mjs DIST_INDEX [--check [--report FILE]]');
  process.exit(2);
}
const { createApp, loadConfig } = await import(pathToFileURL(resolve(file)).href);
const config = loadConfig({
  PAY_TO: '0x1111111111111111111111111111111111111111',
  UPSTREAM_URL: 'http://127.0.0.1:1', KITE_NETWORK: 'testnet',
  PRICE_USD: '0.001', LOG_ENABLED: 'false',
});
const app = createApp(config, {
  facilitator: {
    async getSupported() {
      return { kinds: [{ x402Version: 2, scheme: 'exact', network: 'eip155:2368' }],
        extensions: [], signers: {} };
    },
    async verify() { throw new Error('Unsigned probe must not verify'); },
    async settle() { throw new Error('Unsigned probe must not settle'); },
  },
  async fetchUpstream() { throw new Error('Unsigned probe must not contact upstream'); },
});
const server = createServer(async (req, res) => {
  try {
    if (req.method !== 'GET') { res.writeHead(405).end(); return; }
    const result = await app.fetch(new Request(new URL(req.url, 'http://' + server.address().address + ':' + server.address().port)));
    res.writeHead(result.status, Object.fromEntries(result.headers));
    res.end(Buffer.from(await result.arrayBuffer()));
  } catch (error) {
    console.error(error.message);
    res.writeHead(500).end();
  }
});
const listening = once(server, 'listening');
server.listen(0, '127.0.0.1');
await listening;
const port = String(server.address().port);

if (oneShot) {
  const checker = fileURLToPath(new URL('./hono_check.py', import.meta.url));
  try {
    // Use an async child: the gateway and the checker run concurrently.
    const { stdout } = await promisify(execFile)(
      'python3', [checker, port, ...reportArgs], { timeout: 12000 },
    );
    process.stdout.write(stdout);
  } catch (error) {
    console.error(error.stderr?.trim() || `Probe failed: ${error.message}`);
    process.exitCode = 1;
  } finally {
    await new Promise((resolve) => {
      server.close(resolve);
      server.closeAllConnections();
    });
  }
} else {
  console.log(port);
}
