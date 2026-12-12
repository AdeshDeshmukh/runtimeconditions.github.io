# Runtime Conditions Guide Site

Runtime Conditions is currently seeking adoption by an established parent
project. The repositories in this organization are split for hands-on usability,
review, demos, and implementation feedback. They are not intended to present
Runtime Conditions as a standalone foundation or competing project.

Start here: https://runtimeconditions.io/

## Purpose

This repository contains the static public guide for Runtime Conditions. It is
intended to publish at:

```text
https://runtimeconditions.io/
```

The current site is plain HTML, CSS, and JavaScript copied from the original
monorepo `site/` directory.

## Local Preview

Open `index.html` directly in a browser, or serve this directory with any static
file server.

## Playground browser test

From the repository root, with Python 3, Node.js 20 or newer, and network access
to the hosted profilers, PyPI and the Go module proxy:

```sh
npm ci --prefix tooling/playground
npm exec --prefix tooling/playground -- playwright install chromium --only-shell
npm test --prefix tooling/playground
```

The test serves the site on localhost, interrupts a binding wheel download,
and checks that retrying generates the expected YAML on the same page. It also\nchecks Go generation and switching between languages.

## Pull Request Previews

Maintainers can comment `/preview` on a pull request to get a temporary public
link to the site as that pull request would publish it. The link stays up for 30
minutes, or for a chosen time with `/preview 60` (up to 120 minutes), and then
closes. Only people with write access to this repository can start a preview.

## WebAssembly Profilers

`https://runtimeconditions.io/wasm/` serves the WebAssembly release builds of
the Runtime Conditions profilers, so pages on this site, or on any other, can
load them. It holds nothing else: no page of its own, only release files.
GitHub Pages serves them with `Access-Control-Allow-Origin: *`.

Only the five newest stable releases of each profiler are served, because GitHub
Pages caps a published site at 1 GB; older releases remain on GitHub Releases.

`https://runtimeconditions.io/maven/` mirrors the generated Java binding packages
from Maven Central, which sends no CORS headers, for the Java profiler's
WebAssembly build; it keeps each package's ten newest releases.

## Related Repositories

- `runtimeconditions/spec` - specification drafts, whitepaper, and guides.
- `runtimeconditions/extensions` - first-party extension definitions.
- `runtimeconditions/rc-demos` - runnable end-to-end demos.
