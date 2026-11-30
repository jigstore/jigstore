# table

`jigstore table '<json>'` prints Markdown. `-o t.png|.svg|.html|.csv|.md` writes a file.

Rows: `"rows":[{"Region":"N","Revenue":12}]`, or `"columns":["Region","Revenue"],"rows":[["N",12]]`,
or `"from":"data.csv"` (or .json).

Columns: `"columns":[{"key":"Revenue","format":"money"}]`
format: text number money percent date bar sparkline. percent takes 12, not 0.12.
decimals prefix suffix compact align label width wrap(true) color(sign|scale|"#hex")
rules([{"below":0,"color":"#dc2626"},{"above":100,"bg":"#dcfce7"}])

Table: total({"Region":"Total","Revenue":"sum"}, also avg min max) group("Region": subtotals)
sort("Revenue" or {"by":..,"order":"asc"}) highlight({"row":0} or {"where":{"Region":"N"}})
numbers(intl|indian) max_rows(images 25) title subtitle theme palette w zebra font

Example: `jigstore table '{"from":"q3.csv","total":{"Region":"Total","Revenue":"sum"}}' -o q3.png`
