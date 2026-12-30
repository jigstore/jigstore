# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.7.0] - 2026-12-30

Stable release. blueprint is out of beta, and three jigs are new.

### Added

- `ics` jig: calendar files (`.ics`) from events, and contact cards (`.vcf`, vCard 3.0). A duration in minutes is
  elapsed time, so an 8 hour event across a clock change ends at the right time. Each time zone gets its own
  definition block, long lines fold at 75 bytes, text is escaped, and every event gets a stable id. Supports all
  day events, repeats, skipped dates and reminders. Time zone data comes from the system. On Windows, install
  `tzdata` with `pip install "jigstore[ics]"`.
- `card` jig: social cards, OG images (1200x630), square, story, X and LinkedIn sizes, A4 certificates and report
  covers, as SVG or PNG. Long text wraps and shrinks to fit, and text that cannot fit gives an error instead of
  running off the image.
- `barcode` jig: Code 128, EAN-13 and UPC-A as SVG or PNG. It adds or checks the check digit, picks the shortest
  Code 128 encoding and reports characters a code cannot hold. The tables were checked against the GS1 General
  Specifications, and CI decodes the output with an independent reader (zxing-cpp).
- `ics` extra: `pip install "jigstore[ics]"` adds `tzdata`.

### Changed

- blueprint is no longer in beta, and the `--pre` install notes are gone. A plain `pip install jigstore` now
  installs it. Review its output before you deploy. Feedback is still welcome through the feedback form.
- The `qr-decode` CI job also runs the barcode decode tests, and the Windows test job installs `tzdata`.

### Checked

- blueprint output was checked with real tools, offline, on 18 December 2026. All 26 CDK examples pass
  `tsc --noEmit` (TypeScript 5.9.3) and synthesize with aws-cdk-lib 2.200.0 and 2.279.0. The AWS and Google Cloud
  Terraform examples pass `plan` with OpenTofu 1.13.12 (AWS provider 5.100.0 and 6.75.0, Google provider 6.50.0).
  The Azure Terraform examples pass `validate` only. The Bicep examples build with Bicep CLI 0.50.24. No output
  changed.

## [0.6.0b1] - 2026-12-18

Pre-release. Install with `pip install --pre jigstore`. A plain `pip install jigstore` still gets 0.5.0.

### Added

- **blueprint is in beta.** Its output is checked by reading the text only (Terraform validate, CloudFormation lint,
  Bicep build, a Node syntax check). It has not been deployed, planned or compiled with `tsc` or `cdk synth`.
  Treat it as a starting point and review it before you deploy.

- blueprint resources mode: `{"resources":[{"kind":"bucket|queue","name":...}],"target":...}` writes a
  bucket and queue for AWS (same defaults as the patterns), Azure (`azure-bicep` `.bicep`,
  `azure-terraform`) and Google Cloud (`gcp-terraform`). Resource group, location and project are
  required params. Other kinds and a CDK target for Azure or Google Cloud are refused. `{"resources":[]}`
  shows the params. CI runs `az bicep build` and `terraform validate` on the new examples.
- **blueprint jig** (`jigstore blueprint`): a pattern name and a few params in, Terraform (`.tf`),
  CloudFormation (`.yaml`, `.json`) or AWS CDK (`.ts`) out. Patterns: `private-bucket`, `static-site`,
  `sqs-with-dlq`, `dynamodb-table`, `sns-sqs-fanout`, `lambda-http-api`, `budget-alarm` and
  `github-oidc-deploy-role`. Secure defaults are listed in a header on every file, with a spec hash and a
  cost flag. `{}` as the spec lists the patterns.
- blueprint CDK output (`"target":"aws-cdk"`, `-o lib/orders-stack.ts`): one Stack class for aws-cdk-lib 2,
  version 2.200.0 or newer. Security settings are written out in the file. The text is not compiled by
  jigstore: run `tsc` or `cdk synth` before you deploy.
- `github-oidc-deploy-role` needs `repo`, `branch`, a list of `actions` and a list of `resources`. It
  trusts one repository and branch only and refuses `*` as an action or a resource.
- Registry: `Jig` has four optional fields for jigs whose text output is code: `file_first` (write a file
  instead of replying with the text), `format_for`, `brief` and `listing`. Other jigs are unchanged.
- The MCP reply for a code jig is the file path plus three lines (what, cost, what to review).
- blueprint patterns `vpc-private-subnets`, `rds-postgres`, `ecs-fargate-service` and `cloudtrail-baseline`
  (12 in total), in Terraform, CloudFormation and CDK. `vpc-private-subnets` has no NAT gateway unless
  `nat_gateway` is true. `rds-postgres` keeps the master password in Secrets Manager. `ecs-fargate-service`
  has no public IP unless asked. `cloudtrail-baseline` writes the log bucket policy with `aws:SourceArn`.
