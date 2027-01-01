# UI Spec CLI

## `demo`

Run `npx ui-spec demo` with the npm package installed, or `pnpm run demo` from the
source checkout. Open the printed URL in a browser. This Node.js process serves
only the sample checkout and its scripts on a free loopback port. Annotations
stay in browser storage. Export a copy before stopping the process with Ctrl+C.

## `version`

Run `npx ui-spec version` to print the installed package version. Like `demo`, it runs
on Node.js alone and ignores `--uv`. With the standalone skill, use Python 3.10+ and
PyYAML 6 to run `python3 -IB /path/to/skills/ui-spec/scripts/ui-spec.py version`.

The output is a single line matching `UISpec.version` in the bundled inspector.
The command takes no project options. The YAML format has its own `version: 1`.

## Python commands

The commands `open`, `serve`, `check`, `prompt` and `clean` require Python 3.10 or later and PyYAML 6.
Run them from the application root or specify it with `--root PATH` from another directory.
`--dir`, `ui-spec.config.yaml` and other relative paths start at the application root. UI Spec finds its own
scripts wherever it is installed, so neither option names the UI Spec checkout or package.
With the npm package installed, use `npx ui-spec`. With the skill alone, use
`python3 -IB /path/to/skills/ui-spec/scripts/ui-spec.py` with the actual path to the script.

