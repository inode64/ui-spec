# Loading the inspector, saving files and verifying changes

Choose how to load the inspector, where to save documents and how to verify the UI. The bundled
examples use Chromium and Playwright. The [open command](server.md#open) prepares an extension
for the selected site on each launch.

The inspector needs Chrome or Edge 105, Firefox 103, Safari 16.4 or a later version. The automated
tests only run the Chromium version that Playwright installs.

## Load the inspector

| Method | Project changes | After reload | Strict content security policy (CSP) | Availability |
| --- | --- | --- | --- | --- |
| [Application integration](#application-integration) | Backend and template | Loads automatically | Use a permitted application asset | Bring your own endpoint |
| [Development script tag](#development-script-tag) | Template and development CSP | Loads automatically | Adjust the development policy | Tested |
| [Bookmarklet](#bookmarklet) | None | Click again | Blocked in the strict CSP demo | Tested |
| [Userscript](#userscript) | None | Loads automatically | Depends on the manager | Untested |
| [Browser extension](#browser-extension) | None | Loads automatically | Depends on the extension's permissions and execution context | `open URL` |

Every option uses the same `ui-spec-overlay.js` script and [document format](format.md).

### Options

Set `window.UISpecConfig` before a script tag loads, or pass the same options to
[`initUISpec()`](../README.md#use-the-browser-module). `ui-spec open` chooses its own options.

| Option | Purpose |
| --- | --- |
| `endpoint` | Server URL ending in `/ui-spec`. It overrides `data-endpoint`. Omit both to use browser storage |
| `page` | [Page name](format.md#pages-and-views), as text or a function that returns it |
| `breakpoints` | Default widths, such as `{ tablet: 600, desktop: 960 }`, when the YAML sets none |
| `ui` | Set it to `false` to load the data [without the panel](verification.md#optional-browser-automation) |
| `seed` | Initial `elements` for a page without a saved document. If it names another `page`, the inspector ignores it. With a server, press **Save** to keep it |
| `specPath` | File path that prompts and exports show for the page when there is no endpoint |

### Application integration

For daily use in an application that runs from its checkout, serve the inspector and provide a
same-origin [endpoint](server.md#serve) that reads and writes `ui-spec/`.

- The application can reuse its authentication, CSRF protection and role checks. Same-origin requests
  need no cross-origin setup and developers have no extra server to start.
- Include the script on every development page and make sure the application CSP allows it.
- Each stack needs its own endpoint implementation and maintenance. The process must have write access
  to the checkout. A container without the source tree cannot update those files.
- Keep the integration behind an operator-controlled development setting and out of production.

### Development script tag

For frequent use across a team, add the tag printed by `npx ui-spec serve` to the development template.

```html
<script src="http://127.0.0.1:4790/ui-spec-overlay.js" data-endpoint="http://127.0.0.1:4790/ui-spec" defer></script>
```

If the application sets a CSP, its development policy must allow `http://127.0.0.1:4790` in
`script-src` and `connect-src`. The panel needs nothing in `style-src`. If the policy lists names in
`trusted-types`, add `ui-spec`.

For parameterized routes, set `window.UISpecConfig = { page: '/bookings/:id' }` before the tag so all
booking detail pages share one document.

- Alt+Shift+S works after each reload on any page with the tag. Team members need no browser setup.
- The development policy can differ from the production policy. You can also configure page names and
  breakpoints per project.
- Each project needs a template change, an environment check and any necessary CSP changes.
  Check the production build to make sure it does not request the local script.
- Each developer must run `npx ui-spec serve` while using the inspector.

Try the [script tag demo](../demo/with-script.html) using the [demo instructions](../CONTRIBUTING.md#try-the-demo).

### Bookmarklet

The bookmarklet is a browser bookmark that runs JavaScript. It inserts the script tag into the current
page and opens the panel. Start the server, visit <http://127.0.0.1:4790/> and drag the button to your
bookmarks bar.

- This is useful for occasional annotations and projects where you want to leave the templates as they are.
  One bookmark works across projects using the same port.
- Click the bookmark again after a reload or full navigation. Saved documents remain on the server.
- A strict CSP can block the injected script. In the [strict CSP demo](../demo/strict-csp.html),
  Chromium reports a `script-src-elem` violation when loading the inspector. Some policies may also block
  the bookmarklet itself.
- Set up the bookmark in each browser profile. Project-specific settings require a separate bookmarklet
  that sets `UISpecConfig` before loading the inspector.

### Userscript

A manager such as Violentmonkey or Tampermonkey could inject the script automatically on development
URLs listed in `@match`. This would survive reloads without project changes.

Each browser needs the manager and the script. Review the manager's permissions and limit access to the
intended sites. Check the execution context when a strict CSP applies. An isolated script may leave
`UISpec` unavailable to page scripts, the console or Playwright.

### Browser extension

Run `npx ui-spec open https://shop.example/login` from the application root.
The site handles login, cookies and navigation. The inspector runs in an isolated content script
on the exact scheme, hostname and port of the site that you open and of the other
[configured sites](server.md#optional-defaults), only in the main frame. It shares the page DOM.
Use trusted sites and projects only. A site can inspect or manipulate the visible inspector.
Keep private data out of notes and selectors.

The inspector skips common authentication path segments such as `login`, `signin`, `register`,
`oidc`, `oauth`, `2fa`, `mfa` and `reset-password`. Add custom paths with `--exclude`.
This check uses the URL path. It cannot recognize every login dialog or hash-based route.
If a login redirects to another origin, the inspector waits for one of those sites.
If the application lives on another host or port, configure its address or start a new session with the final URL.

A Manifest V3 worker sends only document reads and saves to a private loopback server
using a per-launch key. It omits cookies and refuses redirects. The extension keeps its key
out of the content script. The page's own scripts cannot access the extension's
`window.UISpec`. To test the inspector in this mode, use the visible controls and verify
the saved files. See [browser settings](server.md#open).

### Network considerations

- For an HTTPS development page, check the browser's loopback and mixed-content policies if the local
  script fails to load. The page's CSP still applies.
- A remote development site may trigger a local network permission prompt. Authorize only the intended
  site and pass its origin with `--origin`. The server supports the
  `Access-Control-Allow-Private-Network` preflight response header.
- The local server saves files in your local checkout, even for a remote page.
- Serve static pages over HTTP. Opening a page via `file://` can send `Origin: null`, which the server rejects.

## Save documents

**Save** writes only the selected scope. The server checks each file's revision. If another writer
changed the file, the panel keeps your draft. Use **Export** before reloading so you can reconcile edits.

### Local server

The [local server](server.md) writes to `ui-spec/` in the working directory, or in the application named
with `--root`. It supports applications built with different stacks, checks the format before writing
and works with local or authorized remote development pages. Start it for each session with Python and PyYAML available,
or let [uv provide them](server.md#python-commands) with `npx ui-spec --uv serve`.

### Application endpoint

The application writes to `ui-spec/` in its checkout. Developers can reuse the application's origin,
authentication and CSRF protection. This option requires an endpoint in each stack and access to
the checkout.

### Browser storage

Without an endpoint, **Save** writes to `localStorage`. **Export** shows the YAML for copying.
If another tab has changed the stored copy since the last read, **Save** reports the conflict and
keeps the draft. Use **Export** before **Reload**. The comparison and write are separate operations.
For simultaneous edits, use a server with revision checks.

Browser storage needs no server or installation. Clearing site data removes the copy.
Use **Export → Prompt for the AI** to [share the tasks](agent-workflow.md) with an assistant
outside the browser. The storage key depends on the origin, format version and
page, including `@global`. Projects that reuse an origin can share a key.

After connecting the server, use **Review browser copy** to inspect and import a document into the
selected scope. **Save** writes the YAML and preserves the browser copy.

## Verify the UI

See the [verification guide](verification.md) for examples and precautions.

- `npx ui-spec check` validates the format and file names and lists pending `chat` and
  `before` entries. It runs in CI without a browser and does not inspect the DOM.
- Check the selected element in each affected view manually or with an assistant that has
  browser access. This needs no npm dependency in the application.
- A Playwright test suite can repeat the checks in CI. It needs Playwright and a browser. This project's
  browser tests use Python.

## Recommended setup

| Project | Loading method | Storage |
| --- | --- | --- |
| Daily use in an application running from its checkout | Application integration | Application endpoint |
| Frequent annotation across a team | Development script tag | Local server |
| Trial or occasional use without template changes | Bookmarklet | Local server |
| Trusted site with or without sign-in | `open URL` in Chromium | Private local server |

Pair file validation with browser checks. Add Playwright regression tests for behavior that should run
in CI. For most projects, the bundled skill, local server and either the script tag or bookmarklet
cover the workflow without a custom backend.
