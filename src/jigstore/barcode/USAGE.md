# barcode

`jigstore barcode '<json>' [-o code.svg|.png]` prints the path. Spec: JSON, `@f.json` or `-`.

Spec: `{"type":"code128|ean13|upca","value":"..."}`
- `code128`: any ASCII text, up to 120 characters. The shortest of sets A, B and C is picked.
- `ean13`: 12 digits (check digit added) or 13 (checked).
- `upca`: 11 digits (check digit added) or 12 (checked).
Give `value` as text, so leading zeros stay.

Options: module(px per bar width, default 2) height(bars, default 60) color bg("none" for transparent)
text(false hides the numbers under the bars) font

A wrong check digit or a character the code cannot hold (such as an accented letter in Code 128) is an error.
Quiet zones follow GS1. Example:
`jigstore barcode '{"type":"ean13","value":"590123412345"}' -o ean.png`
