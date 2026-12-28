import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';

const read = path => readFileSync(new URL(path, import.meta.url));
// The demo only serves bundled assets, even when invoked inside a private project.
const files = new Map([
  ['/', ['text/html', read('../demo/checkout.html')]],
  ['/demo.js', ['text/javascript', read('../demo/demo.js')]],
  ['/overlay.js', ['text/javascript', read('../skills/ui-spec/scripts/ui-spec-overlay.js')]]
]);
const host = '127.0.0.1';
const server = createServer((request, response) => {
  if (request.headers.host !== `${host}:${server.address().port}`) return response.writeHead(403).end();
  if (request.method !== 'GET') return response.writeHead(405, { Allow: 'GET' }).end();
  const file = files.get(request.url);
  if (!file) return response.writeHead(404).end();
  const [type, body] = file;
  response.writeHead(200, {
    'Content-Type': `${type}; charset=utf-8`,
    'Content-Security-Policy':
      "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'",
    'X-Content-Type-Options': 'nosniff'
  });
  response.end(body);
});
server.listen(0, host, () => {
  console.log(`Open http://${host}:${server.address().port}/ · Browser storage only. Press Ctrl+C to stop.`);
});
