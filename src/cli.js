#!/usr/bin/env node
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const args = process.argv.slice(2);
// The demo runs on Node.js alone, so there is nothing for uv to provide.
if (args[0] === '--uv' && args[1] === 'demo') args.shift();
if (args[0] === 'demo' && args.length === 1) {
  await import('./demo.js');
} else if (!args.length || ['--help', '-h', 'demo'].includes(args[0])) {
  console.log(`Usage: ui-spec demo
       ui-spec [--uv] <command> [options]

  demo    Try the inspector on a local checkout page with browser storage
  open    Annotate a trusted site in a temporary Chromium profile
  serve   Serve the inspector and save annotations to the project
  check   Validate YAML and list pending changes
  prompt  Print a prompt for saved project and page tasks
  clean   Clear verified tasks

Use --uv before a command to let uv provide Python and PyYAML.
Run ui-spec <command> --help for details.`);
  if (args[0] === 'demo' && (args.length !== 2 || !['--help', '-h'].includes(args[1]))) process.exitCode = 2;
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
