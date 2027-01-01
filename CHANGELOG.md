# Changelog

## 1.1.0

- Print the installed UI Spec version with `ui-spec version` or `ui-spec.py version`.
- Declare Node.js 22 as the oldest supported version in `package.json`, and the oldest browsers for the
  inspector in the integration guide.
- Name the annotated application with `--root PATH` in `open`, `serve`, `check`, `prompt` and `clean`. `--dir`,
  `ui-spec.config.yaml` and other relative paths start there.
- Stop `open` and `serve` before they start when `--dir` exists and is not a directory,
  as with `./ui-spec` in the folder where the launcher is installed.
- Show in the README an example request for an assistant that applies saved tasks.
- Include OpenRC and systemd service files to run `serve` on a trusted development machine.
- Accept a list of sites in `browser.url` and `development.url`. `open` visits the first one that accepts
  connections.
- Show in the editor of an element the rules and the pending work that the other scope, page or project, has for
  it.
- Filter the **Elements** list by name, key, selector or view, or show only the elements with pending work.
- Move to the first child and to the siblings with the arrow keys while you select an element, also below
  another layer.
- Switch between the configured sites from the panel in the browser of `open`. The menu keeps the addresses of
  `browser.url` apart from those of `development.url`.
- Validate `ui-spec.config.yaml` in `check`, so that CI finds a broken file before someone runs `open`.

### Fixed in the inspector

- Keep the caret in the field in use after Ctrl+S, a window resize or an event of the page.
  The next keys no longer reach the page, nor after pressing a button of the panel with the keyboard.
- Keep **Pending changes** open while you verify its fields.
- Show the panel with its styles when the content security policy of the page only allows its script.
- Work on pages that require Trusted Types.
- Annotate the host of an open shadow tree when you select something inside it, instead of saving
  a selector that finds nothing or another element.
- Save working selectors for SVG elements such as `foreignObject` and for names such as `o:p`.
- Save working selectors in forms with a field named `id` or `children`, and let such a form be selected.
- Warn when several elements match the selector of an annotation.
- Save the exact path of an element whose `id` or `data-ui-id` is repeated in its view, instead of a
  selector that led to the first one.
- Export keys longer than 1,024 characters as YAML that `check` can read.
- Let `initUISpec()` try again after a failed download.
- Select disabled controls with a click or a tap.
- Keep clicks, keys, focus and pasted text of the panel away from the page, even if it listens in the
  capture phase. They no longer close its menus and dialogs, such as those of Headless UI and React Aria,
  and `focus-trap` no longer blocks the panel.
- Type in the panel while a dialog that holds the focus is open, such as those of Radix and shadcn/ui.
  A menu that closes without the focus also stays open.
- Scroll the panel with the mouse wheel while a dialog of the page blocks the scroll outside it.
- Keep the panel usable while a modal dialog of the page is open, to annotate its contents. This includes
  the dialogs of web components, such as those of Material Web and Web Awesome.
- Keep selecting when you press **Select element** before the files are read. The next click reached
  the page.
- Stop a middle click from opening a link while you select an element.
- Return to the page when a router such as Turbo replaces its body.
- Leave the inspector out of the printed page.
- Leave the inspector out of the saved paths. An element that the page added to the end of its body, such
  as a notification, got a path that matched nothing without the inspector.
- Save the edits that a reload kept after an earlier failed read.
- Quote dates and numbers such as `1_000` in the exported YAML, so that YAML 1.1 readers keep them as text.
- Leave hidden elements without a mark in Chrome 105 to 120 and Firefox 106 to 121.
- Import a document whose `elements` field is null as one without elements, as the server reads it.
- Reject text with half of a surrogate pair, such as half of an emoji, in an imported document. The server and
  `check` already refused it. In the text that you type, in a browser copy and in a `seed`, U+FFFD replaces it.
  If this gives several elements the same key, the inspector numbers the repaired keys to keep every annotation.
- Open the entry saved without a view when another one names a container of the same element by hand.

### Fixed in the commands

- Remove the temporary profile and close the browser when the terminal that runs `open` closes,
  or when a supervisor repeats the stop signal. `nohup` still keeps the browser open when it runs
  `ui-spec.py` directly.
- Apply `--exclude` to paths copied from the address bar with encoded characters.
- Choose the newest Playwright build of Chromium. Ignore empty cache variables, which made `open`
  look for a browser inside the application.
- Refuse to save over a symbolic link, as `clean` does, instead of replacing the link.
- Accept browser requests when `serve` uses port 80, and `--origin` values such as `https://shop.example:`.
- Leave absolute directories out of system errors in HTTP replies and reports.
- Report invalid characters in `--page` and invalid YAML escapes as errors without a traceback.
- Quote texts with the separators U+2028 and U+2029, so that YAML 1.2 readers no longer add spaces to
  them or reject the file.
- Write UTF-8 when an assistant runs `ui-spec.py` directly under another encoding.
- Finish `clean` when the reader of its output stops early, as in `ui-spec clean | head`, and end
  the other commands without a traceback.
- Finish the save in progress when a signal stops `serve` or `open`, and the whole batch when it reaches
  `clean`. The lock files they left behind refused every later save of the same page.
- Stop the server or the browser when a terminal hangup only reaches the Node.js launcher. The Python
  process stayed behind and kept the port.
- Reject a key or a selector made only of U+FEFF. The inspector could not open the file.
- Answer HEAD requests with 405, like other unsupported methods, and malformed URLs with 400.
- Treat the same keys and selectors as empty, and the same selectors as stable, in `check` and in the inspector.
  They disagreed about a few control characters and CSS escapes.
- Leave `ui-spec.config.yaml` out of the documents that `check --dir .` and `clean --dir .` read. They took
  it for an invalid page.
- Start the demo with `ui-spec --uv demo`, which ended in a Python usage error.
- Read any empty field under `browser` in `ui-spec.config.yaml`, such as `exclude:` or `panel:`, as an absent one.
  Only an empty `url:` worked.
- Start `serve` and `open` without looking up the name of the local address, which took 35 seconds on some Macs.
- Read a request that is too large before closing its connection. Some clients reported a broken connection instead
  of the 413 answer.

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
