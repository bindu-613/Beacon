"""Prove the autouse network guard is actually installed.

If these fail, every "the suite is offline" claim is unfounded — CI runs the
same guard for the whole suite.
"""

from __future__ import annotations

import socket

import httpx
import pytest


def test_outbound_socket_connect_is_blocked() -> None:
    with pytest.raises(RuntimeError, match="network access is disabled in tests"):
        socket.create_connection(("example.com", 80), timeout=1)


def test_raw_socket_connect_is_blocked() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(RuntimeError, match="network access is disabled in tests"):
            sock.connect(("example.com", 80))


def test_httpx_transport_is_blocked() -> None:
    with pytest.raises(RuntimeError, match="network access is disabled in tests"):
        httpx.get("https://example.com", timeout=1)
