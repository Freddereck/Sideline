"""Product branding for Sideline (EM 2026 advisor)."""

from __future__ import annotations

import os
import sys

APP_NAME = "Sideline"
APP_TAGLINE = "advisor for Esports Manager 2026"
APP_VERSION = "0.4.0"
DEVELOPER = "mderick.dev"
DEVELOPER_URL = "https://mderick.dev"
CREDIT = f"developed by {DEVELOPER}"

# Quiet modes must not print banners (overlay parses stdout as JSON).
_QUIET_COMMANDS = frozenset({"json", "state", "ack-chat", "slots", "market"})

_BANNER = r"""
  ____  _     _      _ _
 / ___|(_) __| | ___| (_)_ __   ___
 \___ \| |/ _` |/ _ \ | | '_ \ / _ \
  ___) | | (_| |  __/ | | | | |  __/
 |____/|_|\__,_|\___|_|_|_| |_|\___|
"""


def _use_color() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return sys.stdout.isatty()


def _c(code: str, text: str) -> str:
    if not _use_color():
        return text
    return f"\033[{code}m{text}\033[0m"


def print_banner(*, version: bool = True) -> None:
    """Pretty console tag — human CLI only."""
    green = "38;2;46;200;148"
    dim = "38;2;140;150;165"
    white = "38;2;236;242;248"
    lines = [ln.rstrip() for ln in _BANNER.strip("\n").splitlines()]
    print()
    for ln in lines:
        print(_c(green, ln))
    meta = f"  {APP_NAME}"
    if version:
        meta += f"  v{APP_VERSION}"
    meta += f"  ·  {APP_TAGLINE}"
    print(_c(white, meta))
    print(_c(dim, f"  {CREDIT}  ·  {DEVELOPER_URL}"))
    print(_c(dim, "  " + "─" * 52))
    print()


def should_show_banner(command: str | None) -> bool:
    return (command or "all") not in _QUIET_COMMANDS
