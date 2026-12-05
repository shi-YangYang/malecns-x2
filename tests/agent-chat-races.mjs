// From the project root: node tests/agent-chat-races.mjs (set CHROME_BIN on other hosts).
// Only serve the fixture, the display markup and its JS imports. No kiosk, cloud or robot requests.
import {execFile} from 'node:child_process';
import {existsSync} from 'node:fs';
import {mkdtemp, readFile, rm} from 'node:fs/promises';
import {createServer} from 'node:http';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {promisify} from 'node:util';

const chrome = [process.env.CHROME_BIN, '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser'].find(bin => bin && existsSync(bin));
if (!chrome) throw new Error('Set CHROME_BIN to run the chat interaction checks.');
const root = resolve('frontend');
const page = (await readFile(join(root, 'pages/display.html'), 'utf8'))
  // The fixture replaces app.js: start in its ready state, not behind the startup curtain.
  .replace('<html ', '<html data-screen-ready ')
  .replace('/static/app.js', '/fixture.mjs');
const fixture = await readFile(new URL('./fixtures/agent-chat-races.mjs', import.meta.url));
const server = createServer(async (req, res) => {
  try {
    const path = req.url;
    if (path === '/') { res.setHeader('Content-Type', 'text/html; charset=utf-8'); return res.end(page); }
    res.setHeader('Content-Type', 'text/javascript; charset=utf-8');
    const css={'/static/pico.css':'public/vendor/pico.css','/static/exhibit.css':'src/styles/exhibit.css','/static/message.css':'src/styles/message.css'}[path];
    if(css){res.setHeader('Content-Type','text/css; charset=utf-8');return res.end(await readFile(join(root,css)));}
    if (path === '/fixture.mjs') return res.end(fixture);
    if (/^\/static\/(?:[\w-]+\/)*[\w-]+\.js$/.test(path))
      return res.end(await readFile(join(root, 'src', path.slice(8))));
  } catch { /* No other resources are exposed. */ }
  res.writeHead(404); res.end();
});
const profile = await mkdtemp(join(tmpdir(), 'pip-chat-ui-'));
try {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const {stdout} = await promisify(execFile)(chrome, ['--headless', '--disable-gpu', '--no-first-run',
    '--disable-background-networking', '--disable-extensions', '--user-data-dir=' + profile,
    '--virtual-time-budget=5000', '--dump-dom', 'http://127.0.0.1:' + server.address().port + '/'],
    {timeout: 20000, maxBuffer: 512 * 1024});
  const match = stdout.match(/<script id="race-results" type="application\/json">([^<]*)<\/script>/);
  if (!match) throw new Error('The display did not finish its interaction checks.');
  const results = JSON.parse(match[1]);
  for (const {name, error} of results) console.log((error ? 'FAIL ' : 'PASS ') + name + (error ? ': ' + error : ''));
  if (!results.length || results.some(r => r.error)) process.exitCode = 1;
} finally {
  server.closeAllConnections();
  await new Promise(done => server.close(done));
  await rm(profile, {recursive:true, force:true});
}
