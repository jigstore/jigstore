# chart

`jigstore chart '<json>' [-o out.svg|.png]` prints the path. Spec: JSON, `@f.json` or `-`.

Types: bar hbar line area scatter pie donut histogram waterfall funnel heatmap sparkline

Data:
- `"data":{"A":1,"B":2}`, or `"x":["Q1","Q2"],"series":{"2025":[1,2],"2026":[3,4]}`
- `"from":"f.csv","x":"Month","y":["Revenue","Cost"]` reads columns from a CSV/JSON file
- scatter `"series":{"s":[[x,y,size?,"label"?]]}`; histogram `"values":[..]`; waterfall `"total":"Net"`
- ISO dates in x (`"2026-03"`, `"2026-03-05"`) make a time axis

Options: title subtitle xlabel ylabel w h theme(light|dark) palette(colorblind|mono|warm|cool)
colors prefix suffix decimals numbers(intl|indian) legend(top|bottom|none) grid labels ymin ymax
refs([{"value":100,"label":"Target"}]) highlight sort(asc|desc) stack(true|"percent")
curve(smooth|step) scale(log) y2("Margin": line on a right axis; y2suffix y2label) zero dots font bg
pie/donut: max_slices hole center_label. Unknown options are errors.

Example: `jigstore chart '{"type":"bar","data":{"N":12,"S":9},"highlight":"N"}' -o s.png`
