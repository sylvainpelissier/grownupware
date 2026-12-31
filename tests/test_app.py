"""Importing the app catches incompatibilities with the Python, PAI or NiceGUI version."""

import asyncio

import pytest


def test_app_imports():
    from grownupware import app  # noqa: F401


def test_session_needs_a_connection():
    from grownupware.session import PanelSession, State

    async def check():
        session = PanelSession()
        assert session.state == State.DISCONNECTED
        with pytest.raises(RuntimeError, match="Not connected"):
            await session.zone(1, "bypass")

    asyncio.run(check())
