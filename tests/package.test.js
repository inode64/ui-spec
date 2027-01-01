import assert from 'node:assert/strict';
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, posix } from 'node:path';
import test from 'node:test';
import { initUISpec } from '@inode64/ui-spec';

test('server-side imports do not start an inspector', async () => {
  assert.equal(globalThis.UISpec, undefined);
  await assert.rejects(initUISpec(), /in the browser/);
});

test('missing Python reports an actionable error', () => {
  const result = spawnSync(process.execPath, ['src/cli.js', 'check'], {
    env: { ...process.env, UI_SPEC_PYTHON: 'ui-spec-missing-interpreter' },
    encoding: 'utf8'
  });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /UI_SPEC_PYTHON/);
});

test('a signal that only reaches the launcher also stops the server', { timeout: 20000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), 'ui-spec-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  for (const signal of ['SIGHUP', 'SIGINT', 'SIGTERM']) {
    // A group of its own lets the test stop a server that outlives the launcher.
    const child = spawn(process.execPath, ['src/cli.js', 'serve', '--port', '0', '--root', dir], { detached: true });
    const [line] = await once(child.stdout, 'data');
    const url = line.toString().match(/http:\/\/127\.0\.0\.1:\d+\//)[0];
    // The server prints its address before it handles signals, and answers once it does.
    assert.equal((await fetch(url)).status, 200);
    child.kill(signal);
    const exit = await once(child, 'exit');
    try {
      assert.deepEqual(exit, [0, null], signal);
      await assert.rejects(fetch(url), signal);
    } finally {
      if (exit[1]) process.kill(-child.pid, 'SIGKILL');
    }
  }
});

