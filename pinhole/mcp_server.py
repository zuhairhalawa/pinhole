"""MCP server: lets a coding agent ask the graph before it edits a workflow.

Run:  pinhole-mcp            (stdio transport)

Every tool runs one of the fixed queries in queries.py against the committed
store, opened read-only. The agent never writes Cypher and never writes to the graph.
"""
from __future__ import annotations

import os
from pathlib import Path

import relate
try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from . import cli

STORE = Path(os.environ.get("PINHOLE_STORE", cli.DEFAULT_STORE))
mcp = _Server("pinhole")
_db = None


def db():
    global _db
    if _db is None:
        _db = relate.connect(str(STORE), read_only=True)
    return _db


@mcp.tool()
def check_action(uses: str) -> dict:
    """Before adding `uses: owner/action@ref` to a workflow, ask what it brings.

    Returns whether the reference is pinned to a commit, and every moving
    reference (tag or branch) it runs through nested actions, with the path.
    `known: false` means the reference is not in the snapshot: say so, do not guess.
    `complete: false` means some of it could not be read (see `unread`): an empty
    list then does NOT mean there is no moving reference.
    """
    return cli.check_data(db(), uses)


@mcp.tool()
def scan_repo(repo: str) -> dict:
    """List every moving reference a repository's workflows run, at any depth.

    Each row has the workflow, job, line, depth and the path that proves it.
    `fix_yourself` gives the exact pinned line to write. `fix_upstream` lists
    moving references named in another repository's file. A non-empty `unread`
    list means the scan is incomplete.
    """
    return cli.scan_data(db(), repo)


@mcp.tool()
def takeover(action: str, limit: int = 10) -> dict:
    """What is reached if this action's tags are moved to other code.

    Wave 1 is the jobs that run a moving reference to it. Later waves are
    actions whose own repository runs it in a privileged job.
    """
    return cli.takeover_data(db(), action, limit)


@mcp.tool()
def who_runs_tag(uses: str, limit: int = 10) -> dict:
    """Who runs one exact moving reference, such as `owner/action@v4` or an image tag.

    `written_inside` lists the lines in other actions and reusable workflows that
    name it, with the repositories behind each line. `written_in_workflows` lists
    repositories that name it in a workflow file of their own. A pinned reference
    returns empty lists, because it cannot be moved.
    """
    return cli.tag_data(db(), uses, limit)


@mcp.tool()
def summary() -> dict:
    """Headline numbers of the snapshot, and which snapshot this is."""
    return cli.summary_data(db())


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
