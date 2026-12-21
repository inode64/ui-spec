# Changelog

## Unreleased

- Declare Node.js 22 as the oldest supported version in `package.json`.
- Name the annotated application with `--root PATH` in every Python command. `--dir`,
  `ui-spec.config.yaml` and other relative paths start there.
- Stop `open` and `serve` before they start when `--dir` exists and is not a directory,
  as with `./ui-spec` in the folder where the launcher is installed.
- Show in the README an example request for an assistant that applies saved tasks.

## 1.0.0

First release of UI Spec and the version 1 document format.

### Browser inspector

- Select an element and attach descriptions, permanent rules and one-time Chat requests.
- Override responsive layouts for mobile, tablet, desktop, touch and print.
- Save in browser storage, export YAML or JSON, or copy a prompt for an AI assistant.
  Selection labels omit form values.
- Try the interactive gift card checkout with `ui-spec demo` using Node.js alone.

### Project files and CLI

- Open a trusted site in a temporary Chromium profile with `ui-spec open`.
  Use `ui-spec serve` for the development script tag and bookmarklet.
- Save page and project documents in `ui-spec/`. Track previous values in `before`.
- Review pending tasks with `check --pending --revisions`. Clear verified changes
  with `clean`, preserving permanent rules and checking revisions before writes.
- List structured tasks and diagnostics with `check --json` and generate a prompt
  from saved project and page annotations with `prompt --page /checkout`.
  Add `--compact` for agents that have loaded the ui-spec skill.
- Use `--uv` to run the Python commands in an isolated environment.

### Integrations

- Include the browser module, standalone script, TypeScript declarations,
  JSON Schema and portable Agent Skill in the npm package.
