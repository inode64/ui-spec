import assert from 'node:assert/strict';
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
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

test('the installed tarball includes a standalone skill and resolves the caller’s project', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'ui spec '));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const npm = (args, cwd) => {
    const cli = process.env.npm_execpath;
    return execFileSync(cli ? process.execPath : 'npm', [...(cli ? [cli] : []), ...args], { cwd, encoding: 'utf8' });
  };
  const [pack] = JSON.parse(npm(['pack', '--json', '--pack-destination', dir]));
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
  npm(['install', '--offline', '--ignore-scripts', '--no-fund', '--no-audit', `./${pack.filename}`], dir);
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
  await t.test('demo only serves the bundled checkout and inspector without Python', { timeout: 10000 }, async t => {
    const child = spawn(process.execPath, [cli, 'demo'], {
      cwd: dir,
      env: { ...process.env, UI_SPEC_PYTHON: 'ui-spec-missing-interpreter' }
    });
    t.after(() => child.kill());
    const [line] = await once(child.stdout, 'data');
    const url = line.toString().match(/http:\/\/127\.0\.0\.1:\d+\//)[0];
    assert.match(await (await fetch(url)).text(), /Gift card checkout/);
    for (const path of ['demo.js', 'overlay.js']) assert.equal((await fetch(url + path)).status, 200);
    for (const path of ['package.json', 'ui-spec?page=/']) assert.equal((await fetch(url + path)).status, 404);
    assert.equal((await fetch(url, { method: 'POST' })).status, 405);
  });
  const yaml =
    'version: 1\npage: /\nelements:\n  pay:\n    selector: "#pay"\n    before: {description: Old}\n    chat: [Check the receipt]\n';
  writeFileSync(join(dir, 'index.yaml'), yaml);
  const output = execFileSync(process.execPath, [cli, 'check', '--dir', '.', '--pending'], {
    cwd: dir,
    encoding: 'utf8'
  });
  assert.match(output, /pay \(#pay\): Check the receipt/);
  const file = join(dir, 'index.yaml');
  assert.equal(readFileSync(file, 'utf8'), yaml);
  const clean = [cli, 'clean', '--dir', '.', '--page', '/', '--element', 'pay'];
  const rejected = spawnSync(process.execPath, clean, { cwd: dir, encoding: 'utf8' });
  assert.equal(rejected.status, 2);
  assert.match(rejected.stderr, /requires --revision/);
  assert.equal(readFileSync(file, 'utf8'), yaml);
  const review = execFileSync(process.execPath, [cli, 'check', '--dir', '.', '--pending', '--revisions'], {
    cwd: dir,
    encoding: 'utf8'
  });
  const revision = review.match(/--revision ([a-f0-9]{64})/);
  assert.ok(revision);
  const report = JSON.parse(execFileSync(process.execPath, [cli, 'check', '--dir', '.', '--json'], { cwd: dir }));
  assert.equal(report.files[0].revision, revision[1]);
  assert.equal(report.files[0].tasks[0].text, 'Check the receipt');
  const promptArgs = [cli, 'prompt', '--dir', '.', '--page', '/'];
  const prompt = execFileSync(process.execPath, promptArgs, { cwd: dir, encoding: 'utf8' });
  assert.match(prompt, /- \[ \] Check the receipt/);
  assert.match(prompt, /Apply description: "Old" → null/);
  const compact = execFileSync(process.execPath, [...promptArgs, '--compact'], { cwd: dir, encoding: 'utf8' });
  assert.ok(compact.length < prompt.length);
  assert.deepEqual(compact.split('\n## ').slice(1), prompt.split('\n## ').slice(1));
  assert.equal(readFileSync(file, 'utf8'), yaml);
  execFileSync(process.execPath, [...clean, '--revision', revision[1]], { cwd: dir });
  const cleaned = readFileSync(file, 'utf8');
  assert.doesNotMatch(cleaned, /before:/);
  assert.match(cleaned, /Check the receipt/);
});
