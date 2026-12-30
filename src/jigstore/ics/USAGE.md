# ics

`jigstore ics '<json>' [-o cal.ics|contacts.vcf]` writes a file that Google, Apple and Outlook import.

Calendar (`.ics`): `{"events":[...],"name":"Team","tz":"Europe/Berlin"}`
Event: title, start ("2026-03-07T20:00" local time, or "2026-03-07" for an all day event), then
`minutes` (elapsed time, so a clock change is handled) or `end` (wall clock). All day: `days` or
`end` (last day, included). Also tz, location, description, url, remind (minutes before), uid.
`repeat`: `{"freq":"weekly","interval":2,"count":10|"until":"2026-12-31","days":["MO","-1FR"],"skip":["2026-05-29"]}`
Ordinals like -1FR are for monthly and yearly. Skipped dates are left out of the series.
`stamp` (UTC) sets DTSTAMP; the default is the first start, so output repeats exactly.

Contacts (`.vcf`, vCard 3.0): `{"contacts":[{"name":"Ana Diaz","org":"X","phones":["+1 555 0100",
{"type":"work","number":"..."}],"emails":["a@x.com"],"address":{"city":"Pune"}}]}`
Also given, family, title, url, note. Without given and family, the last word is the family name.

Needs zone data: the system tz database, or `pip install tzdata` (Windows).