test('the installed tarball includes a standalone skill and resolves the caller’s project', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'ui spec '));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const pnpm = (args, cwd) => execFileSync('pnpm', args, { cwd, encoding: 'utf8' });
  const pack = JSON.parse(pnpm(['pack', '--json', '--pack-destination', dir]));
  assert.equal(pack.version.split('.')[0], '1');
  const files = pack.files.map(file => file.path);
  assert.deepEqual(files.sort(), [
    'CONTRIBUTING.md',
    'LICENSE',
    'README.md',
    'demo/checkout.html',
    'demo/demo.css',
    'demo/demo.js',
    'demo/index.html',
    'demo/strict-csp.html',
    'demo/tabs.html',
    'demo/tabs.js',
    'demo/with-script.html',
    'deploy/ui-spec.initd',
    'deploy/ui-spec.service',
    'docs/agent-workflow.md',
    'docs/format.md',
    'docs/images/checkout.png',
    'docs/images/export.png',
    'docs/integration.md',
    'docs/server.md',
    'docs/verification.md',
    'examples/pending/checkout.yaml',
    'package.json',
    'skills/ui-spec/SKILL.md',
    'skills/ui-spec/agents/openai.yaml',
    'skills/ui-spec/references/format.md',
    'skills/ui-spec/references/schema.json',
    'skills/ui-spec/references/verification.md',
    'skills/ui-spec/scripts/ui-spec-browser.js',
    'skills/ui-spec/scripts/ui-spec-overlay.js',
    'skills/ui-spec/scripts/ui-spec.py',
    'src/cli.js',
    'src/demo.js',
    'src/index.d.ts',
    'src/index.js'
  ]);

  writeFileSync(join(dir, 'package.json'), '{"private":true}');
  // A store of its own keeps every test archive out of the one of the user.
  pnpm(['add', '--offline', '--ignore-scripts', '--store-dir', join(dir, 'store'), pack.filename], dir);
  execFileSync(
    process.execPath,
    [
      '--input-type=module',
      '-e',
      `
    import { initUISpec } from '@inode64/ui-spec';
    import { readFileSync } from 'node:fs';
    import { createRequire } from 'node:module';
    const require = createRequire(import.meta.url);
    if (typeof initUISpec !== 'function') throw Error('missing module entry point');
    require.resolve('@inode64/ui-spec/overlay.js');
    const schema = JSON.parse(readFileSync(require.resolve('@inode64/ui-spec/schema.json')));
    if (schema.properties.version.const !== 1) throw Error('unexpected document version');
  `
    ],
    { cwd: dir }
  );

  const root = join(dir, 'node_modules', '@inode64', 'ui-spec');
  await t.test('relative links and images in the installed Markdown resolve inside the package', () => {
    for (const file of files.filter(path => path.endsWith('.md'))) {
      const markdown = readFileSync(join(root, file), 'utf8');
      for (const [, target] of markdown.matchAll(/\]\(([^)#\s]+)/g)) {
        if (/^[a-z]+:/i.test(target)) continue;
        assert.ok(files.includes(posix.join(posix.dirname(file), target)), `${file} links to missing ${target}`);
      }
    }
  });
  // The CLI must also work in tools that omit assistant-specific metadata.
  rmSync(join(root, 'skills', 'ui-spec', 'agents'), { recursive: true });
  const cli = join(root, 'src', 'cli.js');
  // Neither Python nor uv can start from here.
  const isolated = { cwd: dir, env: { ...process.env, PATH: '', UI_SPEC_PYTHON: 'ui-spec-missing-interpreter' } };
  await t.test('version prints the installed package version without Python or uv', () => {
    for (const command of [['version'], ['--uv', 'version']]) {
      const output = execFileSync(process.execPath, [cli, ...command], { ...isolated, encoding: 'utf8' });
      assert.equal(output, `${pack.version}\n`);
    }
    const help = execFileSync(process.execPath, [cli, 'version', '--help'], { ...isolated, encoding: 'utf8' });
    assert.match(help, /version\s+Print the UI Spec version/);
    assert.equal(spawnSync(process.execPath, [cli, 'version', '--port'], isolated).status, 2);
  });
  for (const command of [['demo'], ['--uv', 'demo']]) {
    const name = command.join(' ');
    await t.test(`${name} only serves the bundled checkout and inspector`, { timeout: 10000 }, async t => {
      const child = spawn(process.execPath, [cli, ...command], isolated);
      t.after(() => child.kill());
      const [line] = await once(child.stdout, 'data');
      const url = line.toString().match(/http:\/\/127\.0\.0\.1:\d+\//)[0];
      assert.match(await (await fetch(url)).text(), /Gift card checkout/);
      for (const path of ['demo.js', 'overlay.js']) assert.equal((await fetch(url + path)).status, 200);
      for (const path of ['package.json', 'ui-spec?page=/']) assert.equal((await fetch(url + path)).status, 404);
      assert.equal((await fetch(url, { method: 'POST' })).status, 405);
    });
    await t.test(`${name} explains its use`, () => {
      for (const [option, status] of [
        ['--help', 0],
        ['--port', 2]
      ]) {
        const result = spawnSync(process.execPath, [cli, ...command, option], { ...isolated, encoding: 'utf8' });
        assert.equal(result.status, status);
        assert.match(result.stdout, /Usage: ui-spec demo/);
      }
    });
  }
  const yaml =
    'version: 1\npage: /\nelements:\n  pay:\n    selector: "#pay"\n    before: {description: Old}\n    chat: [Check the receipt]\n';
  // `check` reads every YAML file of its folder, and pnpm leaves its lockfile in the one of the application.
  mkdirSync(join(dir, 'specs'));
  const file = join(dir, 'specs', 'index.yaml');
  writeFileSync(file, yaml);
  const options = { cwd: dir, encoding: 'utf8' };
  const run = (command, ...args) => execFileSync(process.execPath, [cli, command, '--dir', 'specs', ...args], options);
  const output = run('check', '--pending');
  assert.match(output, /pay \(#pay\): Check the receipt/);
  assert.equal(readFileSync(file, 'utf8'), yaml);
  const pay = ['--page', '/', '--element', 'pay'];
  const rejected = spawnSync(process.execPath, [cli, 'clean', '--dir', 'specs', ...pay], options);
  assert.equal(rejected.status, 2);
  assert.match(rejected.stderr, /requires --revision/);
  assert.equal(readFileSync(file, 'utf8'), yaml);
  const review = run('check', '--pending', '--revisions');
  const revision = review.match(/--revision ([a-f0-9]{64})/);
  assert.ok(revision);
  const report = JSON.parse(run('check', '--json'));
  assert.equal(report.files[0].revision, revision[1]);
  assert.equal(report.files[0].tasks[0].text, 'Check the receipt');
  const prompt = run('prompt', '--page', '/');
  assert.match(prompt, /- \[ \] Check the receipt/);
  assert.match(prompt, /Apply description: "Old" → null/);
  const compact = run('prompt', '--page', '/', '--compact');
  assert.ok(compact.length < prompt.length);
  assert.deepEqual(compact.split('\n## ').slice(1), prompt.split('\n## ').slice(1));
  assert.equal(readFileSync(file, 'utf8'), yaml);
  run('clean', ...pay, '--revision', revision[1]);
  const cleaned = readFileSync(file, 'utf8');
  assert.doesNotMatch(cleaned, /before:/);
  assert.match(cleaned, /Check the receipt/);
});
