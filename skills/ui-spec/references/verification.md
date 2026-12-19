# Verify UI Spec requests

Use a browser or the project's automation tools. Without access to the application,
describe how to check the result and leave the requests pending.

Open each affected view with representative test data. Start at 390, 820 and
1440 CSS pixels when using default breakpoints. For custom widths, include
both sides of each affected boundary. Test touch and print when applicable.
For a project-wide element, check more than one route.

With `ui-spec open`, check the visible panel and run `check --pending --revisions`
after saving. The extension's API is isolated from the page. If the page loads
the inspector itself, run `await UISpec.ready` and check `UISpec.error`.

Search inside the saved `view`. If it is missing, check the route and open the
right tab or dialog. Search the whole document only when `view` is omitted.
Use the element's position to interpret Chat and check related components.
Compare the result with permanent instructions from both scopes.

Run the application's tests and exercise the requested behavior. For a new
button beside an amount field, check the button's position and confirm that
clicking it updates the amount as requested. Record the views, widths and
test results before [clearing verified tasks](../SKILL.md#clear-verified-tasks).
