"""Barcode encoders: Code 128, EAN-13 and UPC-A, each returned as a list of bar and space widths.

The symbol tables come from the GS1 General Specifications (release 26.0), not from other code:
Table 5-25 (Code 128 character encodation, start and stop patterns), section 5.2.2.1 (EAN-13 and
UPC-A structure, the left and right digit patterns and the parity table of the first digit).
GS1 says the IP needed to implement them is offered royalty free under the GS1 IP Policy.

Every encoder returns (widths, ...) where widths alternates bar, space, bar... in modules and
always starts with a bar and ends with a bar.
"""

from __future__ import annotations

from ..chart.render import SpecError

# Code 128, Table 5-25: element widths (bar, space, bar, space, bar, space) per symbol value.
# Values 0 to 102 are data and functions, 103 to 105 are Start A, Start B and Start C.
CODE128 = """212222 222122 222221 121223 121322 131222 122213 122312 132212 221213
221312 231212 112232 122132 122231 113222 123122 123221 223211 221132
221231 213212 223112 312131 311222 321122 321221 312212 322112 322211
212123 212321 232121 111323 131123 131321 112313 132113 132311 211313
231113 231311 112133 112331 132131 113123 113321 133121 313121 211331
231131 213113 213311 213131 311123 311321 331121 312113 312311 332111
314111 221411 431111 111224 111422 121124 121421 141122 141221 112214
112412 122114 122411 142112 142211 241211 221114 413111 241112 134111
111242 121142 121241 114212 124112 124211 411212 421112 421211 212141
214121 412121 111143 111341 131141 114113 114311 411113 411311 113141
114131 311141 411131 211412 211214 211232""".split()
STOP128 = "2331112"
CODE_A, CODE_B, CODE_C = 101, 100, 99  # the symbol values that switch to set A, B or C
SHIFT = 98
START = {"A": 103, "B": 104, "C": 105}
MAX_CODE128 = 120  # characters; longer symbols are too wide to scan on most printed labels

# EAN-13 and UPC-A, left half patterns (7 modules, 1 is a bar). R is the bit complement of L and
# G is R read backwards (section 5.2.2.1).
L_CODES = ["0001101", "0011001", "0010011", "0111101", "0100011", "0110001", "0101111", "0111011", "0110111", "0001011"]
PARITY = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG", "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"]


def _runs(bits: str) -> list[int]:
    """'1101' -> [2, 1, 1]: widths of bars and spaces, starting with a bar."""
    out: list[int] = []
    prev = "1"
    for b in bits:
        if b == prev and out:
            out[-1] += 1
        else:
            out.append(1)
            prev = b
    return out


def _pattern(kind: str, digit: int) -> str:
    left = L_CODES[digit]
    if kind == "L":
        return left
    right = "".join("1" if c == "0" else "0" for c in left)
    return right if kind == "R" else right[::-1]


def check_digit(digits: str) -> int:
    """GS1 check digit for the digits before it (11 for UPC-A, 12 for EAN-13).

    Counting from the right, the first digit is weighted 3, the next 1, and so on.
    """
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(digits)))
    return (10 - total % 10) % 10


def digits_with_check(value, length: int, name: str) -> str:
    """Accept `length - 1` digits (the check digit is added) or `length` digits (it is verified)."""
    if not isinstance(value, str):
        raise SpecError(
            f'"value" must be text of digits, like "590123412345" (numbers lose leading zeros); got {value!r}'
        )
    v = value.strip()
    if not v.isascii() or not v.isdigit():
        bad = next((c for c in v if not (c.isascii() and c.isdigit())), "")
        raise SpecError(f"{name} holds only the digits 0 to 9; {bad!r} cannot be encoded")
    if len(v) == length - 1:
        return v + str(check_digit(v))
    if len(v) != length:
        raise SpecError(f"{name} needs {length - 1} digits (the check digit is added) or {length} digits; got {len(v)}")
    if int(v[-1]) != check_digit(v[:-1]):
        raise SpecError(f"{name} check digit is wrong: {v[:-1]} should end in {check_digit(v[:-1])}, not {v[-1]}")
    return v


