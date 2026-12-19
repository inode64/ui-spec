# UI Spec v1

Every document requires `version: 1` as an integer.
The file `ui-spec/@global.yaml` applies to the whole project. Reserve
`@global` for this file. Read the route from the page file's `page` field.
Routes start with `/`, contain no control characters and fit in 200 UTF-8 bytes.
The root route maps to `index.yaml`.
Other names drop leading and trailing slashes and replace runs outside
`[A-Za-z0-9_-]` with an underscore. Check the original page field to detect
collisions. A route may be normalized to include `:id`.

```yaml
version: 1
page: /checkout
elements:
  pay:
    selector: '#pay'
    view: '#payment'
    description: Confirm the order
    devices:
      mobile: Full width
    rules:
      - Keep the payment button disabled until an amount is entered.
    before:
      devices:
        mobile: Align right
    chat:
      - Add a loading state during payment
```

Only the selector is mandatory for each element. A stable key can differ
from its selector. Reuse the saved key when editing that element.
The optional `view` identifies the containing tab or dialog.
A label is a human-readable name. Descriptions apply to all devices unless
overridden for mobile, tablet, desktop, touch or print.

The optional `breakpoints` object has two integer fields in CSS pixels.
Widths must be safe JavaScript integers with `0 < tablet < desktop`.
Use the first pair defined on the element, its document or `@global.yaml`.
Shared elements never inherit page widths. Without YAML settings, the CLI
uses 768 and 1024 px. Only the browser can override these defaults with
`UISpecConfig.breakpoints`. Mobile covers widths below tablet.
The schema checks each width independently. The inspector and `ui-spec check`
also verify that the desktop minimum exceeds the tablet minimum.

Write permanent `rules` and pending `chat` messages in natural language.
For each action, use the selected element as the starting point in the UI.
Keep the rules when clearing completed Chat messages.

The editor records only the original values of changed fields under `before`.
The corresponding fields on the element give the current targets. Devices
nest under `before.devices` and `before.breakpoints` holds both original
widths as integers. A null original means there was no previous value.
When the current field is absent, its override has been removed.

Repeated saves preserve the first value. Returning to it cancels that edit.
Prose comparisons ignore capitalization and redundant whitespace. CSS IDs,
including Unicode and escaped characters, and text inside backticks are
compared literally. YAML and JSON exports preview these changes before saving.

The [JSON Schema](schema.json) describes the canonical document. Use
`ui-spec check` for file names and numeric limits.
Direct file edits do not create pending requests automatically.
