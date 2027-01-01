# UI Spec

Select an element in a browser and describe the change you want. Copy a prompt into
any AI chat or save the request as YAML for a coding agent. UI Spec records the
selector, page and instructions together. Saving never calls a model.

[Live demo](https://inode64.github.io/ui-spec/demo/) · [Quick start](#quick-start) · [Plugins](#install-the-plugin) · [Browser mode](docs/server.md#open) · [Agent Skill](skills/ui-spec/SKILL.md) · [YAML v1](skills/ui-spec/references/format.md) · [Verification](skills/ui-spec/references/verification.md)

![A checkout with Pay now selected and a request to show the total on the button](docs/images/checkout.png)

Using OpenChamber? [Review saved changes in your chat draft](https://github.com/inode64/openchamber-ui-spec)
and select only the requests you want to send.

## Quick start

Try the [sample checkout](https://inode64.github.io/ui-spec/demo/) in your browser.
To run it locally with Node.js, use `pnpm run demo` in a source checkout or run the following from any directory.

```sh
npx @inode64/ui-spec demo
```

Open the loopback URL printed in the terminal. Choose **Select element**, click
**Pay now**, then open **Chat**. Enter “Show the total on the button, e.g. Pay €27.00.”
and choose **Add & save**. Open **Export** to see the YAML or copy **Prompt for the AI**.

The demo uses a sample gift card and stores edits in the browser. It never submits
a payment or writes project files. Export your work before stopping it with Ctrl+C.
The next run can use a different port and therefore a different storage area.

<details>
<summary>See the exported request</summary>

![The YAML export includes the selector #pay and the requested change](docs/images/export.png)

</details>

## Install in your project

Install the [npm package](https://www.npmjs.com/package/@inode64/ui-spec) in your application.
It needs Node.js 22 or later.

```sh
npm install --save-dev @inode64/ui-spec
```

To use a local build, run `pnpm pack` in the UI Spec checkout. From your application
run `npm install --save-dev /path/to/inode64-ui-spec-1.1.0.tgz`.

Run [`npx ui-spec version`](docs/server.md#version) to check the installed version.
The browser module, **demo** and **version** have no runtime package dependencies.
For **open**, **serve**, **check**, **prompt** and **clean**, choose one of these setups:

- With [uv](https://docs.astral.sh/uv/), put `--uv` before the command. It manages
  Python and PyYAML in an isolated environment. The first run may download them.

  ```sh
  npx ui-spec --uv open http://localhost:8080
  npx ui-spec --uv check --pending --revisions
  ```

- With Python 3.10+ and PyYAML 6 already available, run `npx ui-spec open http://localhost:8080`.
  To install PyYAML in an active virtual environment, run `python -m pip install "PyYAML>=6,<7"`.
  Set `UI_SPEC_PYTHON` to choose another interpreter.

The examples below assume Python is ready. For **open**, use Chromium or Chrome
for Testing. Start your application separately and replace the example URL with its address.

### Gentoo

To have the `ui-spec` command on the system instead of in each application, use the
[inode64 overlay](https://github.com/inode64/inode64-overlay), which is in the official list of repositories.
It brings Node.js, Python and PyYAML. As root:

```sh
emerge --ask --noreplace app-eselect/eselect-repository dev-vcs/git
eselect repository enable inode64-overlay
emaint sync -r inode64-overlay
echo 'dev-util/ui-spec ~amd64' >> /etc/portage/package.accept_keywords/ui-spec
emerge --ask dev-util/ui-spec
```

That installs the latest release. To build the current `main` branch instead, accept `dev-util/ui-spec **`.

Then write `ui-spec` wherever this guide says `npx ui-spec`, without `--uv`. The Agent Skill is in
`/usr/share/ui-spec/skills/ui-spec`.

## Install the plugin

Install from this GitHub repository to give a coding agent the UI Spec workflow,
references and local scripts. The browser inspector also works independently.

**Codex** — run in a terminal.

```sh
codex plugin marketplace add inode64/ui-spec
codex plugin add ui-spec@inode64
```

**Claude Code** — run inside Claude Code.

```text
/plugin install ui-spec --marketplace inode64/ui-spec
```

In a new session, try “List the pending UI Spec requests and their selectors without changing any files.”
For a manual install, extract the plugin ZIP from [Releases](https://github.com/inode64/ui-spec/releases)
and run `claude --plugin-dir /path/to/extracted-folder` in your application. Local YAML commands need
Python 3.10+ and PyYAML 6 or the CLI setup above. [Privacy and data handling](https://inode64.github.io/ui-spec/privacy.html).

## Use UI Spec with any AI assistant

Choose the workflow that fits the tools your assistant can use.

- **Chat only.** Use **Copy prompt for this element** or **Export → Prompt for the AI**
  for the whole page and shared tasks. Paste the result into any text chat. It includes
  the selectors, rules, requested changes and device settings. Share the relevant code
  if needed and ask for a patch and steps to verify it. No skill or file access is required.
- **Project files.** Save to YAML and ask the assistant to read the page file and
  `ui-spec/@global.yaml` if present. Specify which elements or tasks to work on.
- **Optional Agent Skill.** If the assistant supports skills, copy the entire
  `skills/ui-spec/` directory from the source or package into its skills directory.
  The [skill](skills/ui-spec/SKILL.md) explains how to find, verify and close pending
  work. The files under `agents/` are optional integration metadata.

For example, after saving a Chat request on `/checkout`, write this to an assistant
that can read and edit the application:

> Apply the pending UI Spec requests for `/checkout`. Read `ui-spec/checkout.yaml` and
> `ui-spec/@global.yaml` if present and keep their rules. Check the result on mobile
> and desktop, then clear only the tasks you verified and tell me what remains.

If the assistant runs in another folder, name the application, e.g. “Apply the pending
UI Spec requests in `~/projects/shop`”. The CLI takes the same folder with `--root`.

## Annotate your first page

1. In the application root, run `npx ui-spec open https://shop.example/login` with your own trusted URL.
   For a local app, start your development server and use its URL, e.g. `npx ui-spec open http://localhost:8080`.
   From another folder, add `--root /path/to/app`. The annotations go to that application's `ui-spec/`.
   [Browser mode](docs/server.md#open) requires Chromium or Chrome for Testing.
2. Sign in directly in the new window. Navigate to the page you want to annotate. The floating
   **UI Spec** button appears on the chosen origin outside authentication paths. Site actions are live.
3. Press **Alt+Shift+S**. Choose **Page** or **Project**, then **Select element**.
   Edit **Description** or **Devices**. In **Rules**, use **Add rule** for a new rule or
   **Edit → Apply** to revise an existing one.
   Use **Chat** to request a new action starting from the selected element in the UI.
4. Choose **Add** for each Chat message, then **Save** to write the selected scope.
   For a single request, use **Add & save**.
   Wait for **Saved to** and the YAML path. Run `npx ui-spec check --pending --revisions` to see the requests.
   Use `npx ui-spec check` to validate all YAML files.
5. Share the tasks using one of the workflows above. If the assistant updates the YAML
   files after verification, use **Reload** in the panel.

To use an existing development browser, run `npx ui-spec serve`. Open <http://127.0.0.1:4790/>,
drag the bookmarklet to your bookmarks bar and click it on your development page.
Alternatively use the development tag printed by the server.
On a trusted Linux development machine, you can also [start and stop the server with OpenRC or systemd](docs/server.md#linux-services).

For a page at `/checkout`, **Page** writes `ui-spec/checkout.yaml`.
**Project** writes `ui-spec/@global.yaml`. The two sets of rules apply together.
To set the tablet and desktop widths for either document, open **Elements** in that
scope and choose **Edit** or **Customize** under **Breakpoints**. To override them
for one element, open its **Devices** tab. Press **Apply** and then **Save**.

Write both **Rules** and **Chat** in your own language. In this example, “a la derecha”
means to the right of the selected amount field.

```yaml
version: 1
page: /checkout
elements:
  amount:
    selector: '#amount'
    rules:
      - Mantén siempre dos decimales.
    chat:
      - Añade un botón a la derecha para recalcular el importe
    devices:
      mobile: Full width
    before:
      devices:
        mobile: Align right
```

In the [checkout example](examples/pending/checkout.yaml), `before` records the previous
mobile layout and `devices.mobile` gives the target. The example lives outside `ui-spec/`
so the demo starts with no pending work. You can [try closing just the mobile edit](docs/agent-workflow.md#close-one-verified-field).
After verification, close the Chat request with **Done → Save** and the layout edit with
**Pending changes → Mark verified → Save**. You can also use
[`clean`](skills/ui-spec/SKILL.md#clear-verified-tasks). For writes with `--page`,
pass the reviewed hash from `check --pending --revisions` as `--revision`.
The rules remain in place.

## Integrate with an editor or agent

List saved tasks as [JSON](docs/server.md#json-report) or generate the
[prompt](docs/server.md#prompt) for one route, including shared tasks and matching rules.
Both commands are read-only. For example, try the bundled checkout from the source directory:

```sh
node src/cli.js check --json --pending --dir examples/pending
node src/cli.js prompt --page /checkout --dir examples/pending
```

In an application with the package installed, use `npx ui-spec check --json --pending`
and `npx ui-spec prompt --page /checkout`. If the agent has loaded the
[ui-spec skill](skills/ui-spec/SKILL.md), add `--compact` to shorten the instructions
while keeping all tasks and context. Review the prompt before sharing it.

## Use the browser module

Import the inspector in a development-only browser entry point. This example uses
a bundler that resolves npm modules. The first call supplies the configuration.
The promise resolves after the initial reads. Inspect `error` before using the data.

```js
import { initUISpec } from '@inode64/ui-spec';

const inspector = await initUISpec({
  endpoint: 'http://127.0.0.1:4790/ui-spec'
});
if (inspector.error) throw new Error(inspector.error);
inspector.open();
```

For plain HTML, load the classic script instead.

```html
<script src="http://127.0.0.1:4790/ui-spec-overlay.js"
        data-endpoint="http://127.0.0.1:4790/ui-spec" defer></script>
```

Omit the endpoint to keep the data in browser storage. Export a copy before switching
origins. For a self-hosted integration, the package exports the classic asset at
`@inode64/ui-spec/overlay.js` and the schema at `@inode64/ui-spec/schema.json`.
Point your YAML editor at `node_modules/@inode64/ui-spec/skills/ui-spec/references/schema.json`
for files matching `ui-spec/*.yaml`.

## Development boundaries

The `serve` command listens on 127.0.0.1. Use it only with trusted local applications and
test data. Localhost addresses and local test domains are accepted by default.
Use `--origin https://app.example` only for an additional trusted origin.
Keep the inspector out of production and respect the site's content security policy.
Stop the server after use.

The server checks file revisions. On a conflict, export unsaved work before reloading
and reconciling changes. No credentials or real customer data belong in the YAML.

## License

[MIT](LICENSE)
