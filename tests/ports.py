"""A free local port for a test's stand-in server, so tests can run side by side."""

import socket


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def held_port() -> socket.socket:
    """A socket that has a port of its own already, for a server that starts later: by then a port that was only free could be
    somebody else's."""
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    return held
