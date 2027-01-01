# Contributing to UI Spec

Use the repository root as the working directory. Node and [pnpm](https://pnpm.io/) 12
exercise the module and launcher, and `package.json` pins the version of pnpm. Use
Python 3.11+ for the tests and a virtual environment for the test dependencies.

```sh
pnpm install --frozen-lockfile --ignore-scripts
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
pnpm test
pnpm run check
pnpm run lint
python -IB -m unittest discover -s tests -v
python -IB tests/browser.py -v
python -IB tests/open_browser.py -v
```

The Python checks use temporary copies. The browser suite opens local servers on
available ports and exercises the bundled demo at mobile, tablet and desktop widths.

## Code style

`pnpm run lint` runs the static checks and fails on an error or a warning.
`pnpm run format` rewrites the files in the style of the project.

| Language | Linter and formatter | Configuration |
| --- | --- | --- |
| Python | [Ruff](https://docs.astral.sh/ruff/) | `ruff.toml` |
| JavaScript, TypeScript, JSON, CSS, HTML and YAML | [Biome](https://biomejs.dev/) | `biome.jsonc` |
| Markdown | [rumdl](https://rumdl.dev/) | `.rumdl.toml` |
| Shell, with the OpenRC script | [ShellCheck](https://www.shellcheck.net/) and [shfmt](https://github.com/mvdan/sh) | `.editorconfig` |
| GitHub Actions workflows | [actionlint](https://github.com/rhysd/actionlint) and [zizmor](https://docs.zizmor.sh/) | None |

A line holds up to 120 columns. Python uses four spaces and double quotes. JavaScript
uses two spaces, single quotes, semicolons and no trailing commas. `.editorconfig` gives
an editor the same basics.

Biome and Ruff can repair part of what they report: run `pnpm exec biome check --write .` and
`ruff check --fix .`. Silence a finding only on its own line and with the reason.

`pnpm run lint` also checks types. [mypy](https://mypy-lang.org/) reads the helper and `scripts/` as
Python 3.10 in strict mode, with the settings in `mypy.ini`, so every function there declares its
types. TypeScript compiles `tests/types.ts`, which uses the published declarations through the
package name, with the settings in `tsconfig.json`. With those in `tsconfig.browser.json` it also
reads the inspector, the extension bridge and `src/index.js`, whose JSDoc types come from the same
declarations. Every parameter there needs a type, and the internal structures of the inspector, such as `Item` and
`Doc`, are the `@typedef` blocks at the start of its model section. Neither reads the launcher, the
demo scripts or the other tests.

`package.json` pins Biome and TypeScript. `requirements-dev.txt` pins the other tools, so run
the checks inside the virtual environment. Dependabot proposes the updates of both and of the
actions in the workflows once a week.

The specifications in `ui-spec/` stay as they are written. The helper lays them out, and
`pnpm run check` validates them. Biome 2.6 breaks the front matter of `SKILL.md`, so rumdl
formats Markdown.

## Try the demo

Run `pnpm run demo` for the interactive checkout with browser storage. Open the printed URL,
select **Pay now**, and use **Chat → Add & save**. The first screenshot in the README
shows the saved request at 1100 × 766. The second shows **Export → YAML**.

For the development server and file examples, use two terminals.
Run `pnpm run serve` and
`python -I -m http.server 8765 --bind 127.0.0.1 --directory demo`.
Visit [the development tag example](http://127.0.0.1:8765/with-script.html)
or [the bookmarklet example](http://127.0.0.1:8765/). The demo includes a
strict CSP example and a [tabbed view](http://127.0.0.1:8765/tabs.html).
Saving in this setup edits the examples
under `ui-spec/`. Use a temporary copy with `pnpm run serve --dir PATH` to
keep the originals unchanged.

## Distribution

The Python helper and browser scripts live in `skills/ui-spec/scripts/`.
The ESM entry loads the same script in the browser.
The Node launcher handles `demo` and `version` itself. For the other commands it passes
arguments to Python without a shell and retains the caller's working directory. There is no build step.

Edit shared format constants, default breakpoints and prompt instructions in
`ui-spec.py`. Run `python -IB scripts/sync-overlay.py` to update the offline copy
in the inspector. `pnpm run lint` fails while that copy is out of date. The browser tests
compare saved prompts with CLI output.

The helper and the inspector each implement the file names, the stable selectors and the validation of
documents. Add the edge cases of any change there to `tests/parity.json`. The Python tests and the browser
suite both check every case in that file.

Before you change a function that several places share, or make a validator stricter, look for every place that uses
it and every way that data reaches it, and test those too. The browser suite has one test for each of these rules:

- `test_arrows_keep_their_rules_in_every_layout` walks a page with the arrow keys and compares them with the pointer.
  Add to `LAYOUTS` any layout that one of them handles wrong.
- `test_every_way_in_repairs_or_rejects_half_of_a_surrogate_pair` sends the same text through every way in. Add any
  new one to its table.

When the same code needs a second correction, stop before the next one. Write down the rule that it has to meet and
a test for that rule, not only for the case that failed.

Keep the [format](skills/ui-spec/references/format.md), schema, TypeScript declarations
and validators consistent. `ui-spec version`, `ui-spec.py version` and `UISpec.version` in the
inspector must agree with `package.json`. YAML files and JSON imports require the integer `version: 1`.

Run `pnpm pack --dry-run` to review the file list. Run `pnpm pack` to test an archive
from a clean application. Check the browser module, CLI, standalone prompt and bundled skill.
Use synthetic examples. Leave credentials, real projects and machine configuration
out of the release.

## Plugins and site

Both Git marketplaces install the `skills/` folder. This keeps the project’s development
dependencies outside the plugin. The release ZIP uses the conventional `skills/ui-spec/`
layout for uploads. Both paths use the same skill files.

```sh
claude plugin validate .claude-plugin/marketplace.json --strict
claude plugin validate ./skills --profile directory --strict
python3 -IB scripts/pack_plugin.py
```

Extract the ZIP into an empty folder and run the directory validation there too.
For the Claude directory, select **Plugin bundle**, repository `inode64/ui-spec`, path
`skills` and branch `main`. For OpenAI, upload the release ZIP as **Skills only**.
Review the listing, data disclosures and required checks in each portal before submission.
The first plugin ZIP was built after the original npm tag. The tag itself has no plugin manifests.

The Pages workflow publishes the site on pushes to main. Preview under a project path
with `sh scripts/build_pages.sh /tmp/site/ui-spec` and serve the parent directory locally.
The site uses the same checkout and inspector as the npm demo.

## Release process

CI checks branch pushes, pull requests and release tags. A second job runs the Node tests on
Node.js 22 and Python 3.10, the oldest versions that the package supports. A third job runs the Node
and Python tests on macOS, without a browser. The release workflow only publishes for the public
`inode64/ui-spec` repository. Branch pushes run tests. Only main also deploys the site.
Protect the `release` environment and restrict who can push release tags.

1. Update the version in the package, both plugin manifests and `PACKAGE_VERSION` in `ui-spec.py`.
   Run `python -IB scripts/sync-overlay.py` to update the inspector. Check the changelog and run the checks above.
   Review `pnpm pack --dry-run` and the author email on the release commit.
2. Push a stable tag matching the package version, such as `v1.0.0`, on the reviewed
   public commit. Once CI passes, the workflow attaches the npm archive and plugin ZIP to a GitHub Release.
3. For the first release, leave the `NPM_TRUSTED_PUBLISHING` variable unset.
   Download the archive, verify its contents and publish it from an authorized npm
   account using `pnpm publish ./inode64-ui-spec-1.0.0.tgz --access public`.
4. Configure [npm trusted publishing](https://docs.npmjs.com/trusted-publishers/)
   for GitHub Actions, owner `inode64`, repository `ui-spec`, workflow `release.yml`,
   environment `release`. Allow direct publishing. Set the GitHub repository
   variable `NPM_TRUSTED_PUBLISHING` to `true`. Subsequent stable tags publish the
   same archive to npm with provenance and attach it to the GitHub Release.

## Further reading

- [Loading the inspector](docs/integration.md)
- [File format and editing](docs/format.md)
- [Server API and checks](docs/server.md)
- [Working with an AI assistant](docs/agent-workflow.md)
- [Testing and verification](docs/verification.md)