If you have [uv](https://docs.astral.sh/uv/), use `npx ui-spec --uv` in place of
`npx ui-spec` in the commands below. For example, `npx ui-spec --uv check` runs in
an isolated environment with PyYAML. The first run may download Python and packages.
The default launcher uses `UI_SPEC_PYTHON` if set, then `python3` (`python` on Windows).

## `open`

```sh
npx ui-spec open https://shop.example/login
npx ui-spec open http://localhost:8080 --panel open --exclude /account/recovery
```

Open a **trusted** site in a temporary Chromium profile. Navigation and sign-in go directly
to that site. Actions affect the real application. Select **UI Spec → Select element → Chat → Add & save**
to write an annotation. Look for **Saved to** before navigating away. Closing all windows from
this launch or pressing Ctrl+C stops the local service and removes the temporary profile. On Linux
and macOS, closing the terminal does the same. Saved YAML stays in the project.

To keep the browser open after closing the terminal, detach the command from the shell in Bash or zsh:

```sh
npx ui-spec open https://shop.example/login >/dev/null 2>&1 & disown
```

`nohup` has this effect only when you run `ui-spec.py` directly, because Node.js does not keep
the hangup signal ignored in the npm launcher.

| Argument | Behavior |
| --- | --- |
| `URL` | HTTPS, or HTTP on localhost, a subdomain of localhost, 127.0.0.1 or [::1]. Sign in on the page. Keep secrets out of the URL. |
| `--root PATH` | Annotate the application in this directory. Defaults to the current working directory. |
| `--dir PATH` | Write annotations under this directory. Defaults to `ui-spec/` in the application root. A path that exists and is not a directory stops the command before the browser opens. |
| `--browser PATH` | Choose an executable that supports unpacked extensions. By default the launcher looks for `chromium`, `chromium-browser` or `chrome-for-testing` on PATH and then for full Chromium in the Playwright cache. |
| `--panel open` | Show the panel immediately. The default `collapsed` shows the floating button. |
| `--exclude /path` | Skip this path and its descendants. Repeat for more paths. |
| `--dev` | Use `development.url` from the [configuration](#optional-defaults) instead of `browser.url`. Start your application separately. |

If Chromium is missing, install Chromium or run `playwright install chromium` in an environment
with Playwright. A browser that silently rejects unpacked extensions will fail the startup check.
Try `--browser` with Chrome for Testing. See [browser isolation](integration.md#browser-extension).

### Optional defaults

Place `ui-spec.config.yaml` in the application root, alongside the `ui-spec/` directory.
This keeps launcher settings separate from page documents, including a page named `/config`.

```yaml
version: 1
browser:
  url: https://shop.example/login
  panel: collapsed
  exclude:
    - /account/recovery
development:
  url:
    - http://localhost:3000
    - http://localhost:8080
```

Use `npx ui-spec open` for the default site or `npx ui-spec open --dev` for development.
Each `url` takes one address or a list in order of preference. With a list, `open` visits the first site that
accepts a connection within 3 seconds and names the ones that failed. An HTTP error page counts as available.
If every site fails, the command stops before the browser opens. It never goes from one `url` to the other,
so a stopped development server does not lead to the live site.
The check connects directly. For a site behind a system proxy, pass its URL in the command, which skips the check.

With several configured sites, the header of the panel has a **Site** menu with the addresses of both `url` fields,
under **Browser** and **Development**. An address in both fields appears under **Browser**, because actions there are real.
Choose one to open that address in the same window. With the keyboard, press Space to open the list, the arrows to
move through it and Enter to choose. The browser asks first if there are unsaved changes.
The inspector works on all of these sites, and their pages can read the addresses in the menu.
A URL passed in the command opens only that site, without the menu.

An explicit URL or panel state takes precedence. Command-line exclusions add to configured ones.
A field left empty counts as absent.
`open` stops on an invalid setting in the file unless the command replaces its value. [`check`](#check) reports it
in both cases, without opening a browser.
Only the Chromium engine and temporary profile are supported. All the sites share the same documents
for matching routes. Use separate directories for unrelated applications.

## `serve`

```sh
npx ui-spec serve [--root PATH] [--dir ui-spec] [--port 4790] [--origin URL]...
```

| Option | Default | Purpose |
| --- | --- | --- |
| `--root` | Working directory | Root of the application to annotate |
| `--dir` | `ui-spec` | Specification directory relative to the application root. It must be a directory if it exists |
| `--port` | `4790` | Port on `127.0.0.1` |
| `--origin` | None | Additional trusted origin such as `https://bookings.wip.example`. Repeat for each origin. |

On startup, the server prints its address and a development script tag. By default, it accepts HTTP and HTTPS
origins on `localhost`, `127.0.0.1`, `::1`, `*.localhost` and `*.test` on any port.
For additional origins, `--origin` treats HTTPS port 443 and HTTP port 80 as implicit.
Include any other port explicitly.

| Request | Response |
| --- | --- |
| `GET /` | A bookmarklet to drag to the bookmarks bar and a script tag to copy |
| `GET /ui-spec-overlay.js` | The browser inspector |
| `GET /ui-spec?page=/checkout` | `{"spec": …, "file": "ui-spec/checkout.yaml", "revision": "…"}` |
| `POST /ui-spec?page=/checkout&revision=REVISION` | Saves the JSON request body using the same fields as the YAML document and returns the saved document and revision |

Use `page=%40global` for the shared project file. The revision is the SHA-256 digest of the original file bytes.
For a missing file the server returns `spec: null` and `revision: "missing"`. Include that revision in the save
URL, then use the revision returned by each POST for your next edit. A POST without a revision can only create
a file.

The server and `clean` use a short-lived lock next to each file, such as `checkout.yaml.lock`.
They check the revision again while holding the lock and replace the file atomically.
An external editor can still write between the final check and the replacement. Ctrl+C and the other
stop signals wait for the write in progress. If a process crashes or is killed while holding a lock,
confirm that no writer is running before removing the stale lock.

| HTTP status | Cause |
| --- | --- |
| 400 | Invalid URL, page key or JSON, a [format](format.md) violation, or a document for a different page |
| 403 | Unauthorized origin or invalid `Host` header |
| 404 / 405 | Unknown route or unsupported method |
| 409 | The revision changed, another writer holds the lock or another route owns the file. Choose distinct page names for colliding routes. |
| 411 | Missing `Content-Length` |
| 413 | The request body or resulting YAML exceeds 1 MiB |
| 415 | The request content type must be `application/json` |
| 422 | The existing file is invalid or exceeds 1 MiB, or a save would replace a symbolic link. The server preserves it. |
| 500 | The system refused to read or write the file |

The server rejects duplicate keys in JSON and YAML. Before replacing a file, it checks that the result fits
the reader's size and structure limits. The limit is 100,000 nodes, counting collections and scalar values
but excluding mapping keys. A write that exceeds the node limit returns 400 and leaves the file intact.

## Safeguards

The server can write to the checkout at a browser's request. Use it with trusted development applications.

- It listens only on `127.0.0.1`.
- Requests with an unauthorized `Origin`, including `Origin: null`, receive 403. Only allowed origins receive
  CORS headers.
- POST requires `Content-Type: application/json`. A cross-origin form cannot submit that content type without a
  successful preflight.
- The `Host` header must be `127.0.0.1:PORT` or `localhost:PORT`. Port 80 can be omitted. A site that rebinds its DNS to loopback
  still sends its own host name and the server rejects the request.
- Responses include `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Generated file names have no path separators or dot segments. The server validates the document, writes a
  temporary file and replaces the target atomically. It creates the directory with mode 0700 and files with
  mode 0600.
- The server has no authentication. Local programs can send writes. Stop it when you finish.

## Linux services

Use one of these services to run `serve` on demand on a trusted, single-user development machine.
Other local accounts can reach `127.0.0.1:4790` and write annotations without signing in.
Keep the server off shared and production hosts. The OpenChamber panel reads project files directly
and works with the server stopped.

The examples use the project owner's account `user1` and the application root `/srv/example`.
Replace both with your own values. Create the project's `ui-spec/` directory as its owner first.
The services run the Python helper directly. Check that `/usr/bin/python3` is Python 3.10+ and can
import PyYAML 6 in isolated mode. If using a virtual environment, change the interpreter path in the service file.

From the root of the extracted npm package or source checkout, install the helper and the inspector script.

```sh
/usr/bin/python3 -IB -c 'import yaml; print(yaml.__version__)'
sudo install -d -m 0755 /opt/ui-spec
sudo install -m 0644 skills/ui-spec/scripts/ui-spec.py skills/ui-spec/scripts/ui-spec-overlay.js /opt/ui-spec/
```

### OpenRC

The [OpenRC script](../deploy/ui-spec.initd) uses `supervise-daemon`.
Set `command_user="user1"` and `directory="/srv/example"` in `/etc/conf.d/ui-spec` for your project.

```sh
sudo install -m 0755 deploy/ui-spec.initd /etc/init.d/ui-spec
sudo rc-service ui-spec start
sudo rc-service ui-spec status
```

Open <http://127.0.0.1:4790/> and stop the service with `sudo rc-service ui-spec stop` when done.

### systemd

Edit `User=`, `WorkingDirectory=` and `ReadWritePaths=` in the [systemd unit](../deploy/ui-spec.service).
Keep the writable path limited to the project's `ui-spec/` directory.

```sh
sudo install -m 0644 deploy/ui-spec.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start ui-spec.service
sudo systemctl status ui-spec.service
```

Open <http://127.0.0.1:4790/> and stop the service with `sudo systemctl stop ui-spec.service` when done.

## `check`

```sh
npx ui-spec check [--root PATH] [--dir ui-spec] [--pending] [--revisions] [--json]
```

For every `*.yaml` file in the directory, the command applies the same strict reader as the server, checks
the file name against `page` and warns when an element with rules or pending work lacks a direct
`id` or `data-ui-id` selector.
If the application root has a `ui-spec.config.yaml`, the command also validates those
[launch settings](#optional-defaults), without connecting to any site.
It counts elements and permanent rules and lists pending `chat` and `before` entries per file.
Both `rules` and `chat` accept free text in any language. A structural error
sets exit status 1, so you can run it in CI or a hook.

```text
ui-spec/index.yaml: 3 elements, 3 permanent rules, 0 pending chat items, 0 pending changes
```

With `--pending` the command validates the same files and prints only tasks, warnings and errors.
Exit status 0 with no output means there are no saved tasks. Here are two example requests.

```text
ui-spec/tabs_html.yaml [/tabs.html] pay (#pay in #panel-payment): Increase the margin on mobile
ui-spec/index.yaml [/] pay (#pay): change devices.mobile "Left aligned" → "Centered"
```

Add `--revisions` to show the SHA-256 revision of each file with pending work and number
Chat messages from 1 within each element. Field changes show the original and current values.
A null on the left means a new field. A null on the right means a cleared override.

### JSON report

`npx ui-spec check --json` writes one JSON object to stdout. Add `--pending` to
omit files with no tasks. Both forms always include revisions and one-based Chat
numbers. Adding `--revisions` leaves the JSON unchanged.

| Field | Meaning |
| --- | --- |
| `version` | Report format version, currently `1` |
| `ok` | True when validation succeeded |
| `files` | Valid documents in file name order, each with `file`, `page`, `revision`, `counts` and `tasks` |
| `errors`, `warnings` | Arrays of `{file, message}` diagnostics, including for files filtered out by `--pending` |

Relative directories stay relative to the application root. For example,
`--dir examples/pending` reports `examples/pending/checkout.yaml`, and `--dir .`
reports `checkout.yaml`. For an absolute directory the display path includes
only the final directory name and the file name.

Each file counts `elements`, `rules`, `chat` and `changes`. Each task names an
`element` (the YAML key), a CSS `selector` and an optional `view`. For example:

```json
[
  {"element":"pay","selector":"#pay","type":"chat","message":1,"text":"Show the total"},
  {"element":"pay","selector":"#pay","type":"change","field":"devices.mobile","before":null,"after":"Full width"}
]
```

Use the file's `page` and `revision` with the task's `element` and either `message`
or `field` when [clearing verified tasks](#clean). Values retain their types,
including breakpoint objects and `null`. Warnings alone leave the exit status at 0.
Invalid documents and missing directories return 1 with `ok: false`. Parse the
report even on failure to display diagnostics. An empty directory is valid.

## `prompt`

```sh
npx ui-spec prompt --page /checkout
npx ui-spec prompt --page /checkout --compact
npx ui-spec prompt --page @global
```

Print Markdown for the saved route and the optional shared project file. Use
`--page @global` for project tasks alone. Pass the exact `page` from the report,
including any `:id` segments. Use `--root PATH` from outside the application and
`--dir PATH` for a custom specification directory.

The prompt lists only pending changes and Chat requests as tasks. Matching keys
or selectors from the other scope supply context, including rules, views and
inherited breakpoints. If both entries specify a `view`, they must name the same
view to share context. A page prompt can repeat shared tasks across routes.
Apply each shared task once.

The CLI uses 768 and 1024 px when the saved documents omit breakpoints. To share
custom defaults with the CLI, set them in `@global.yaml`. Settings supplied only
through `UISpecConfig.breakpoints` apply in the browser.

Use `--compact` when the agent has already loaded the [ui-spec skill](../skills/ui-spec/SKILL.md).
It shortens the instructions for applying and closing tasks. The file paths, task
list, rules and matching context stay the same. Keep the full prompt for a standalone chat.

The command reads saved files only. It never writes files or contacts an AI service.
With no tasks, the prompt says so and exits successfully. A missing requested
document, invalid YAML or a route collision returns 1 with a diagnostic on stderr
and no partial prompt. Use the inspector to export browser-only or unsaved work.

## `clean`

Clear verified work from the selected YAML files. By default the command clears all
`before` entries in the directory. Narrow the selection when a task covers only part of the work.

When writing with `--page`, supply the SHA-256 from the `check --pending --revisions`
listing you reviewed. This includes `--page @global`. A preview can omit the hash.
If you supply one, the preview checks it too.

| Option | Selection |
| --- | --- |
| `--root PATH` | Application root, default the working directory |
| `--dir PATH` | Specification directory, default `ui-spec` |
| `--page ROUTE` | One route or `@global` |
| `--element KEY` | Exact YAML key in the selected files |
| `--revision HASH` | Required for writes with `--page`. Applies only to that document |
| `--chat` | Clear Chat messages only |
| `--all` | Clear both Chat and previous values |
| `--field NAME` | Only this edit, e.g. `description`, `devices.mobile` or `breakpoints` |
| `--message N` | Only this numbered message. Requires a page and element |
| `--dry-run` | Show what would be cleared without writing |

Repeat or combine `--field` and `--message` to select individual tasks. Use `--all` only for
a fully reviewed selection. This example previews the mobile edit in the
[checkout example](agent-workflow.md#close-one-verified-field) and leaves Chat open.
Set `REVISION` to the reviewed hash for `/checkout` before running the second command.
Remove `--dry-run` to write the result after verification.

```sh
npx ui-spec check --pending --revisions
npx ui-spec clean --page /checkout --element amount --revision "$REVISION" \
  --field devices.mobile --dry-run
```

Recheck remaining tasks after a write. Revisions and message numbers can change.
A revision mismatch stops cleanup. Review any new work before retrying.

Without `--page`, cleanup works from the directory contents at the time the command
starts. To protect a previous review across several files, run once per page with its
reviewed hash. A directory preview and a later write are independent operations.

The command validates the selection, prepares temporary files, acquires all required
locks and checks the revisions before the first replacement. If preparation fails,
all originals stay in place. Each replacement is atomic and checks its revision again.
A failure during replacement can leave earlier replacements in place.

Only changed documents are rewritten in the server's YAML format, which can normalize
formatting and replace hand-written comments. Current values, permanent rules and
unselected requests remain intact.

## Tests

```sh
python3 -IB -m unittest discover -s tests
```

The suite covers file names, strict parsing, round trips, free-text messages, server routes, `check` and `clean`. It tests
rejection of unauthorized or null origins, rebound hosts, plain text, page mismatches, unknown fields,
oversized requests and unreadable files.
