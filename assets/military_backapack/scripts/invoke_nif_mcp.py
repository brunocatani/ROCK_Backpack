from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import json
from pathlib import Path

from mcp_client import call_tool, failure_reason


DEFAULT_SERVER = Path(r"F:\fo4dev\devtools\nif_mcp\server.py")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Invoke a tool on the workspace-authoritative nif_mcp server."
    )
    parser.add_argument("tool")
    arguments = parser.add_mutually_exclusive_group()
    arguments.add_argument(
        "--arguments",
        help="Tool arguments as a JSON object.",
    )
    arguments.add_argument(
        "--arguments-base64",
        help="Tool arguments as Base64-encoded UTF-8 JSON.",
    )
    parser.add_argument(
        "--server",
        type=Path,
        default=DEFAULT_SERVER,
    )
    options = parser.parse_args()

    server = options.server.resolve()
    if not server.is_file():
        parser.error(f"nif_mcp server not found: {server}")

    argument_text = options.arguments or "{}"
    if options.arguments_base64 is not None:
        try:
            argument_text = base64.b64decode(
                options.arguments_base64,
                validate=True,
            ).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError) as error:
            parser.error(f"--arguments-base64 is invalid: {error}")
    tool_arguments = json.loads(argument_text)
    if not isinstance(tool_arguments, dict):
        parser.error("--arguments must decode to a JSON object")

    result = asyncio.run(call_tool(server, options.tool, tool_arguments))
    print(json.dumps(result, indent=2))
    return 1 if failure_reason(result) else 0


if __name__ == "__main__":
    raise SystemExit(main())
