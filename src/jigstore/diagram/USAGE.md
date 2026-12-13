# diagram

`jigstore diagram '<json>' [-o flow.svg|.png|.drawio]` prints the path. Layout is automatic.

Edges: `"edges":["Start -> Check -> Done",["Check","Fix","no"],{"from":"A","to":"B","dashed":true}]`
Nodes are created from edges; list them only to set: id label shape color group.
- shapes: box round pill diamond circle db
- `"groups":{"AWS":["API","DB"]}` draws a labelled box around nodes

Options: direction(down|right) title subtitle theme palette colors(groups) font bg
`.drawio` keeps the layout and opens in draw.io for editing.

Example: `jigstore diagram '{"edges":["User -> API -> DB",["API","Cache","read"]],"nodes":[{"id":"DB","shape":"db"}],"groups":{"AWS":["API","DB","Cache"]}}' -o arch.png`