def ean13(digits: str) -> list[int]:
    """Bar and space widths for 13 digits (the last is the check digit), quiet zones not included."""
    parity = PARITY[int(digits[0])]
    bits = "101"
    for i, d in enumerate(digits[1:7]):
        bits += _pattern(parity[i], int(d))
    bits += "01010"
    for d in digits[7:]:
        bits += _pattern("R", int(d))
    return _runs(bits + "101")


def upca(digits: str) -> list[int]:
    """UPC-A is EAN-13 with a leading 0, so the same bars come out."""
    return ean13("0" + digits)


def _set_of(ch: str) -> str:
    o = ord(ch)
    return "".join(s for s, ok in (("A", o < 96), ("B", 32 <= o <= 127)) if ok)


def code128_values(text: str) -> list[int]:
    """Symbol values for text (ASCII 0 to 127) using the fewest symbols, start and check excluded.

    A small search over (position, active set) picks Start A, B or C, switches between sets,
    shifts for one character, and packs digit pairs in set C. Ties keep the earlier option.
    """
    if not text:
        raise SpecError('"value" must not be empty')
    for ch in text:
        if ord(ch) > 127:
            raise SpecError(
                f"Code 128 holds ASCII characters only (0 to 127); {ch!r} (U+{ord(ch):04X}) cannot be encoded. "
                "Replace it, for example 'e' for an accented 'e'"
            )
    n = len(text)
    inf = 10**9
    cost = [{s: inf for s in "ABC"} for _ in range(n + 1)]
    back: list[dict] = [{} for _ in range(n + 1)]  # (set, i) -> (prev i, prev set, symbols)
    for s in "ABC":
        cost[0][s] = 1  # the start symbol
        back[0][s] = None

    def relax(i, s, c, frm):
        if c < cost[i][s]:
            cost[i][s] = c
            back[i][s] = frm

    for i in range(n + 1):
        for _ in range(2):  # switching sets, in any order
            for a in "ABC":
                for b in "ABC":
                    if a != b and cost[i][a] < inf:
                        sym = {"A": CODE_A, "B": CODE_B, "C": CODE_C}[b]
                        relax(i, b, cost[i][a] + 1, (i, a, [sym], True))
        if i == n:
            break
        ch = text[i]
        for s in "ABC":
            c = cost[i][s]
            if c >= inf:
                continue
            if s == "C":
                if i + 1 < n and ch.isdigit() and text[i + 1].isdigit():
                    relax(i + 2, "C", c + 1, (i, "C", [int(text[i : i + 2])], False))
                continue
            allowed = _set_of(ch)
            if s in allowed:
                o = ord(ch)
                v = o - 32 if (s == "B" or o >= 32) else o + 64
                relax(i + 1, s, c + 1, (i, s, [v], False))
            else:
                other = "B" if s == "A" else "A"
                o = ord(ch)
                v = o - 32 if other == "B" else (o + 64 if o < 32 else o - 32)
                relax(i + 1, s, c + 2, (i, s, [SHIFT, v], False))
    end = min("ABC", key=lambda s: cost[n][s])
    out: list[int] = []
    i, s = n, end
    while back[i][s] is not None:
        pi, ps, syms, _ = back[i][s]
        out = syms + out
        i, s = pi, ps
    return [START[s]] + out


def code128(text: str) -> tuple[list[int], list[int]]:
    """(widths, values) for a Code 128 symbol: start, data, check character and stop."""
    if len(text) > MAX_CODE128:
        raise SpecError(f"Code 128 value is {len(text)} characters; keep it to {MAX_CODE128} so it stays scannable")
    values = code128_values(text)
    check = (values[0] + sum(i * v for i, v in enumerate(values[1:], 1))) % 103
    widths: list[int] = []
    for v in values + [check]:
        widths += [int(c) for c in CODE128[v]]
    widths += [int(c) for c in STOP128]
    return widths, values + [check]
