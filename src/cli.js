#!/usr/bin/env node
import { spawn } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const args = process.argv.slice(2);
const nodeCommands = ['demo', 'version'];
const helpFlags = ['--help', '-h'];
if (args[0] === '--uv' && nodeCommands.includes(args[1])) args.shift();
if (args[0] === 'demo' && args.length === 1) {
  await import('./demo.js');
} else if (args[0] === 'version' && args.length === 1) {
  const manifest = new URL('../package.json', import.meta.url);
  console.log(JSON.parse(readFileSync(manifest, 'utf8')).version);
} else if (!args.length || helpFlags.includes(args[0]) || nodeCommands.includes(args[0])) {
  console.log(`Usage: ui-spec demo
       ui-spec version
       ui-spec [--uv] <command> [options]

  demo     Try the inspector on a local checkout page with browser storage
  version  Print the UI Spec version
  open     Annotate a trusted site in a temporary Chromium profile
  serve    Serve the inspector and save annotations to the project
  check    Validate YAML and list pending changes
  prompt   Print a prompt for saved project and page tasks
  clean    Clear verified tasks

Use --uv to supply Python and PyYAML for open, serve, check, prompt and clean.
Run ui-spec <command> --help for details.`);
  if (nodeCommands.includes(args[0]) && (args.length !== 2 || !helpFlags.includes(args[1]))) process.exitCode = 2;
} else {
  launch(args);
}

function launch(args) {
  const script = fileURLToPath(new URL('../skills/ui-spec/scripts/ui-spec.py', import.meta.url));
  const useUV = args[0] === '--uv';
  const python = process.env.UI_SPEC_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
  const command = useUV ? 'uv' : python;
  // Never resolve dependencies from the application being annotated.
  const prefix = useUV
    ? ['run', '--no-config', '--no-project', '--python', '>=3.10', '--with', 'PyYAML>=6,<7', '--', 'python']
    : [];
  const child = spawn(command, [...prefix, '-IB', '-X', 'utf8', script, ...args.slice(useUV ? 1 : 0)], {
    stdio: 'inherit'
  });

  // A shell reports a process ended by a signal as 128 plus the signal number.
  const SIGNAL_EXIT = { SIGHUP: 129, SIGINT: 130, SIGTERM: 143 };
  for (const signal of Object.keys(SIGNAL_EXIT)) {
    process.on(signal, () => child.kill(signal));
  }
  child.on('error', error => {
    const hint = useUV
      ? 'Install uv or omit --uv.'
      : 'Install Python 3.10+ and PyYAML 6, set UI_SPEC_PYTHON or use --uv.';
    console.error(`Cannot run ${command}. ${hint} ${error.message}`);
    process.exitCode = 1;
  });
  child.on('exit', (code, signal) => {
    process.exitCode = code ?? SIGNAL_EXIT[signal] ?? 1;
  });
}
