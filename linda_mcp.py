#!/usr/bin/env python3
"""Linda's tools over MCP (stdio) for Telegram's Dictator or any MCP client. See linda/channels/mcp_server.py
and docs/dictator/linda.md. Run it with the project's venv python and its full path, from any folder."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from linda.channels.mcp_server import main  # noqa: E402

if __name__ == "__main__":
    main()
