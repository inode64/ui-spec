# UI Spec

Point to a button, field or other element in a browser and describe what should change.
UI Spec keeps the selector, page, instructions and responsive rules together.
[Try the demo](https://inode64.github.io/ui-spec/demo/) with a sample checkout.
Choose **Select element**, click **Pay now**, then add a request in **Chat**.
Use **Export** to copy the prompt or YAML.

## Use the plugin

In Claude Code, run `/plugin install ui-spec --marketplace inode64/ui-spec`.
For Codex, run these commands in a terminal.

```sh
codex plugin marketplace add inode64/ui-spec
codex plugin add ui-spec@inode64
```

Ask “List the pending UI Spec requests and their selectors without changing any files.”
Then choose which requests to implement. The skill checks the affected views and leaves
unverified changes pending. In a chat without project access, paste the exported prompt
and relevant code to get a suggested patch and verification steps.

## Local tools and data

The optional bundled Python helper needs Python 3.10+ and PyYAML 6. It reads YAML
from your project and can clear completed tasks after verification. The local inspector
uses JavaScript and browser storage. In file mode it exchanges annotations with a
loopback server. Opening a trusted site in a temporary profile needs Chromium or
Chrome for Testing. The browser contacts the site and actions there are live.

The skill can also use an installed UI Spec CLI. Its optional uv mode can download
Python and PyYAML. Saving annotations does not contact a model. Review the content
before sharing it with an assistant. Keep secrets and personal data out of examples.

[Documentation](https://github.com/inode64/ui-spec) · [Privacy](https://inode64.github.io/ui-spec/privacy.html) · [Support](https://github.com/inode64/ui-spec/issues) · [MIT license](https://github.com/inode64/ui-spec/blob/main/LICENSE)
