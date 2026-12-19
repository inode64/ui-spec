# Verification

Check the result in the application yourself or with an assistant that can open the page.
If the assistant only has the prompt, ask for steps you can follow in the browser.
The [CLI reference](server.md#check) covers file validation and listing saved requests.

## Devices and views

Follow the [verification checklist](../skills/ui-spec/references/verification.md) for each affected
view. [Locate the selected element](#locate-an-element) at each width, including any
[element breakpoints](format.md#optional-breakpoints). Check `devices.touch` on a screen
without hover and `devices.print` in print preview or by emulating print with Playwright.

## Optional browser automation

With [`ui-spec open`](integration.md#browser-extension), use the visible panel and confirm
saved tasks with `npx ui-spec check --pending --revisions`. The extension runs in isolation.
An undefined `window.UISpec` in the page is expected. Avoid injecting a second inspector.

For a development page using [`serve`](server.md#serve), the page can access the inspector
loaded by a script tag or bookmarklet. If neither is loaded and page policy allows it,
you can load the script without the panel using this function.

```js
async () => {
  window.UISpecConfig = { ui: false };
  const s = document.createElement('script');
  s.src = 'http://127.0.0.1:4790/ui-spec-overlay.js';
  s.dataset.endpoint = 'http://127.0.0.1:4790/ui-spec';
  await new Promise((resolve, reject) => {
    s.onload = resolve;
    s.onerror = () => reject(new Error('Could not load UI Spec'));
    document.head.append(s);
  });
}
```

Wait for `await UISpec.ready` and inspect `UISpec.error` before using `UISpec.data` and
`UISpec.project`. These expose the editor state, including edits to current values.
Use `UISpec.yaml()` to preview how saving the active scope would update `before`.
With the panel enabled, **Review browser copy** lets you inspect and import a local copy.
A missing file acts as an empty document. A read error leaves the work pending.

## Regression tests

Install the [test dependencies](../CONTRIBUTING.md#contributing-to-ui-spec) first.

```sh
python3 -IB -m unittest discover -s tests
python3 -IB skills/ui-spec/scripts/ui-spec.py check
python3 -IB tests/browser.py -v
python3 -IB tests/open_browser.py -v
```

The last two commands use Playwright and Chromium with temporary files and local servers.
The extension tests cover login, panel visibility and saving through `open`.

The suite checks the bookmarklet, strict CSP blocking, the script tag and both tabs at 390, 820 and
1440 px. It covers touch selection, print styles, decimals, saving, recovery and route changes.

## Locate an element

Open the tab or dialog specified by `view` and reproduce the requested state with test data.
In the browser console, use the element's `view` and `selector` from the YAML.
Set `view` to `null` if the element has no saved view.

```js
const view = '#panel-payment';
const selector = '#pay';
const scope = view ? document.querySelector(view) : document;
if (!scope) throw new Error(`Missing view: ${view}`);
const matches = scope.querySelectorAll(selector);
console.log(matches.length);
if (matches.length === 1) console.log(matches[0]);
```

Check that the result identifies the intended element at every width. For multiple matches,
look for a stable ID. For no matches, check the route and active view. After a structural change,
check positional selectors again and test the neighboring controls.
