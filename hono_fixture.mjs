// Run the actual project's Hono gateway. Unsigned discovery and challenge only.
import { createServer } from 'node:http';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';

const file = process.argv[2];
if (!file) throw new Error('Provide a path to the built Hono dist/index.js');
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
server.listen(0, '127.0.0.1', () => console.log(String(server.address().port)));
