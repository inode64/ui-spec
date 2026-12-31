# UI Spec file format

Each page has a YAML file in `ui-spec/`. You can edit it in the inspector or by hand.
Share the file or a copied prompt with [any AI assistant](agent-workflow.md).
UI Spec uses the [v1 schema](../skills/ui-spec/references/schema.json).

## Rules and Chat

Write messages in your own language. The inspector stores each message in the field you chose.

- **Rules** describe what the AI must preserve whenever it changes this part of the interface.
  The instructions stay in the file after the work is done.
- **Chat** requests a new action. The AI uses the selected element as the starting point in the UI.
  The change can affect that element, its surroundings or related components. For example, select
  the amount field and enter “Añade un botón a la derecha para recalcular el importe”. The button
  belongs to the right of that field. Use **Done → Save** to clear a completed message.

## Shared project file

Each specification directory can include one optional `@global.yaml`. To create it, choose **Project**
in the panel and select a shared element. Enter a description and press **Save**, add a rule with
**Add rule → Save**, or submit a Chat request with **Add & save**.

```yaml
version: 1
page: '@global'
breakpoints: {tablet: 768, desktop: 1024}
elements:
  site-nav:
    selector: '#site-nav'
    description: Main navigation for the site
    rules:
      - Escape closes the menu on mobile
```

Choose **Page** to edit the current page alone. Save or discard edits before switching scopes.
The inspector reads both documents together. Both sets of rules apply even when element keys match.
When the other scope has rules or pending work for the element that you edit, **Also in Project** or
**Also in Page** lists them above the tabs. It finds the same key or selector, in compatible views.
Keep shared design requirements separate from page-specific ones. If rules conflict, ask the person
who defined them. Apply a shared task once and clear it in the shared file after verification.

The editor reserves `@global` for the project. If `UISpecConfig.page` or the `ui-spec-page` meta tag
assigns that name to a page, editing stops until the page has a valid name. The route `/global` uses
`global.yaml`. Choose a separate directory for each project with `--dir` when starting the server.

## Optional breakpoints

You can omit `breakpoints` from the whole document or define the field next to `selector` for a single
element. The **Description** and **Rules** tabs map to the optional `description` and `rules` fields.
This example sets widths only for the calendar.

```yaml
version: 1
page: /bookings
elements:
  title:
    selector: '#title'
  calendar:
    selector: '#calendar'
    breakpoints: {tablet: 600, desktop: 960}
    devices:
      mobile: Show one month instead of two
```

The panel uses the first complete pair of widths it finds, in this order.

1. The selected element's `breakpoints`.
2. Its document's `breakpoints`.
3. The project settings in `@global.yaml` for a page without its own widths.
4. `UISpecConfig.breakpoints`, if configured.
5. The built-in defaults of 768 and 1024 px.

