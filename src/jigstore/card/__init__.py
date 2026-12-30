"""Card jig: a title and a few fields in; a social card, OG image, certificate or report cover out."""

from ..chart.render import SpecError
from .render import PRESETS, render_card

__all__ = ["render_card", "PRESETS", "SpecError"]