- A `paid` blueprint says `COST: paid` with its drivers in the file header, in the MCP reply and on stderr
  of the CLI. The `ecr:GetAuthorizationToken` action may use `Resource *`, the one allowed wildcard besides
  KMS key policies.
- CI checks the syntax of every CDK golden file with `node --experimental-strip-types --check`.

### Changed

- `{}` lists pattern names and required params only; `{"pattern": "<name>"}` lists that pattern's params.
  `USAGE.md` stays under its budget.
- The `github-oidc-deploy-role` review line says `create_provider: true` fails if the account already has
  the GitHub provider. The docs say only the `aws` partition is supported.

### Added earlier in this release

- The agent prompt and skill mention blueprint. The tool description is a little shorter, so the schema
  stays under its 150 token budget.

## [0.5.0] - 2026-12-14

### Added

- `jigstore prompt` prints the agent prompt for the installed version. `docs/agent-prompt.md`
  contains the same text, and a test keeps them equal.
- `jigstore skill -o <folder>` installs an Agent Skill (`<folder>/jigstore/SKILL.md`) that
  loads only when a chart, table or diagram is requested. The skill ships in the package.
- The MCP server's `instructions` now list each jig with when to use it. The tool schema is
  unchanged and still under 150 tokens.
- README: "Set it up from your agent" and a "Hosted API: coming soon" note.

## [0.4.0] - 2026-12-13

### Added

- **diagram jig** (`jigstore diagram`): nodes and edges in, a flowchart or boxes-and-arrows
  architecture diagram out, with automatic layered layout (cycles included). Edges as
  `"A -> B -> C"`, `["A", "B", "label"]` or `{"from", "to", "label", "dashed"}`; shapes
  `box round pill diamond circle db`; `groups` draw labelled boxes; `direction` `down` or
  `right`. Output: SVG, PNG or `.drawio`, a draw.io file with the same layout so a person
  can edit the result (labels are plain text, never HTML).
- README: "Where it fits", with examples of where each jig's output goes (Slack, email,
  PDF, CI).

## [0.3.0] - 2026-11-30

### Added

- **timeline jig** (`jigstore timeline`): tasks with `start` and `end` (or a `date` for a
  milestone) in, a Gantt chart or roadmap as SVG or PNG out. Groups, `progress`, `owner`,
  `today` and `markers`; reads `"from": "plan.csv"`.
- **qr jig** (`jigstore qr`): `"url"`, `"text"` or `"wifi"` in, a scannable QR code as SVG or
  PNG out. Pure Python encoder for all 40 versions and levels L, M, Q and H; options `ec`,
  `size`, `margin`, `color`, `bg`, `label`. A new `qr-decode` CI job decodes a code of every
  version and level with zxing-cpp.
- Jig registry (`jigstore.registry`). Each jig is one `Jig` record, and the CLI, the MCP
  `jig` tool and the hosted service are built from it, so a new jig needs no other wiring.
- Plugins: other packages can add jigs through the `jigstore.jigs` entry point. They show up
  in `jigstore list` (marked "plugin"), the CLI and the local MCP server. A plugin can't
  replace a built-in jig.
- `jigstore.testing.check_jig()`, the contract test every jig passes: every format renders,
  output is deterministic, junk input only ever raises `SpecError`, `USAGE.md` fits the token
  budget, and nothing opens a network connection.
- Charts read data from a file: `"from": "sales.csv"` with `"x"` and `"y"` column names
  (CLI and local MCP server only, inside the working folder).
- Time axes: ISO dates in `x` space line and area points by time, with ticks on round dates
  (days, weeks, months, years). Bar charts show `2026-01` as `Jan 2026`. `"xtype": "category"`
  turns this off.
- Second y axis: `"y2": "Margin"` draws that series as a line against a right axis, on bar
  and line charts, with `y2prefix`, `y2suffix` and `y2label`.
- Log scale: `"scale": "log"` for bar, line and scatter charts.
- `"numbers": "indian"` for charts and tables: lakh and crore units (`₹12.4L`, `₹1.2Cr`) and
  12,34,567 grouping.
- Tables: `"group": "Region"` adds subtotal rows; column `rules` color cells by value;
  column `"wrap": true` wraps long text in SVG and PNG.
- Examples: `bar-combo`, `line-dates`, `line-log`.

