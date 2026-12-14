"""Platform adapters for messaging integrations (receive, send, auth, media)."""

from importlib import import_module

# Shared web helpers do not need messaging transports or conversation state.
_EXPORTS = {"BasePlatformAdapter": ".base", "MessageEvent": ".event", "SendResult": ".base"}
__all__ = list(_EXPORTS)


def __getattr__(name):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(module, __name__), name)
