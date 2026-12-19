"""Errors shared by the translator and the modules it builds on."""


class TranslationError(Exception):
    """The model uses Python that tla-py can't translate to TLA+."""