### Changed

- Unknown options are now errors, with a "did you mean" for near misses, so a typo is
  reported instead of silently ignored. Keys starting with `_` or `$` are still allowed.
- `pip install "jigstore[png]"` now installs resvg, a self-contained wheel with no system
  libraries. cairosvg and rsvg-convert are still used when resvg isn't installed.
- Unknown chart types and missing columns suggest the closest match.

### Fixed

- A `"data"` list mixing pairs and other values, a non-list `"x"` and a non-list table
  `"columns"` raised Python errors instead of `SpecError` (found by the new fuzz keys).

## [0.2.1] - 2026-11-30

### Fixed

- Images and links in the README now work on PyPI (they were relative to the repo).

### Added

- `server.json` for the official MCP registry, listed as `io.github.jigstore/jigstore`. Each
  release now updates the registry after PyPI, using GitHub OIDC (no token).
- Classifiers for Python 3.10 to 3.14, and Source and Documentation links.

### Changed

- License metadata uses the SPDX expression `MIT` (needs setuptools 77 or later to build).

## [0.2.0] - 2026-11-30

First release on PyPI: `pip install jigstore`.

### Added

- **Table jig** (`jigstore table`): rows or a CSV/JSON file (`"from"`) to Markdown (default),
  SVG, PNG, HTML or CSV. Column formats money, percent (whole numbers), number, date, bar,
  sparkline; sign and scale coloring; totals; sort; highlight; image row limit 25 by default.
  CSV output neutralises spreadsheet formulas.
- The MCP server exposes a single `jig` tool (`{"jig": "chart" | "table", "spec": ...}`) so the
  per-turn schema stays the same size as the catalog grows. The old `chart` tool name still works.
- Benchmarks now include time: about 0.5 s with a spec instead of 5 to 30 s writing the output.

- Chart types: `waterfall` (with a closing `total`), `funnel`, `heatmap` and `sparkline`.
- Chart options: `highlight`, `refs` (reference lines), `stack: "percent"`,
  `curve: "smooth" | "step"`, `ymin`/`ymax`, `decimals`, `legend: top|bottom|none`,
  `grid`, `palette` (`colorblind`, `mono`, `warm`, `cool`) and `font`.
- Fuzz test for the renderer, plus a CI job that runs a longer fuzz with a new seed.
- `security` workflow: dependency review on PRs, zizmor workflow lint and fuzzing.
- Signed build provenance on releases.
- `AGENTS.md` for coding agents working on the repo; the usage prompt moved to
  `docs/agent-prompt.md`.

### Fixed

- Colors, background and font are validated before they reach SVG attributes. Before,
  a crafted color could inject markup into the SVG.
- Infinite and huge numbers, and wrongly typed options (`w`, `h`, `bins`, `hole`,
  `max_slices`), now raise `SpecError` instead of crashing.
- Very long labels no longer slow rendering down (truncation was quadratic).
- Values with a scaled suffix (`"suffix": "K"`) no longer show as "1.24KK".
- Scatter: negative bubble sizes and `null` coordinates raise `SpecError`.

### Earlier unreleased work

- MCP server (`jigstore mcp`) over stdio with no dependencies. Supports the
  2026-07-28 stateless protocol and the legacy `initialize` handshake (2024-11-05 to 2025-11-25).
- Project files: contributing guide, code of conduct, security policy, issue and PR templates.
- CI on Linux, macOS and Windows, lint with ruff, package build check, CodeQL, OpenSSF
  Scorecard, Dependabot, and a tag-driven release workflow.

### Changed

- Releases publish to PyPI with Trusted Publishing (no API token), after a GitHub release
  with signed build provenance.
- The release workflow uses the `gh` CLI instead of a third-party release action.
- Renamed the project from agent-tools to Jigstore: package and import name `jigstore`,
  CLI `jigstore`, MCP output folder variable `JIGSTORE_OUT_DIR`.
- Minimum Python is 3.10.

## [0.1.0] - 2026-11-17

### Added

- Chart builder: bar, hbar, line, area, scatter, pie, donut and histogram from a JSON spec
  to SVG or PNG, with a CLI and a Python API.

[Unreleased]: https://github.com/jigstore/jigstore/compare/v0.6.0b1...HEAD
[0.6.0b1]: https://github.com/jigstore/jigstore/compare/v0.5.0...v0.6.0b1
[0.4.0]: https://github.com/jigstore/jigstore/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/jigstore/jigstore/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/jigstore/jigstore/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/jigstore/jigstore/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/jigstore/jigstore/releases/tag/v0.1.0
