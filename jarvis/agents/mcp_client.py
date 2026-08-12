"""
MCP (Model Context Protocol) Adapter — universal agent-tool interoperability.

Implements a lightweight MCP client that speaks JSON-RPC 2.0 over stdio or SSE.
Lets JARVIS connect to ANY MCP-compatible tool server (filesystem, GitHub, DB, etc.)
without writing custom integrations.

Spec: https://modelcontextprotocol.io/

Provides:
  MCPClient     — connect to an MCP server via stdio subprocess or SSE URL.
  list_tools()  — discover available tools from a server.
  call_tool()   — invoke a tool by name with arguments.
  MCPRegistry   — manage multiple MCP server connections.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

log = logging.getLogger(__name__)

# ═══════════════════════════════════════════════════════════════════
# JSON-RPC 2.0 helpers
# ═══════════════════════════════════════════════════════════════════

_RPC_VERSION = "2.0"
_MSG_ID = 0


def _next_id() -> int:
    global _MSG_ID
    _MSG_ID += 1
    return _MSG_ID


def _make_request(method: str, params: dict | None = None) -> bytes:
    msg = {"jsonrpc": _RPC_VERSION, "id": _next_id(), "method": method}
    if params:
        msg["params"] = params
    return (json.dumps(msg) + "\n").encode("utf-8")


def _parse_response(data: str) -> dict:
    """Parse a JSON-RPC 2.0 response."""
    parsed = json.loads(data)
    if "error" in parsed:
        err = parsed["error"]
        raise MCPError(err.get("message", "Unknown MCP error"), err.get("code", -1))
    return parsed.get("result", {})


class MCPError(Exception):
    """Error from an MCP server."""
    def __init__(self, message: str, code: int = -1):
        super().__init__(message)
        self.code = code


# ═══════════════════════════════════════════════════════════════════
# MCP TOOL DESCRIPTOR
# ═══════════════════════════════════════════════════════════════════

@dataclass(slots=True)
class MCPTool:
    """Descriptor for a tool exposed by an MCP server."""
    name: str
    description: str = ""
    input_schema: dict = field(default_factory=dict)
    server_name: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "server": self.server_name,
        }


# ═══════════════════════════════════════════════════════════════════
# MCP CLIENT (stdio transport)
# ═══════════════════════════════════════════════════════════════════

class MCPClient:
    """
    Connects to a single MCP server over stdio (subprocess).

    Usage:
        client = MCPClient("filesystem", ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/tmp"])
        await client.connect()
        tools = await client.list_tools()
        result = await client.call_tool("read_file", {"path": "/tmp/foo.txt"})
        await client.close()
    """

    def __init__(
        self,
        name: str,
        command: list[str],
        *,
        env: dict[str, str] | None = None,
        timeout: float = 30.0,
    ):
        self.name = name
        self._command = command
        self._env = {**os.environ, **(env or {})}
        self._timeout = timeout
        self._process: asyncio.subprocess.Process | None = None
        self._tools: list[MCPTool] = []
        self._initialized = False

    async def connect(self):
        """Start the MCP server subprocess and initialize."""
        self._process = await asyncio.create_subprocess_exec(
            *self._command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self._env,
        )
        # Send initialize request
        await self._send("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "jarvis", "version": "1.0.0"},
        })
        # Send initialized notification
        notif = json.dumps({
            "jsonrpc": _RPC_VERSION, "method": "notifications/initialized"
        }) + "\n"
        self._process.stdin.write(notif.encode("utf-8"))
        await self._process.stdin.drain()
        self._initialized = True
        log.info("MCP client '%s' connected", self.name)

    async def list_tools(self) -> list[MCPTool]:
        """Discover available tools from the server."""
        if not self._initialized:
            raise MCPError("Client not initialized — call connect() first")
        result = await self._send("tools/list")
        self._tools = [
            MCPTool(
                name=t["name"],
                description=t.get("description", ""),
                input_schema=t.get("inputSchema", {}),
                server_name=self.name,
            )
            for t in result.get("tools", [])
        ]
        return self._tools

    async def call_tool(self, tool_name: str, arguments: dict | None = None) -> Any:
        """Invoke a tool on the server."""
        if not self._initialized:
            raise MCPError("Client not initialized")
        result = await self._send("tools/call", {
            "name": tool_name,
            "arguments": arguments or {},
        })
        # MCP returns content as a list of content blocks
        content = result.get("content", [])
        if len(content) == 1 and content[0].get("type") == "text":
            return content[0]["text"]
        return content

    async def close(self):
        """Shut down the MCP server subprocess."""
        if self._process and self._process.returncode is None:
            self._process.stdin.close()
            try:
                await asyncio.wait_for(self._process.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                self._process.kill()
                await self._process.wait()
        self._initialized = False
        log.info("MCP client '%s' closed", self.name)

    async def _send(self, method: str, params: dict | None = None) -> dict:
        """Send a JSON-RPC request and wait for the response."""
        if not self._process or self._process.returncode is not None:
            raise MCPError("Server process not running")

        request = _make_request(method, params)
        self._process.stdin.write(request)
        await self._process.stdin.drain()

        try:
            raw = await asyncio.wait_for(
                self._process.stdout.readline(), timeout=self._timeout
            )
        except asyncio.TimeoutError:
            raise MCPError(f"Timeout waiting for response to {method}")

        if not raw:
            raise MCPError("Server closed connection")

        return _parse_response(raw.decode("utf-8"))


# ═══════════════════════════════════════════════════════════════════
# MCP REGISTRY (manage multiple servers)
# ═══════════════════════════════════════════════════════════════════

@dataclass(slots=True)
class ServerConfig:
    """Configuration for an MCP server."""
    name: str
    command: list[str]
    env: dict[str, str] = field(default_factory=dict)
    enabled: bool = True


class MCPRegistry:
    """
    Manages multiple MCP server connections.

    Load server configs from a JSON file (compatible with Claude Desktop format):
    {
      "mcpServers": {
        "filesystem": {
          "command": "npx",
          "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
          "env": {}
        }
      }
    }
    """

    def __init__(self):
        self._clients: dict[str, MCPClient] = {}
        self._configs: dict[str, ServerConfig] = {}

    def load_config(self, config_path: str):
        """Load MCP server configurations from a JSON file."""
        try:
            with open(config_path) as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            log.warning("Failed to load MCP config from %s: %s", config_path, e)
            return

        servers = data.get("mcpServers", {})
        for name, cfg in servers.items():
            cmd = cfg.get("command", "")
            args = cfg.get("args", [])
            if not cmd:
                continue
            self._configs[name] = ServerConfig(
                name=name,
                command=[cmd] + args,
                env=cfg.get("env", {}),
                enabled=cfg.get("enabled", True),
            )
        log.info("Loaded %d MCP server configs", len(self._configs))

    def add_server(self, config: ServerConfig):
        """Programmatically add a server config."""
        self._configs[config.name] = config

    async def connect(self, name: str) -> MCPClient:
        """Connect to a specific MCP server."""
        if name in self._clients:
            return self._clients[name]

        cfg = self._configs.get(name)
        if not cfg or not cfg.enabled:
            raise MCPError(f"No enabled config for server '{name}'")

        client = MCPClient(name, cfg.command, env=cfg.env)
        await client.connect()
        self._clients[name] = client
        return client

    async def connect_all(self):
        """Connect to all enabled servers."""
        for name, cfg in self._configs.items():
            if cfg.enabled and name not in self._clients:
                try:
                    await self.connect(name)
                except Exception as e:
                    log.warning("Failed to connect MCP server '%s': %s", name, e)

    async def list_all_tools(self) -> list[MCPTool]:
        """List tools from all connected servers."""
        all_tools: list[MCPTool] = []
        for client in self._clients.values():
            try:
                tools = await client.list_tools()
                all_tools.extend(tools)
            except Exception as e:
                log.warning("Failed to list tools from '%s': %s", client.name, e)
        return all_tools

    async def call_tool(self, server_name: str, tool_name: str, arguments: dict | None = None):
        """Call a tool on a specific server."""
        client = self._clients.get(server_name)
        if not client:
            # Try to connect on-demand
            client = await self.connect(server_name)
        return await client.call_tool(tool_name, arguments)

    async def close_all(self):
        """Shut down all MCP server connections."""
        for client in self._clients.values():
            await client.close()
        self._clients.clear()

    @property
    def connected_servers(self) -> list[str]:
        return list(self._clients.keys())

    @property
    def available_servers(self) -> list[str]:
        return [n for n, c in self._configs.items() if c.enabled]
