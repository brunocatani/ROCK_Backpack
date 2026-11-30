from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@asynccontextmanager
async def open_session(server: Path) -> AsyncIterator[ClientSession]:
    parameters = StdioServerParameters(
        command="python",
        args=[str(server)],
        cwd=server.parent,
        env=dict(os.environ),
    )
    async with stdio_client(parameters) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            yield session


async def call_tool(
    server: Path,
    tool: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    async with open_session(server) as session:
        result = await session.call_tool(tool, arguments)
        return result.model_dump(mode="json")


def _decode_nested_json(value: Any) -> Any:
    for _ in range(4):
        if not isinstance(value, str):
            break
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            break
    if isinstance(value, dict) and set(value) == {"result"}:
        return _decode_nested_json(value["result"])
    return value


def extract_payload(result: dict[str, Any]) -> Any:
    structured = result.get("structuredContent")
    if structured is not None:
        decoded = _decode_nested_json(structured)
        if decoded not in ({}, None):
            return decoded

    for item in result.get("content", []):
        if item.get("type") != "text":
            continue
        decoded = _decode_nested_json(item.get("text", ""))
        if decoded != "":
            return decoded
    return None


def failure_reason(result: dict[str, Any]) -> str | None:
    if result.get("isError"):
        return "MCP marked the tool call as an error"

    payload = extract_payload(result)
    if not isinstance(payload, dict):
        return None
    if payload.get("ok") is False:
        return str(payload.get("error", "tool returned ok=false"))
    status = str(payload.get("status", "")).lower()
    if status in {"error", "failed", "failure"}:
        return str(payload.get("error", payload.get("message", status)))
    if "error" in payload and status != "success":
        return str(payload["error"])
    return None
