# AGENTS.md

> Maintainers: project status, decisions and plans are in the private `jigstore-hq` repo
> (sibling folder `../jigstore-hq`). Read its `STATUS.md` first and update it before you finish.
> Contributors without access can ignore this; everything needed to work on the code is below.

Instructions for coding agents working **on** this repo. (To **use** Jigstore from an
agent, see `docs/agent-prompt.md`.)

## What this is

Deterministic tools ("jigs") that AI agents call instead of writing output token by token.
Python 3.10+, standard library only at runtime.

## Commands

```sh
PYTHONPATH=src python -m unittest discover -s tests   # all tests, ~1 s
ruff check . && ruff format --check .                 # lint (ruff 0.17.5)
python scripts/build_examples.py                      # regenerate examples/*.svg; CI fails if stale
JIGSTORE_FUZZ_SEED=7 JIGSTORE_FUZZ_N=20000 PYTHONPATH=src python -m unittest tests.test_fuzz
```

Run all three before you finish. There is no build step.

## Layout

| Path | What |
|---|---|
| `src/jigstore/chart/render.py` | the chart jig: spec in, SVG string out. `render()` dispatches by `type` |
| `src/jigstore/chart/png.py` | optional PNG: resvg (the `[png]` extra), else cairosvg, else rsvg-convert |
| `src/jigstore/chart/dates.py` | ISO date parsing and round date ticks for time axes |
| `src/jigstore/chart/USAGE.md` | the spec format agents read. Shipped in the package |
| `src/jigstore/table/render.py` | the table jig: rows or a CSV/JSON file in, md/svg/html/csv out (`render_table`, `save_table`) |
| `examples/tables.json`, `examples/data/` | table examples and the CSV they read |
| `src/jigstore/qr/encode.py` | QR Code encoder (byte mode, versions 1 to 40, levels L/M/Q/H, mask scoring) |
| `src/jigstore/qr/render.py` | the qr jig: `text`, `url` or `wifi` in, SVG out |
| `src/jigstore/timeline/render.py` | the timeline jig: tasks with dates in, Gantt chart SVG out (uses `chart/dates.py` and `Canvas`) |
| `src/jigstore/diagram/render.py` | the diagram jig: nodes and edges in, layered auto layout, SVG or `.drawio` out (`layout()` is pure and shared by both) |
| `src/jigstore/blueprint/` | the blueprint jig. `render.py` checks the spec and writes the header; `patterns.py` has the patterns and the shared `private_bucket()` and `cmk()` helpers; `model.py` is the neutral resource model and the IAM wildcard rule; `terraform.py`, `cfn.py` and `cdk.py` are the emitters; `check.py` is the pure-Python structural checks the tests use |
| `src/jigstore/blueprint/clouds.py` | resources mode: the `bucket` and `queue` kinds, the AWS mapping onto the patterns, and the Azure and GCP model and emitters (Bicep, azurerm, google). `check_cloud` fails closed if a security default is loosened |
| `tests/golden/blueprint/` | one rendered file per pattern case and format. Refresh with `JIGSTORE_UPDATE_GOLDEN=1`, then read the diff |
| `examples/diagrams.json` | diagram examples (flowchart, architecture, pipeline) |
| `src/jigstore/ics/` | the ics jig: events in, `.ics` out, or contacts in, `.vcf` (vCard 3.0) out. Time zones come from the system tz database (`tzdata` on Windows) |
| `src/jigstore/card/render.py` | the card jig: a title and fields in, social card, certificate or report cover SVG out. Text wraps and shrinks to fit |
| `src/jigstore/barcode/` | the barcode jig: `encode.py` has Code 128, EAN-13 and UPC-A, `render.py` draws SVG with quiet zones. The decode tests need zxing-cpp and run in the `qr-decode` CI job |
| `src/jigstore/registry.py` | the jig registry: a `Jig` record per jig (`BUILTIN`), plugins from the `jigstore.jigs` entry point, `jigs()`, `get()`. The CLI, MCP server and hosted service read it |
| `src/jigstore/testing.py` | `check_jig()`, the contract test every jig passes (formats, determinism, fuzz, token budget, no network) |
| `src/jigstore/cli.py` | `jigstore list / docs / mcp`, plus one subcommand per registered jig |
| `src/jigstore/mcp.py` | stdio MCP server with one `jig` tool built from the registry. `Toolset` lets the hosted service reuse it |
| `src/jigstore/__init__.py` | `__version__`; `CATALOG` is derived from the registry for older code |
| `examples/specs.json` | one spec per example; covers every chart type |
| `tests/` | `test_chart` (examples, CLI), `test_features` (options, security), `test_table`, `test_mcp`, `test_fuzz` (charts and tables), `test_registry` (contract kit, plugins), `test_improvements` (0.3 chart and table options), `test_timeline`, `test_diagram` (layout never overlaps nodes or groups, `.drawio` is valid and plain text), `test_blueprint` (security properties on the model, structural checks, golden files, injection fuzz), `test_qr` (decodes with zxing-cpp when installed, as in the `qr-decode` CI job) |

## Rules that tests enforce

