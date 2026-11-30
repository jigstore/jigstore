# timeline

`jigstore timeline '<json>' [-o plan.svg|.png]` prints the path. Spec: JSON, `@f.json` or `-`.

Tasks: `"tasks":[{"name":"Design","start":"2026-01-05","end":"2026-01-30"}]`
- task keys: name start end group owner progress(0-100) color
- `"date":"2026-03-01"` (or start with no end) is a milestone
- dates: `2026-03-05`, `2026-03` (a month) or `2026-03-05T14:00`; end dates are inclusive
- or `"from":"plan.csv"` with columns name,start,end,group,owner,progress

Options: title subtitle today("2026-02-10" draws a marker) markers([{"date":..,"label":"Freeze"}])
labels(owner|dates|none) sort(start|none) w theme palette colors font bg legend(none)
Groups get a band and a color each, in the order first seen.

Example: `jigstore timeline '{"today":"2026-02-10","tasks":[{"name":"Build","start":"2026-01","end":"2026-03","progress":40}]}' -o plan.png`
