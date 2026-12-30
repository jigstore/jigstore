<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jigstore/jigstore/main/docs/brand/wordmark-on-dark.svg">
    <img alt="jigstore" src="https://raw.githubusercontent.com/jigstore/jigstore/main/docs/brand/wordmark-on-light.svg" height="56">
  </picture>
</p>

<!-- mcp-name: io.github.jigstore/jigstore -->

[![ci](https://github.com/jigstore/jigstore/actions/workflows/ci.yml/badge.svg)](https://github.com/jigstore/jigstore/actions/workflows/ci.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/jigstore/jigstore/blob/main/LICENSE)

> **New in 0.7.0:** the blueprint jig is out of beta, and three jigs join the catalog: `ics` for calendar and contact files, `card` for social cards and certificates, and `barcode` for Code 128, EAN-13 and UPC-A. Tell us how they work for you in [Discussions](https://github.com/jigstore/jigstore/discussions).

Tools your AI agent calls instead of writing the output. The agent sends a short JSON spec and gets back a finished chart, table, QR code, timeline, diagram, card, barcode or calendar file as SVG, PNG or a file people can open. The same spec gives the same file every time, and a render takes under 1 ms. On diagrams the spec used 89 to 92% fewer tokens than hand-written SVG.

```sh
pip install jigstore
jigstore chart '{"type":"bar","data":{"North":12,"South":9}}' -o sales.png
```

![bar](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/bar.svg)

PNG output needs `pip install "jigstore[png]"`. More install options are under [Install](#install).

## What is a jig

In a workshop, a jig lets you repeat a precise job every time without redoing the setup. Jigstore does the same for agents: instead of having a model generate an SVG, a chart script or a document token by token, the agent writes a short spec and a deterministic tool does the rest.

Each tool is a jig in this catalog.

| jig | what it does |
|---|---|
| [`chart`](https://github.com/jigstore/jigstore/blob/main/src/jigstore/chart/USAGE.md) | 12 chart types (bar, line, area, scatter, pie, donut, histogram, waterfall, funnel, heatmap, sparkline) from JSON to SVG or PNG |
| [`table`](https://github.com/jigstore/jigstore/blob/main/src/jigstore/table/USAGE.md) | Rows, or a CSV/JSON file, to Markdown, SVG, PNG, HTML or CSV, with totals, subtotals, formats, sorting, color rules and in-cell bars and sparklines |
| [`qr`](https://github.com/jigstore/jigstore/blob/main/src/jigstore/qr/USAGE.md) | Text, a URL or Wi-Fi details to a scannable QR code, SVG or PNG |
| [`timeline`](https://github.com/jigstore/jigstore/blob/main/src/jigstore/timeline/USAGE.md) | Tasks with dates to a Gantt chart or roadmap, with groups, progress, milestones and a today marker |
| [`diagram`](https://github.com/jigstore/jigstore/blob/main/src/jigstore/diagram/USAGE.md) | Nodes and edges to a flowchart or architecture diagram with automatic layout, SVG, PNG or `.drawio` |
| [`blueprint`](https://github.com/jigstore/jigstore/blob/main/src/jigstore/blueprint/USAGE.md) | A pattern name and a few params to Terraform, CloudFormation or CDK with secure defaults: private bucket, static site, queues, DynamoDB table, SNS fan-out, Lambda API, budget alarm, GitHub deploy role, VPC, PostgreSQL, Fargate service, CloudTrail. A bucket and queue list also writes Bicep or Terraform for Azure and Google Cloud |
| [`ics`](https://github.com/jigstore/jigstore/blob/main/src/jigstore/ics/USAGE.md) | Events with a time zone, repeats and reminders to a `.ics` calendar file, or contacts to a `.vcf` vCard file. Calendar apps import both |
| [`card`](https://github.com/jigstore/jigstore/blob/main/src/jigstore/card/USAGE.md) | A title and a few fields to a social card, OG image, certificate or report cover, SVG or PNG. Long text wraps and shrinks to fit, or you get a clear error |
| [`barcode`](https://github.com/jigstore/jigstore/blob/main/src/jigstore/barcode/USAGE.md) | Code 128, EAN-13 and UPC-A barcodes with the check digit worked out and quiet zones kept, SVG or PNG. A character the code cannot hold gives an error, not a bad barcode |

### Where it fits

Every jig hands the agent a finished file it can put where generated text or an editor
can't go: a chat reply, an email, a PDF, a CI job. The same spec gives the same file every
time, with no browser and no install beyond `pip`.

| jig | for example |
|---|---|
| `chart` | A revenue chart in a Slack reply. A weekly metrics image in an email digest. The same chart rebuilt from a CSV in a nightly CI report |
| `table` | A quarterly table as a PNG in Slack, which doesn't show Markdown tables. An inline-styled HTML table in an email. Totals that are computed, not guessed |
| `timeline` | A project plan image in a status email. A roadmap slide rebuilt from `plan.csv` every week |
| `qr` | A Wi-Fi code for an office poster. A check-in code in an event invite. A link code printed in a PDF report |
| `diagram` | A flowchart in a Slack reply. A pipeline diagram in an emailed report. An architecture diagram in a README that CI rebuilds. `.drawio` when a person wants to polish it in draw.io |
| `blueprint` | A private bucket or queue as a `.tf` file in a pull request. The same pattern as a CloudFormation `.yaml` or a CDK `.ts` for a team that uses those. All written by CI from one spec, with a cost note at the top. A private VPC, a PostgreSQL database, a Fargate service or an audit trail as the same file, and anything that costs money says `COST: paid` first. One bucket and queue list as Bicep for an Azure team, as Terraform for a Google Cloud team, or as AWS code, from the same spec |
| `ics` | A meeting invite attached to a Slack message or email that opens in Google, Apple and Outlook calendars with the right end times across clock changes. A contact card for a new partner |
| `card` | A link preview image for a blog post. A course certificate as a PDF-ready SVG. A report cover. The same card as SVG in the pull request and PNG in the post |
| `barcode` | A product label or shipping sticker. A Code 128, EAN-13 or UPC-A barcode with the check digit worked out, as SVG or PNG |

> **Hosted API: coming soon.** The package on this page is fully featured and free to use
> locally. Free keys for the hosted version are coming soon. See [jigstore.dev](https://jigstore.dev).

## Install

```sh
pip install jigstore
# PNG output: adds resvg, a self-contained wheel (no system libraries) for Linux, macOS and Windows
pip install "jigstore[png]"
```

No runtime dependencies. Python 3.10+.

## Chart builder

```sh
jigstore chart '{"type":"bar","title":"Revenue by region","data":{"North":1240000,"South":905000,"East":1530000,"West":712000},"prefix":"$"}' -o revenue.png
# prints: revenue.png
```

![bar](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/bar.svg)

The CLI prints only the output path, so the result costs the agent a few tokens.
Errors are one line on stderr that say what to fix, with exit code 2.

From Python:

```python
from jigstore.chart import render, save

svg = render({"type": "donut", "data": {"Compute": 48, "Storage": 15}})
save({"type": "line", "x": ["Q1", "Q2"], "series": {"Web": [3, 5]}}, "out.png")
```

### Gallery

| | | |
|---|---|---|
| ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/bar-grouped.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/bar-stacked.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/hbar.svg) |
| ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/line.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/area.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/area-stacked.svg) |
| ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/scatter.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/pie.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/donut.svg) |
| ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/histogram.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/dark.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/negative.svg) |
| ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/waterfall.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/funnel.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/heatmap.svg) |
| ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/bar-highlight.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/bar-percent.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/line-smooth.svg) |
| ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/bar-combo.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/line-dates.svg) | ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/line-log.svg) |

Sparkline, for tables and text: ![](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/sparkline.svg)

Specs for every chart above are in [`examples/specs.json`](https://github.com/jigstore/jigstore/blob/main/examples/specs.json).

### Options that tell a story

| Option | Example | What it does |
|---|---|---|
| `highlight` | `"highlight": "East"` | Keeps one category in color and greys out the rest |
| `refs` | `"refs": [{"value": 1000, "label": "Target"}]` | Dashed reference line with a label |
| `stack` | `"stack": "percent"` | 100% stacked bars or areas |
| `curve` | `"curve": "smooth"` or `"step"` | Smooth lines that never overshoot the data, or steps |
| `ymin`, `ymax` | `"ymin": 0` | Fix the value axis |
| `legend` | `"legend": "bottom"` | `top`, `bottom` or `none` |
| `palette` | `"palette": "colorblind"` | `default`, `colorblind` (Okabe-Ito), `mono`, `warm`, `cool` |
| `decimals`, `grid`, `font` | `"decimals": 1, "grid": false` | Number format, gridlines, font family |
| `y2` | `"y2": "Margin", "y2suffix": "%"` | Draws that series as a line against a second axis on the right (bar and line charts) |
| `scale` | `"scale": "log"` | Log scale for data that spans several orders of magnitude (bar, line, scatter) |
| `from` | `"from": "sales.csv", "x": "Month", "y": ["Revenue", "Cost"]` | Reads the columns from a CSV or JSON file instead of typing the data |
| `numbers` | `"numbers": "indian"` | Lakh and crore: `₹12.4L`, `₹1.2Cr`, `12,34,567` |
| dates | `"x": ["2026-01-05", "2026-02-02"]` | ISO dates make a time axis: points are spaced by time and ticks fall on round dates. `"xtype": "category"` turns it off |

### What it handles for you

- Round axis ticks and compact numbers (`$1.5M`, `40K`, `12%`), or lakh and crore with `"numbers": "indian"`.
- Labels that fit: long category names are rotated or shortened, crowded axes skip labels.
- Pie slices beyond 8 are grouped into "Other". Slice and cell labels pick black or white text for contrast.
- Gaps in line data (`null`) break the line instead of dropping to zero.
- Light and dark themes, colorblind-friendly palettes, accessible `<title>`.
- Small output: most example SVGs are 2 to 4 KB with no scripts or external fonts.
- Errors an agent can act on: a misspelled option or column gets a "did you mean" (`unknown option "colour"; did you mean "colors"?`), and unknown options are errors rather than silently ignored.
- Safe with untrusted specs: text is escaped and colors are validated. See [SECURITY.md](https://github.com/jigstore/jigstore/blob/main/SECURITY.md).

### Tokens and time

Tokens are estimated as characters / 4. "By hand" is what a model would write to produce
the same chart itself. Time assumes 50 to 100 output tokens a second; rendering takes
about 0.1 ms and is left out. Run `python scripts/build_examples.py` to reproduce.

| chart | spec tokens | SVG by hand | saved | time by hand | time with a spec |
|---|---:|---:|---:|---:|---:|
| bar | 37 | 553 | 94% | 5.5 to 11 s | 0.4 to 0.7 s |
| line | 49 | 896 | 95% | 9 to 18 s | 0.5 to 1 s |
| waterfall | 44 | 827 | 95% | 8.3 to 17 s | 0.4 to 0.9 s |
| heatmap | 50 | 1,586 | 97% | 16 to 32 s | 0.5 to 1 s |
| pie | 29 | 586 | 96% | 5.9 to 12 s | 0.3 to 0.6 s |

Writing matplotlib code instead usually takes 150 to 400 tokens of code, plus a heavy
install and a second round trip when the code fails.

## Table jig

```sh
jigstore table '{"from":"q3.csv","total":{"Region":"Total","Revenue":"sum"}}'   # prints Markdown
jigstore table @spec.json -o q3.png                                              # or .svg .html .csv .md
```

![revenue table](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/table-revenue.svg) ![scorecard table](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/table-scorecard.svg)

Why an agent would use it rather than write a Markdown table itself:

- **It reads the data from a file.** `"from": "q3.csv"` (or `.json`) means the agent never
  retypes rows it already saved from a query: 17 tokens instead of about 200 for a 20-row
  table, and no copying mistakes. Only the CLI and the local MCP server read files, and
  only inside the working folder (or `JIGSTORE_OUT_DIR`).
- **Numbers come out right.** Totals, averages, sorting and rounding are computed, not guessed.
  Each column uses one unit (`$0.91M`, `$1.24M`) so values line up.
- **It renders where Markdown doesn't.** Slack and most email clients don't show Markdown
  tables. PNG and inline-styled HTML do. Writing that HTML by hand costs 750 to 2,350
  tokens in the examples; the spec costs 78 to 111.
- **Safe output.** Text is escaped in every format, and CSV cells that start with `=`, `+`,
  `-` or `@` are neutralised so spreadsheets don't run them as formulas.

- **Report tables, not just grids.** `"group": "Region"` adds a subtotal row after each
  region. Column `rules` color cells by value (`{"below": 0, "color": "#dc2626"}`), and
  `"wrap": true` wraps long text onto several lines in images instead of cutting it.

Percentages are written as whole or decimal numbers (`12`, `95.5`) and shown with 2 decimals
unless `decimals` says otherwise. Images show 25 rows by default (`max_rows` up to 200);
Markdown, HTML and CSV keep up to 1,000.

## Timeline jig

```sh
jigstore timeline @plan.json -o plan.png
jigstore timeline '{"from":"plan.csv","today":"2026-02-10"}' -o plan.svg   # columns name,start,end,group,owner,progress
```

![timeline](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/timeline.svg)

Tasks need a `name` plus `start` and `end` (inclusive; `2026-03` means the whole month), or
a `date` for a milestone. `group` gives each group a band and a color, `progress` shades the
done part of a bar, `owner` is written next to it, and `today` and `markers` draw vertical
lines. Nothing reads the clock: "today" is the date in the spec, so the same spec always
gives the same image. The [example spec](https://github.com/jigstore/jigstore/blob/main/examples/timeline.json) is about 210 tokens; the SVG
it replaces is about 1,030, and the layout math is where models usually go wrong.

## Diagram jig

```sh
jigstore diagram '{"edges":["Request -> Check -> Done",["Check","Fix","no"]]}' -o flow.png
jigstore diagram @arch.json -o arch.drawio   # open in draw.io to edit
```

![flowchart](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/diagram-flowchart.svg) ![architecture](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/diagram-architecture.svg)

The agent lists edges (`"A -> B -> C"`, `["A", "B", "label"]`, or `{"from", "to", "dashed"}`)
and only the nodes it wants to style: shapes `box round pill diamond circle db`, a color,
or a group. `"groups": {"AWS": ["API", "DB"]}` draws a labelled box around nodes.
`"direction": "right"` lays it out left to right.

Layout is automatic: layers by longest path, fewer crossings, nodes placed as close to their
neighbours as spacing allows, groups kept together and clear of each other. Cycles work.
The [example specs](https://github.com/jigstore/jigstore/blob/main/examples/diagrams.json)
are 73 to 103 tokens; the SVG they replace is 838 to 884 (89 to 92% fewer).

**With draw.io.** draw.io is the better tool when a person draws or edits a diagram, and its
MCP server opens agent diagrams in its editor. The diagram jig covers the other case: a
finished image the agent can send or save, the same from the same spec, with no browser.
`-o diagram.drawio` writes the same layout as a draw.io file, so a person can take it from
there. Labels are written as plain text in that file, never as HTML.

## Blueprint jig

Blueprint writes Terraform, CloudFormation, CDK and Bicep with safe settings on, and every pattern shows a cost line. CI checks each output with Terraform validate, CloudFormation lint, Bicep build and a Node syntax check, and the CDK and Terraform examples were also checked offline with `tsc`, `cdk synth` and `tofu plan` (see the changelog). The output is a starting point, so review it before you deploy. Run it on a pattern you use and tell us how it goes.

What CI checks on every output: `terraform validate`, `cfn-lint`, `az bicep build` and a Node syntax check. Real-account results help most, so tell us what you saw with the [feedback form](https://github.com/jigstore/jigstore/issues/new?template=blueprint_feedback.yml). To ask for a new pattern, use the [pattern request form](https://github.com/jigstore/jigstore/issues/new?template=pattern_request.yml).

```sh
jigstore blueprint '{}'                     # lists the patterns and their required params
jigstore blueprint '{"pattern":"rds-postgres"}'  # lists that pattern's params
jigstore blueprint '{"resources":[]}'      # help for resources mode (Azure and GCP)
jigstore blueprint '{"pattern":"sqs-with-dlq","name":"orders"}' -o orders.tf
jigstore blueprint '{"pattern":"static-site","name":"docs","params":{"domain":"example.com","hosted_zone_id":"Z0123456789"}}' -o site.yaml
```

The agent names a pattern and a few params. The jig writes Terraform (`.tf`), CloudFormation
(`.yaml` or `.json`) or AWS CDK (`.ts`) for it. `"target"` is `aws-terraform` (the default), `aws-cfn`
or `aws-cdk`; when it is missing, the file extension picks it. The CDK file is one Stack class for
`lib/<name>-stack.ts`, written for aws-cdk-lib 2 (version 2.200.0 or newer). It is not compiled by
Jigstore, so run `cdk synth` on it. The local checks look at structure; CI also runs `terraform validate`
and `cfn-lint` on every example.

| pattern | what it makes | cost |
|---|---|---|
| `private-bucket` | S3 bucket with public access blocked, TLS-only policy, encryption, versioning | free |
| `static-site` | private bucket behind CloudFront, HTTPS certificate, DNS records, security headers | low |
| `sqs-with-dlq` | encrypted queue, a dead letter queue and TLS-only policies | free |
| `dynamodb-table` | on-demand table, encryption, point-in-time recovery, deletion protection | low |
| `sns-sqs-fanout` | encrypted topic that sends to 1 to 10 encrypted queues, each with a dead letter queue | free |
| `lambda-http-api` | HTTP API in front of one Lambda function. The function role can only write its own log streams. IAM sign-in is the default | low |
| `budget-alarm` | monthly cost budget that emails you at 80 percent of spend and 100 percent of forecast | free |
| `github-oidc-deploy-role` | role that one GitHub repository and branch can assume, with only the actions and resources you list | free |
| `vpc-private-subnets` | VPC with 2 or 3 private subnets, no NAT gateway, S3 and DynamoDB gateway endpoints, flow logs to an encrypted log group, an empty default security group | low, paid with `nat_gateway` |
| `rds-postgres` | encrypted PostgreSQL in your private subnets, not public, password in Secrets Manager, TLS required, backups, deletion protection | paid |
| `ecs-fargate-service` | Fargate service with no public IP, a log group, a task role that holds only the actions you list, failed deploys roll back | paid |
| `cloudtrail-baseline` | trail with a private log bucket that only this trail can write, log file validation, all regions, management events only | free, low with `cmk`, paid with data events |

### Resources mode: a bucket and a queue on AWS, Azure or Google Cloud

```sh
jigstore blueprint '{"resources":[{"kind":"bucket","name":"assets"},{"kind":"queue","name":"orders"}],"target":"azure-bicep","params":{"resource_group":"rg-app","location":"westeurope"}}' -o app.bicep
jigstore blueprint '{"resources":[{"kind":"queue","name":"orders"}],"target":"gcp-terraform","params":{"project":"my-project-123"}}' -o queue.tf
```

Use `"resources"` instead of `"pattern"`. It is a list of up to 10 buckets and queues, and one list
writes code for any target. On AWS it uses the `private-bucket` and `sqs-with-dlq` patterns, so the
secure defaults are the same. Only `bucket` and `queue` exist on Azure and Google Cloud. Any other kind
is refused with a clear message, and so is a CDK target for those clouds. `.tf` means different things on
each cloud, so the `target` decides: `azure-bicep` (`.bicep`), `azure-terraform` and `gcp-terraform`
(`.tf`). The resource group, location and project are never guessed. You pass them in `params`:
`resource_group` and `location` for Azure, `project` for Google Cloud (plus `location` when there is a bucket).

Each resource takes the same few settings on every target: a bucket has `versioning` (true) and
`expire_old_versions_days` (30). A queue has `max_receive` (5 to 100), `retention_days` (1 to 7) and
`visibility_timeout` (10 to 300 seconds). The ranges are the ones every cloud accepts. On AWS the
resource names start with the list name, so adding a second resource never renames the first.

The clouds do not behave the same. The promise is equivalent secure defaults, listed here:

| default | AWS | Azure | Google Cloud |
|---|---|---|---|
| bucket is private | public access block | no public blob access, private container | public access prevention enforced |
| encrypted at rest | yes | yes (platform keys) | yes (Google keys) |
| encrypted in transit | TLS-only policy | HTTPS only, TLS 1.2 minimum | always on, no per-bucket switch |
| access control | IAM and bucket policy | shared key off, Entra ID roles only | uniform bucket-level access |
| old versions | versioning, expiry after 30 days | versioning, expiry after 30 days, soft delete 7 days | versioning, expiry after 30 days, soft delete 7 days |
| queue | SQS and a dead letter queue | Service Bus Standard queue, TLS 1.2 minimum, local auth off | Pub/Sub topic, subscription and a dead letter topic with its own subscription |
| failed messages | dead letter queue, kept 14 days | dead letter sub-queue, kept until read | dead letter subscription, kept 7 days (the Pub/Sub maximum) |
| delete protection | retained (`prevent_destroy`) | Terraform `prevent_destroy`; Bicep has none | Terraform `prevent_destroy` |
| cost flag | free | low | low |

Why Service Bus on Azure: it has a built-in dead letter queue, TLS 1.2 and a switch to turn off keys.
Storage Queues are cheaper but have no dead letter queue. The Standard tier has a monthly base charge,
which is the named cost driver. Because shared keys and local auth are off, you give each app a data role
(for example Storage Blob Data Contributor) instead of a key. Google Cloud needs the Pub/Sub service agent to
publish to the dead letter topic; the file grants that one role on that one topic. CloudFormation, CDK and
Bicep are the only forms of those targets: there is no CDK for Azure or Google Cloud.

**What costs money.** `paid` means a running bill, and the file says `COST: paid` in its header, in the
reply of the MCP server and on the CLI (on stderr), with the cost drivers by name and no prices.
`vpc-private-subnets` starts at `low` (a KMS key and flow log storage). `nat_gateway: true` adds a NAT
gateway and an Elastic IP and moves it to `paid`. `rds-postgres` and `ecs-fargate-service` are always
`paid`. `cloudtrail-baseline` records management events only; `data_event_buckets` adds S3 data events,
which are billed per event and move it to `paid`.

**The network patterns, in short.** `rds-postgres` and `ecs-fargate-service` take the IDs of a VPC and its
subnets (for example from `vpc-private-subnets`). The database accepts connections only from one
security group you name, and it never holds a password in the spec or the file. The Fargate service
sends outbound HTTPS only; private subnets need a NAT gateway or VPC endpoints to pull the image. When
`ecr_repository_arn` is set, one statement allows `ecr:GetAuthorizationToken` on `*`, because AWS gives
that action no ARN. It is the only wildcard besides KMS key policies. CloudFormation has no resource that
empties the default security group, so that one default holds for Terraform and CDK only, and the header
says so. Only the `aws` partition is supported (no GovCloud or China).

**Secure defaults, listed.** Each file starts with a header that says which defaults the pattern
set: encryption on (SSE-S3, SQS-managed or an AWS-managed key), public access blocked, TLS-only
policies, versioning on buckets, deletion protection on tables. `"encryption": "cmk"` adds a
customer-managed KMS key with rotation and raises the cost flag to `low`. No policy uses `Action: *`
or `Resource: *`; the only exception is a KMS key policy, where `*` means the key itself.

**A starting point for your review.** This package's tests check the output for structure, and CI runs
`terraform validate`, `cfn-lint` and (for Azure) `az bicep build` on it. Read it before you apply it.
The header says so, and also gives the spec hash and a cost flag (`free`, `low` or `paid`) with the
cost drivers by name. There are no prices, because they change.

Every value in the spec is checked: names are lowercase letters, digits and single hyphens, each
param has its own rule, numbers have limits, and quotes, `${`, `%{`, backticks and new lines are
refused. Over MCP the code goes to a file and the reply is the path plus three lines.

## QR jig

```sh
jigstore qr '{"url":"https://github.com/jigstore/jigstore","label":"github.com/jigstore"}' -o qr.png
jigstore qr '{"wifi":{"ssid":"Office","password":"...","type":"WPA"}}' -o wifi.png
```

![qr code](https://raw.githubusercontent.com/jigstore/jigstore/main/examples/qr.svg)

A model can't draw a working QR code: every module depends on error correction that has
to be computed. Agents usually have to install a library and write code for it. With the
jig the spec is about 15 tokens. The encoder is pure Python with no dependencies, covers
all 40 QR versions and the four error correction levels, and picks the smallest code that
fits. CI decodes a code of every version and level with an independent reader (zxing-cpp).
Wi-Fi codes escape `;`, `,`, `:`, `"` and `\` in the network name and password, which is
easy to get wrong by hand.

## Using it from an agent

**Shell access (cheapest).** Run `jigstore prompt` or copy [`docs/agent-prompt.md`](https://github.com/jigstore/jigstore/blob/main/docs/agent-prompt.md) into your agent's instructions,
or let the agent run `jigstore docs chart` or `jigstore docs table` when it needs the
spec format (about 250 tokens each). Nothing is loaded into context until it's used.

**MCP.** Add the server to any MCP client (Claude, Kiro, Cursor, VS Code and others):

```json
{
  "mcpServers": {
    "jigstore": {
      "command": "uvx",
      "args": ["jigstore", "mcp"],
      "env": { "JIGSTORE_OUT_DIR": "/path/to/charts" }
    }
  }
}
```

The server exposes one `jig` tool for every jig, so its schema stays about 145 tokens
per turn however many jigs exist. The full spec format of a jig is returned only when a
call fails, so it costs nothing while the model gets specs right. Arguments: `jig`
(`chart`, `table`, `qr`, `timeline`, `diagram`, `blueprint`, `ics`, `card` or `barcode`), `spec`, `out` (a file path whose extension picks the format), and
`view: true` to also get a PNG back so the model can check the result. A table with no
`out` comes back as Markdown text. Blueprint code always goes to a file, and `{}` as the spec lists its patterns. When `JIGSTORE_OUT_DIR` is set, files are read and
written only inside it.

The server has no dependencies and supports both the 2026-07-28 stateless MCP protocol
and the older `initialize` handshake (2024-11-05 to 2025-11-25).

## Set it up from your agent

Give your agent this one sentence:

> Run `uvx jigstore prompt` and add its output to your instructions.

`jigstore prompt` prints the prompt (about 490 tokens) for the version you have installed,
so the spec formats always match. Agents that support Agent Skills can load it only when
someone asks for a chart, table or diagram:

```bash
uvx jigstore skill -o .claude/skills   # writes .claude/skills/jigstore/SKILL.md
```

Use the skills folder your agent reads. For MCP clients, the server also tells the agent
when to use each jig as soon as it connects.

## Adding a jig

Each jig lives in `src/jigstore/<name>/` with a `USAGE.md` of 300 tokens or less and one
entry in the registry (`src/jigstore/registry.py`). The CLI, the MCP server and the hosted
service pick it up from there. You can also publish a jig as your own package through the
`jigstore.jigs` entry point; `jigstore list` shows it next to the built-in jigs.
See [CONTRIBUTING.md](https://github.com/jigstore/jigstore/blob/main/CONTRIBUTING.md).

## Support the project

Jigstore is built and maintained by one person. If it saves your agents tokens, you can
[sponsor it on GitHub](https://github.com/sponsors/ankit22sharma) or
[buy me a coffee](https://buymeacoffee.com/ankit22sharma). Bug reports, tool ideas and pull
requests help just as much.

## License

MIT