- **Deterministic.** Same spec, same bytes. No randomness, time or environment in output.
- **No runtime dependencies.** Optional extras only (`[png]`).
- **Token budgets.** Each `USAGE.md` stays under 300 tokens (~1,200 characters). The whole
  MCP tool list stays under 150 tokens (`test_tool_schema_is_small`): add jigs to the
  `jig` tool's enum, never as new tools. Every example SVG stays under 8 KB.
- **Files.** Only the CLI and the local MCP server may read files (`from`), always
  through a `base_dir` and never outside it. Library calls default to refusing `from`, which
  is what the hosted service relies on.
- **Every bad spec raises `SpecError`** with one line that says how to fix it. Any other
  exception is a bug; the fuzz test checks this.
- **Untrusted input.** Escape all text with `escape()`. Never put a spec value into an
  SVG attribute unless it is a number formatted with `n()` or passed through `color()`
  or a similar strict check. Cap list sizes and string lengths (`MAX_POINTS`, `MAX_TEXT`).
- **Unknown options are errors** with a "did you mean". A new option must be added to
  `OPTIONS` in `chart/render.py` (or `TABLE_OPTIONS` / `COLUMN_OPTIONS` for tables).
- **Every chart type has an example** in `examples/specs.json` (`test_every_type_covered`).

## Adding a blueprint pattern

1. Write `def _mypattern(name, params) -> Plan` in `blueprint/patterns.py` from neutral resources
   (`bucket`, `queue`, `table`, ...). Reuse `private_bucket()` and `cmk()`. Add a `Pattern(...)` with a
   `P(...)` rule for every param: a regex or enum for text, bounds for numbers.
2. A new resource kind needs an entry in `terraform.py`, `cfn.py` and `cdk.py`, and in `check.py`. The CDK text is not compiled in tests: `node --experimental-strip-types --check` on a golden `.ts` file checks the syntax, and `check_cdk` checks the structure.
3. Add a case to `CASES` in `tests/test_blueprint.py`, refresh the golden files, and read them.
4. No `Action: *`, no `Resource: *` (a KMS key policy and `ecr:GetAuthorizationToken` are the two exceptions, see `star_allowed` in `model.py`), and every bucket and queue needs
   a TLS-only policy. `check_plan` enforces this on every render.
5. Add the pattern name to `USAGE.md` (names only, keep it under 1,200 characters), the README table
   and `CHANGELOG.md`. A pattern that costs money sets `Plan.cost` to `paid`; the header, the MCP reply and
   the CLI then say `COST: paid`. Keep the `{}` listing small: it shows names and required params only.
6. In CDK, name no resource like an import alias (`logs`, `iam`, `s3`...): the variable would shadow it.
   Kinds that CloudFormation has a resource for can reuse its properties through `L1` in `cdk.py`.

### Resources mode and new clouds

`{"resources": [...]}` is the second way into the blueprint jig. Only `bucket` and `queue` exist outside AWS
(`KINDS` in `clouds.py`); a new kind needs an AWS pattern plus a model and emitter for each cloud, or it
stays refused. Required cloud inputs (resource group, location, project) are never defaulted. The target
decides what `tf` means. Keep the per-cloud matrix in the README current, and add every new target to `TARGETS`,
the golden cases in `tests/test_blueprint_resources.py` and the CI validators.

## Adding a chart type

1. Write `def mytype(c, s)` in `render.py`. Use `cat_series(s)` to read data, `c.header()`,
   `c.place_legend()`, and `Plot` for axes. Read numeric options with `opt_num()`.
2. Add it to `TYPES` and to the dispatch in `render()`.
3. Add an example to `examples/specs.json`, tests to `tests/test_features.py`, and fuzz
   coverage if it reads new keys (`tests/test_fuzz.py`).
4. Update `USAGE.md`, `docs/agent-prompt.md` and `CHANGELOG.md`. Check the token budgets still pass.
5. Run `python scripts/build_examples.py` and look at the new SVG.

## Adding a new jig

1. Create `src/jigstore/<name>/` with `render.py`, `USAGE.md` and `__init__.py` (the table
   jig is the model to copy). `render(spec, fmt, base_dir) -> str` returns SVG or text.
2. Add one `Jig(...)` entry to `BUILTIN` in `registry.py`: name, summary, `render`,
   `formats`, `default` and a small `example`. That is the only wiring: the CLI subcommand,
   the MCP `jig` enum and the hosted `/v1/<name>` endpoint come from the registry. PNG comes
   free when `formats` includes `"svg"`.
3. Add examples in `scripts/build_examples.py`, tests, and fuzz coverage. `test_registry`
   runs `check_jig()` on every built-in jig.
4. Update `README.md`, `CHANGELOG.md`, the prompt (`src/jigstore/PROMPT.md`, copied into `docs/agent-prompt.md`
   and `SKILL.md`) and add a "when to use it" line to `WHEN` in `src/jigstore/mcp.py`.

Read `CONTRIBUTING.md` first: new jigs need an issue agreeing on the spec format.

## Conventions

- Short, imperative commit messages; one logical change per PR; add a `CHANGELOG.md` line.
- `main` is protected. Work on a branch and open a PR; don't push to `main`.
- Commits by agents should still be reviewed by a person before merge.
