# card

`jigstore card '<json>' [-o card.svg|.png]` prints the path. Spec: JSON, `@f.json` or `-`.

`kind`: card (default), certificate or cover. `size`: og (default for card), linkedin, x, square, story,
a4-landscape (certificate), a4-portrait (cover), or "1200x630".

- card: title, subtitle, kicker, bullets (up to 5), footer
- certificate: name (required), title, course, date, issuer, subtitle, intro
- cover: title, subtitle, kicker, bullets, author, date

Style: theme(light|dark) color(accent, hex) bg(hex) font. Text is wrapped and shrunk to fit; if it
still cannot fit you get an error, never a clipped or overflowing image. Keep titles under 100 characters.

`jigstore card '{"title":"Ship faster","subtitle":"Notes from the launch","footer":"jigstore.dev"}' -o og.png`
