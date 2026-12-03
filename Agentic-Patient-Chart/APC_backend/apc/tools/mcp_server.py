"""MCP server (Layer D) exposing APC's read-only tools to MCP clients.

Uses the MCP Python SDK v2 (`MCPServer`, formerly FastMCP).

Run over stdio (for Claude Desktop, MCP Inspector, other agents):
    python -m apc.tools.mcp_server
Run over streamable HTTP:
    python -m apc.tools.mcp_server --http      (serves on :8765)

Every tool takes patient_id and is bound to APC_MCP_PATIENT, so one server
process can only ever read one patient. Write tools are deliberately not
exposed over MCP; proposals go through the Chart API so a clinician reviews them.
"""
from __future__ import annotations

import os
import sys

from mcp.server import MCPServer

from apc.agents.context_builder import build_context
from apc.tools.registry import ToolClient

PATIENT = os.getenv("APC_MCP_PATIENT", "P001")
USER = os.getenv("APC_MCP_USER", "mcp-client")

server = MCPServer(name="apc-tools", instructions=(
    "Read-only, patient-scoped tools over a synthetic FHIR record. Not for clinical use."))

_client = ToolClient(PATIENT, USER)
build_context(_client)


@server.tool()
def search_resources(resource_type: str, patient_id: str) -> list[dict]:
    """US Core search (FHIR R4) for the bound patient, e.g. Condition, Observation, MedicationRequest."""
    return _client.call("search_resources", resource_type=resource_type, patient_id=patient_id)


@server.tool()
def lookup_code(code: str) -> dict | None:
    """Look up a SNOMED CT concept (display, semantic tag, parents)."""
    return _client.call("lookup_code", code=code)


@server.tool()
def is_a(code: str, ancestor: str) -> bool:
    """SNOMED CT subsumption: is `code` the same as or a descendant of `ancestor`?"""
    return _client.call("is_a", code=code, ancestor=ancestor)


@server.tool()
def map_code(code: str) -> dict | None:
    """Map a SNOMED CT concept to ICD-10-CM."""
    return _client.call("map_code", code=code)


@server.tool()
def evaluate_measure(measure_id: str, patient_id: str) -> dict:
    """Run a care-gap measure: DM-A1C-POOR, HTN-BP-CONTROL or DM-STATIN."""
    return _client.call("evaluate_measure", measure_id=measure_id, patient_id=patient_id)


@server.tool()
def search_notes(query: str, patient_id: str, k: int = 5) -> list[dict]:
    """Keyword search over the bound patient's notes; returns spans with offsets."""
    return _client.call("search_notes", query=query, patient_id=patient_id, k=k)


if __name__ == "__main__":
    if "--http" in sys.argv:
        server.run("streamable-http", port=8765)
    else:
        server.run()
