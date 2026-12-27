"""Lazy imports with an actionable installation hint."""

import importlib


def require(module):
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        from edsl.utilities.optional_packages import missing_package

        raise missing_package("Hugging Face interchange", "edsl[hf]", exc) from exc
