# Working with any AI assistant

Choose a [workflow](../README.md#use-ui-spec-with-any-ai-assistant) based on the access
your assistant has. These examples use the checkout page from the README and the bundled demo.

## Request a patch in a text chat

Select `#amount` on checkout, enter the request in **Chat**, choose **Add** and use **Copy prompt for this element**.
Review the prompt before sharing it. Include the relevant component and styles if available.
You can add a request like this one.

> Show me the patch for the recalculation button. Tell me how to check the button's
> position on a phone and verify the amount after clicking it.

The assistant can use the description and rules marked `context only` from the other
scope. Only the selected element's tasks appear as checkboxes. With a browser copy
or unsaved changes, [close verified tasks in the inspector](format.md#pending-changes).

## Apply changes from project files

For saved work, give the assistant the [page file](format.md#file-names) and the scope
of the request. In the [checkout example](../examples/pending/checkout.yaml), the mobile
layout and the request to add a button can be handled independently.

> Read `ui-spec/checkout.yaml` and `ui-spec/@global.yaml` if present. Apply only the
> pending mobile layout edit for `#amount`. Keep the amount at two decimal places.
> Leave the Chat request open. Tell me which widths you checked.

For all shared and current page tasks, use **Export → Prompt for the AI**. To work
across the whole repository, [list saved tasks](server.md#check) or ask the assistant
to inspect `before` and `chat` in `ui-spec/*.yaml`.

## Close one verified field

To try the workflow from the UI Spec repository, use a temporary copy. The demo
under `ui-spec/` stays free of sample tasks.

```sh
specs=$(mktemp -d)
cp examples/pending/checkout.yaml "$specs/"
node src/cli.js check --dir "$specs" --pending --revisions
```

Copy the SHA-256 printed after `--revision` for `/checkout` into `REVISION` before
starting work. The listing shows a Chat message and the change
`devices.mobile "Align right" → "Full width"`. In an application, check that
`#amount` fills the mobile row and still shows two decimals. Once verified, preview
the selection and close just that field.

```sh
node src/cli.js clean --dir "$specs" --page /checkout --element amount \
  --revision "$REVISION" --field devices.mobile --dry-run
node src/cli.js clean --dir "$specs" --page /checkout --element amount \
  --revision "$REVISION" --field devices.mobile
node src/cli.js check --dir "$specs" --pending --revisions
```

Only Chat message 1 should remain pending. The mobile value and rule stay in the
file. If the revision has changed, review the new file before retrying.
For an application with the npm package installed, replace `node src/cli.js` with
`npx --no-install ui-spec` and omit `--dir "$specs"` to use the project's `ui-spec/`.

## Locate a control in the development demo

From the UI Spec checkout, start [both development servers](../CONTRIBUTING.md#try-the-demo).
The standalone `ui-spec demo` serves only the checkout. Use a temporary copy of `ui-spec/`
if you plan to save changes to the development examples.

1. Open <http://127.0.0.1:8765/tabs.html> and select **Payment**. For `#pay`, search the templates with
   `rg -n -F -- 'pay' demo`. Follow the CSS classes and JavaScript handlers to the tests.
2. [Check the selector](verification.md#locate-an-element) in the original DOM. For a
   positional selector such as `#summary > div:nth-of-type(4)`, count only the panel's
   direct `div` children. Use [stable IDs](format.md#stable-identifiers) when moving controls.
3. [Verify the result](verification.md) on the affected views. For saved files, follow the
   [skill's cleanup example](../skills/ui-spec/SKILL.md#clear-verified-tasks) to close just
   the verified fields or messages. The [CLI reference](server.md#clean) lists all options.
