"""Domain tests must not touch the network or the filesystem: both are switched off here."""

import builtins
import io
import os
import socket

import pytest


def _forbidden(*_: object, **__: object) -> None:
    raise AssertionError("domain code must not do I/O (network or filesystem)")


@pytest.fixture(autouse=True)
def no_io(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "socket", _forbidden)
    monkeypatch.setattr(socket, "create_connection", _forbidden)
    monkeypatch.setattr(builtins, "open", _forbidden)
    monkeypatch.setattr(io, "open", _forbidden)
    monkeypatch.setattr(os, "open", _forbidden)
    monkeypatch.setattr(os, "listdir", _forbidden)
    monkeypatch.setattr(os, "scandir", _forbidden)
