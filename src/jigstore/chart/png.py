"""Optional PNG output.

Tries, in order: resvg (`pip install 'jigstore[png]'`, a self-contained wheel for Linux,
macOS and Windows with no system libraries), cairosvg if it is installed, then the
rsvg-convert binary.
"""

from __future__ import annotations

import os
import shutil
import subprocess

from .render import SpecError, render


def to_png(svg: str, scale: float = 2.0) -> bytes:
    """Rasterise an SVG string. scale=2 gives crisp output on high-DPI screens."""
    try:
        import resvg_py  # type: ignore
    except ImportError:
        resvg_py = None
    if resvg_py is not None:
        try:
            return bytes(resvg_py.svg_to_bytes(svg_string=svg, zoom=scale))
        except Exception as e:  # noqa: BLE001 - surface the renderer's message as a fixable error
            raise SpecError(f"PNG rendering failed: {e}") from None
    try:
        import cairosvg  # type: ignore
    except (ImportError, OSError):  # OSError: cairosvg installed but the Cairo library is missing
        cairosvg = None
    if cairosvg is not None:
        return cairosvg.svg2png(bytestring=svg.encode(), scale=scale)
    exe = shutil.which("rsvg-convert")
    if exe:
        r = subprocess.run([exe, "-z", str(scale), "-f", "png"], input=svg.encode(), capture_output=True, check=False)
        if r.returncode == 0:
            return r.stdout
        raise SpecError(f"rsvg-convert failed: {r.stderr.decode(errors='replace').strip()}")
    raise SpecError("PNG needs: pip install 'jigstore[png]' (or rsvg-convert on PATH); or write .svg instead")


def save(spec, path: str, scale: float = 2.0) -> str:
    """Render spec to path. The extension (.svg or .png) picks the format. Returns the path."""
    svg = render(spec)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".png":
        data = to_png(svg, scale)
        with open(path, "wb") as f:
            f.write(data)
    elif ext in (".svg", ""):
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg)
    else:
        raise SpecError(f"output must end in .svg or .png, got {path!r}")
    return path
