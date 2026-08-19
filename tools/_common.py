"""Shared path resolution for the standalone tools.

Keeps every script runnable from any working directory: paths are resolved
relative to this file rather than the shell's cwd.
"""
import json
import pathlib

TOOLS = pathlib.Path(__file__).resolve().parent
ROOT = TOOLS.parent
CONFIG = TOOLS / "devices.json"
CODES = TOOLS / "codes.json"


def load_config() -> dict:
    """Load devices.json, with a useful message when it is missing."""
    if not CONFIG.exists():
        raise SystemExit(
            f"{CONFIG} not found.\n"
            f"Copy {TOOLS / 'devices.example.json'} to devices.json and fill in "
            "your hub's IP, device ID and local key."
        )
    return json.loads(CONFIG.read_text())
