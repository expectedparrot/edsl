"""Load optional provider clients only for operations that use their SDKs."""

from importlib import import_module
from types import ModuleType

from .exceptions import InferenceServiceDependencyError


def load_sdk(module: str, service: str) -> ModuleType:
    """Import an SDK at its use site, preserving a useful installation error."""
    try:
        return import_module(module)
    except ImportError as exc:
        from ..utilities.optional_packages import install_command

        raise InferenceServiceDependencyError(
            f"The {service!r} provider operation requires {module!r}: {exc}. "
            f"Install provider SDKs with: {install_command('edsl[inference]')}\n"
            "Creating and submitting models to Expected Parrot does not require provider SDKs."
        ) from exc
