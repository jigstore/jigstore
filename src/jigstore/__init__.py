"""Jigstore: deterministic tools ("jigs") for AI agents, so the model writes a short spec
instead of generating the whole output token by token."""

__version__ = "0.6.0b1"


def __getattr__(name):
    # CATALOG (name -> one-line summary) is kept for code written before the registry.
    if name == "CATALOG":
        from .registry import jigs

        return {k: j.summary for k, j in jigs().items()}
    if name in ("Jig", "SpecError", "jigs", "get"):
        from . import registry

        return getattr(registry, name)
    raise AttributeError(f"module 'jigstore' has no attribute {name!r}")
