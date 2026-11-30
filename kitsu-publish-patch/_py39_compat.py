"""Studio patch (kitsu 1.2.7-studio.1): make `import gazu` work in hosts running Python < 3.10.

gazu imports socketio -> engineio -> aiohttp -> yarl. The yarl shipped with the AYON launcher uses Python 3.10+
syntax (`str | None`), so in Substance Painter 9.x (Python 3.9) `import gazu` raises TypeError and the Kitsu
collector stops the whole publish. gazu only needs socketio for real-time event listening, which publishing
never uses, so when the real package cannot be imported we register a small stub in its place. All REST calls
(log in, comments, previews) keep working.
"""
import sys


class _SocketIOUnavailable:
    def __init__(self, *args, **kwargs):
        raise RuntimeError(
            "python-socketio is not importable in this Python {}.{}; Kitsu event "
            "listening is unavailable here (publishing is not affected).".format(*sys.version_info[:2])
        )


def install():
    if sys.version_info >= (3, 10) or "socketio" in sys.modules:
        return False
    try:
        import socketio  # noqa: F401
        return False
    except Exception:
        pass
    # drop half-imported modules from the failed attempt
    for name in list(sys.modules):
        if name.split(".")[0] in ("socketio", "engineio", "aiohttp", "yarl"):
            del sys.modules[name]
    import types

    stub = types.ModuleType("socketio")
    stub.Client = _SocketIOUnavailable
    stub.AsyncClient = _SocketIOUnavailable
    stub.ClientNamespace = object
    stub.AsyncClientNamespace = object
    stub.__ayon_kitsu_stub__ = True
    sys.modules["socketio"] = stub
    return True
