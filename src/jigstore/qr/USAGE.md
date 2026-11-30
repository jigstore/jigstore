# qr

`jigstore qr '<json>' [-o qr.svg|.png]` prints the path. Spec: JSON, `@f.json` or `-`.

Content, one of:
- `"url":"https://example.com"` (also mailto: and tel:)
- `"text":"any text"`
- `"wifi":{"ssid":"Office","password":"...","type":"WPA"}` (type WPA, WEP or nopass; hidden)

Options: ec(L|M|Q|H, default M: higher survives damage but is denser) size(px, default 256)
margin(modules, default 4) color bg("none" for transparent) label(caption under the code) font

The code always encodes exactly the content given. Example:
`jigstore qr '{"url":"https://jigstore.dev","label":"jigstore.dev"}' -o qr.png`
