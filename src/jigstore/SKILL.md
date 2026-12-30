---
name: jigstore
description: Make charts, tables, QR codes, timelines (Gantt) and flowcharts or architecture diagrams with the jigstore CLI instead of writing them yourself. Use only when the user asks for a chart, graph, table, QR code, timeline, roadmap, flowchart or diagram, or for one as an image, SVG, PNG, HTML or draw.io file.
---


Use these CLI tools instead of generating the output yourself. They are cheaper and deterministic.

- `jigstore list` shows tools. `jigstore docs <tool>` shows the spec format.
- Charts: `jigstore chart '<json>' -o out.png` (or `.svg`). Prints the path.
  Types: bar hbar line area scatter pie donut histogram waterfall funnel heatmap sparkline.
  `{"type":"bar","title":"T","data":{"A":1,"B":2}}` or `"x":[..],"series":{"name":[..]}`,
  or `"from":"data.csv","x":"Month","y":"Revenue"` to chart a saved file.
- Tables: `jigstore table '<json>'` prints Markdown; `-o t.png|.svg|.html|.csv` writes a file.
  `{"rows":[{"Region":"N","Revenue":12}]}` or `{"from":"data.csv"}` to read saved data instead of retyping it.
  Formats: money percent(12 = 12%) number date bar sparkline. `"total":{"Region":"Total","Revenue":"sum"}`,
  `"group":"Region"` for subtotals.
- Timelines and Gantt charts: `jigstore timeline '{"tasks":[{"name":"Build","start":"2026-01-05","end":"2026-02-01"}]}' -o plan.png`.
- QR codes: `jigstore qr '{"url":"https://..."}' -o qr.png` (or `"text"`, or `"wifi":{"ssid":..,"password":..}`).
- Flowcharts and architecture diagrams: `jigstore diagram '{"edges":["A -> B -> C",["B","D","no"]]}' -o flow.png`
  (layout is automatic; `-o flow.drawio` for an editable draw.io file).
- Calendar files: `jigstore ics '{"events":[{"title":"Kickoff","start":"2026-03-02T10:00","minutes":60,"tz":"Europe/Berlin"}]}' -o e.ics` (`{"contacts":[..]}` with `.vcf`).
- Cards: `jigstore card '{"title":"T","subtitle":".."}' -o c.png` (`kind` certificate or cover).
- Barcodes: `jigstore barcode '{"type":"ean13","value":"590123412345"}' -o b.png` (`code128`, `upca`).
- Infrastructure code: `jigstore blueprint '{"pattern":"sqs-with-dlq","name":"orders"}' -o a.tf`
  (`.yaml` CloudFormation, `.ts` CDK, `.bicep`; `'{}'` lists patterns; `{"resources":[]}`: Azure, GCP; flag `COST: paid`; review first).
- On `error:` read the message, fix the spec, retry once.