The [CLI prompt](server.md#prompt) skips step 4. Set shared defaults in `@global.yaml`
so the browser and CLI use the same widths.

In the example, mobile covers widths below 600 px, tablet spans 600 to 959 px and desktop
starts at 960 px.

A shared element and a page element retain their own settings even if they use the same selector.
When creating `@global.yaml`, the panel leaves out page-specific widths. Widths must be safe JavaScript
integers.

A new page starts with a copy of the project's explicit widths. An existing page that omits `breakpoints`
continues to follow changes to the project, and saving it preserves the omission.

| Scope | Where to edit | How to restore inherited widths |
| --- | --- | --- |
| Project | **Project → Elements → Project breakpoints** | **Use defaults** restores the configured widths. |
| Page | **Page → Elements → Page breakpoints** | **Use inherited** follows the project. |
| Element | Select the element and open **Devices → Element breakpoints** | **Use inherited** follows its document. |

Choose **Customize** or **Edit**, enter both minimum widths in pixels and press **Apply**.
Press **Save** to write the selected document. A document setting changes how the inspector
interprets device instructions. Only element edits create `before` entries.
In the source checkout, `ui-spec/index.yaml` uses all five device settings for `#pay`.
Desktop starts at 1024 px for the page and 1200 px for the button. At 1100 px the button
still uses its tablet settings.

## File names

Remove leading and trailing slashes from the page path. Replace each run of characters outside
`[A-Za-z0-9_-]` with a single underscore.

| Page | File |
| --- | --- |
| `/` | `index.yaml` |
| `/bookings` | `bookings.yaml` |
| `/order-tracking/history` | `order-tracking_history.yaml` |
| `/with-script.html` | `with-script_html.yaml` |
| `/bookings/123` with page key `/bookings/:id` | `bookings_id.yaml` |

Page routes must start with `/`, contain no control characters and fit in 200 UTF-8 bytes.
A file name never contains a slash. A page path cannot select a file outside the specification directory.

## Pages and views

Several routes can share a page, and one route can contain several views.

- **Multiple routes on one page.** The inspector takes `location.pathname`, trims trailing slashes and
  replaces numeric segments, UUIDs and long hexadecimal IDs with `:id`. Both `/bookings/123` and
  `/bookings/124` use `/bookings/:id`. For named paths such as `/projects/example`, use
  `<meta name="ui-spec-page" content="/projects/:name">`. The string or function in
  `window.UISpecConfig.page` takes precedence over the meta tag and the path.
- **Multiple views on one route.** Tabs, dialogs and steps can share a file. Each element stores its
  containing view in `view`. The inspector looks for the nearest `role="tabpanel"`, `dialog`,
  `role="dialog"` or `data-ui-view` container. It warns if that container lacks an `id` or a value
  for `data-ui-view`. The inspector resolves the selector inside that view. If the view is
  missing, a matching control in another view keeps its own annotations.
  See the [tabbed demo](../demo/tabs.html).
- **Menus and dialogs.** Open the menu or dialog first and then choose **Select element**. Clicks and
  keys in the panel do not reach the page, so it usually stays open. Only a page that listens for them on
  `window` in the capture phase, from before the inspector loads, can still see them. While you type in the
  panel, the page keeps acting as if it had the focus. A field that validates when you leave it does so
  when you move to another one.
- **Modal dialogs.** The browser blocks everything outside a native `<dialog>` opened with
  `showModal()`, so the inspector moves inside until it closes. This includes the dialogs of web
  components, where it can take a second. It cannot enter a closed shadow tree.
- **Single-page applications.** The panel follows route changes without a reload. Unsaved edits stay
  with their original page. Selection pauses until you return to that route, save your
  edits or confirm that you want to discard them.

## Example

```yaml
version: 1
page: /
breakpoints:
  tablet: 768
  desktop: 1024
elements:
  pay:
    selector: '#pay'
    label: Pay button
    description: Primary button for submitting a payment.
    devices:
      mobile: Full width below the total
      touch: At least 44 px high for easy tapping
      print: Hide the button in print
    rules:
      - Hide the payment button when the amount is zero or empty.
      - Disable the payment button for discounts above 50%.
  total:
    selector: '#total'
    label: Total
    rules:
      - Always display the total with two decimal places
    chat:
      - Show the total in bold
```

| Key | Meaning |
| --- | --- |
| `version` | Always the integer `1` |
| `page` | A route starting with `/` or the reserved value `@global` |
| `breakpoints` | Optional for documents and individual elements. Minimum widths in CSS pixels must satisfy `0 < tablet < desktop`. |
| `elements.<key>` | An element's `id`, its `data-ui-id` or, without a free one, its CSS path |
| `selector` | CSS selector that locates the element |
| `view` | CSS selector for the tab panel or dialog containing the element |
| `label` | A human-readable name |
| `description` | Optional design and behavior requirements for all devices |
| `devices.mobile`, `devices.tablet`, `devices.desktop` | Requirements specific to each width range |
| `devices.touch` | Requirements for screens without hover at any width |
| `devices.print` | Printed page requirements, independent of breakpoints |
| `rules` | Optional list of requirements that must continue to hold |
| `before` | Original values of edited fields, retained until verification |
| `chat` | Actions that start at the selected element and are cleared once complete |

The server sorts elements by key and omits empty fields to keep diffs stable.

## Pending changes

The [sample checkout](../examples/pending/checkout.yaml) keeps its two example tasks outside
the default `ui-spec/` directory. From the repository root, run
`node src/cli.js check --dir examples/pending --pending --revisions` to see the layout edit
and Chat request. The permanent rule stays in the file.

**Save** records the original value of each edited field in `before`. The current value stays
on the element. In this example the mobile layout changed, a tablet layout was added, the print
override was removed and the element now inherits its breakpoints.

```yaml
pay:
  selector: '#pay'
  devices:
    mobile: Full width
    tablet: Centered
  before:
    devices:
      mobile: Right aligned
      tablet: null
      print: Hidden
    breakpoints:
      tablet: 600
      desktop: 960
```

- Only `description`, individual entries under `devices` and the pair of `breakpoints` are tracked.
  Each entry in `before` mirrors the original structure. Use `null` for a previously absent field.
  A quoted `"null"` in a text field is literal text.
- A second edit retains the first original value. Returning to it cancels the request even after a
  reload. The editor omits empty maps. Setting widths equal to the inherited widths has no effect
  on the layout.
- When comparing prose, the inspector normalizes Unicode to NFC, ignores case, trims the ends
  and treats each run of whitespace as one space. It preserves the exact spelling of CSS IDs
  and text inside backticks. Changing `#Árbol` to `#árbol` or `#Pay\.Now` to `#Pay\.now` creates
  a pending edit. Wrap other case-sensitive references in backticks.
- Editing **Rules** updates permanent instructions. Use **Chat** to request a new action.
  Editing labels, rules and messages creates no `before` entry.
- Review each field in **Pending changes**. Use **Mark verified → Save** to clear an edit yourself.
  An assistant with terminal access can use [`clean`](server.md#clean) after checking the implementation. Press **Reload**
  to read the result. **Save** never starts an AI session.

The panel performs the comparison. Manual YAML edits and direct API submissions retain the
`before` entries you supply. Each entry represents pending work.

## Strict validation

The JSON Schema checks the type and range of each width individually. The inspector
and `ui-spec check` also compare the two widths. For example, `tablet: 900` and
`desktop: 700` pass the individual limits but violate `tablet < desktop`.

The server rejects unknown or duplicate keys, unsupported versions, invalid page keys, unordered
breakpoints and elements missing a selector. It preserves the file and reports the error. The panel
requires version 1 for JSON imports and browser copies. Entries in `rules` and `chat` must be strings.
Values such as `no`, `on` and `10:30` remain text under YAML 1.2.

## Stable identifiers

Keys and selectors should survive changes to the HTML. For elements without an `id` or `data-ui-id`,
or when another element of the view has the same one, the inspector stores a CSS path. The path starts
at the nearest ID that leads to that element alone. When you select an existing element, the inspector
reuses its saved key even if that key differs from the ID.

After a reorder, `main > form > button:nth-of-type(2)` can match another button. In `#summary > h3`
the ID belongs to the panel. Inserting a new heading can change the first match. The inspector warns
when you select such elements. `npx ui-spec check` warns if they have rules or pending work.
Give the target its own ID and update its key and selector.

If several elements in the view match a saved selector, such as an ID that the page repeats later, the
inspector warns and outlines the first one. A selector cannot reach inside a shadow tree, so selecting something there
annotates the custom element that hosts it.

## The inspector panel

Press Alt+Shift+S or click **UI Spec**. If the panel covers a control, choose **Move left** or **Move right**
in its header. At widths up to 700 px, use **Move up** or **Move down**. The floating button moves too.
When local storage is available, the browser remembers the position for this site. Moving the panel leaves
the YAML unchanged.

1. Click the colored label over an element to open its editor in the active scope. You can also focus
   the label and press Enter or Space. The area inside the outline still responds to page interactions.
   To annotate a new element, choose **Select element** and click or tap the target. During selection
   the panel hides at widths up to 800 px or on touchscreens without a mouse. If the instructions cover
   the target, use **Move down** or **Move up** on the banner. This works with **Pick an element** too.
   You can scroll, press Enter to confirm or Esc to cancel. From the highlighted element, the up arrow goes to
   its parent, the down arrow to its first child, and the left and right arrows to its siblings. They skip hidden
   elements and also reach those that are transparent or that another layer covers. The page scrolls to the element.
   When the selection ends, what you could not scroll by hand, such as a side menu out of view, goes back.
   In **Elements**, type part of a name, key, selector or view to shorten the list, or press **Only pending**
   to see the elements with unfinished work. The outlines on the page and the exports stay complete.
2. Use **Description** for behavior, **Rules** for requirements and **Chat** for tasks. Fill only the
   fields you need. In **Devices**, add **Mobile**, **Tablet**, **Desktop**, **Touch** or **Print** for
   device-specific differences. Click × to remove a field.
   **Pick an element** lets you select an element or click its label. It inserts the selector
   in backticks at the cursor.
   Type directly in **Description** or **Devices**. **Edit** selects the existing text for replacement.
   Choose **Add rule** for each new rule or **Add** for each Chat message before saving.
   **Add & save** adds a Chat message and saves the active scope in one step.
   In **Rules** or **Chat**, choose **Edit** on a row, then **Apply** to update it in place or **Cancel**
   to keep the original.
   Each element keeps its own drafts and edits. The **Elements** list marks them as **draft**. Add or
   clear new drafts and apply or cancel edits before saving. Exports and prompts retain the previous
   contents of a row while you edit it.
3. Press **Save** or Ctrl+S to write the selected scope. If the file changed since the last read,
   the server keeps its current version and the panel retains your edit. Use **Export** before reloading.
   The **UI Spec** button shows **unsaved** and leaving the page prompts for confirmation.
4. Opening the panel without pending edits reads both files again. **Reload from repository** asks for
   confirmation before discarding edits. If you edit during a read, the panel preserves the new edit.
5. **Copy prompt for this element** copies the selected element's requests in the active scope. If the
   other scope uses the same key or selector, its rules and description supply context.
   When both elements specify a `view`, the views must match.
   **Export → Prompt for the AI** includes tasks from both scopes and omits unrelated elements.
   The prompt flags unsaved edits and browser-only copies. In annotation text, it displays a line
   break as `\n` and a literal backslash as `\\`. For example, typing the two characters `\n`
   produces `\\n` in the prompt. CSS selectors keep their own escaping.
   The YAML and JSON tabs preview the full document for the selected scope. Like the prompt, they
   calculate pending changes as **Save** would, including reverted fields and cleared overrides.
   Previewing leaves the editor and stored files unchanged. If clipboard access fails, the panel
   selects the text for manual copying.
   When a different browser copy exists, **Review browser copy** opens its JSON. **Merge** asks before
   replacing whole elements with matching keys. **Replace the spec** replaces the entire document
   in the panel. Review the result before pressing **Save**.
