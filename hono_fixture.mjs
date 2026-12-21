// Run the actual project's Hono gateway. Unsigned discovery and challenge only.
import { execFile } from 'node:child_process';
import { once } from 'node:events';
import { promisify } from 'node:util';
import { createServer } from 'node:http';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { resolve } from 'node:path';

const [file, mode, ...checkerArgs] = process.argv.slice(2);
const oneShot = mode === '--check';
const seenOptions = new Set();
const validArgs = checkerArgs.length % 2 === 0 && checkerArgs.every((arg, index) => {
  if (index % 2) return arg.length > 0 && !arg.startsWith('--');
  if (!['--report', '--expect-token-units', '--expect-asset', '--expect-pay-to'].includes(arg) || seenOptions.has(arg)) return false;
  seenOptions.add(arg);
  return true;
});
if (!file || (mode !== undefined && !oneShot) || !validArgs) {
  console.error('Usage: node hono_fixture.mjs DIST_INDEX [--check [--report FILE] [--expect-token-units DECIMAL] [--expect-asset ADDRESS] [--expect-pay-to ADDRESS]]');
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
      'python3', [checker, port, ...checkerArgs], { timeout: 12000 },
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
