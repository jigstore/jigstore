"""QR jig: text, a URL or Wi-Fi details in; a scannable QR code (SVG or PNG) out."""

from ..chart.render import SpecError
from .encode import encode
from .render import payload, render_qr

__all__ = ["render_qr", "payload", "encode", "SpecError"]
