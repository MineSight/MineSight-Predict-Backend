from __future__ import annotations

import socket
import sys
import threading


def _loopback_socketpair() -> tuple[socket.socket, socket.socket]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    address = listener.getsockname()
    client_box: dict[str, socket.socket] = {}

    def connect() -> None:
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client.connect(address)
        client_box["client"] = client

    thread = threading.Thread(target=connect, daemon=True)
    thread.start()
    server, _ = listener.accept()
    thread.join()
    listener.close()
    return server, client_box["client"]


def install_windows_socketpair_workaround() -> None:
    """Retry socket.socketpair without Python's peer-address assertion on Windows."""
    if sys.platform != "win32" or getattr(socket.socketpair, "_minesight_compat", False):
        return
    original = socket.socketpair

    def compat(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        except ConnectionError:
            return _loopback_socketpair()

    compat._minesight_compat = True  # type: ignore[attr-defined]
    socket.socketpair = compat  # type: ignore[assignment]
