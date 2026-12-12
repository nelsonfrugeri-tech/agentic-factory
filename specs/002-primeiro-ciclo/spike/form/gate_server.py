"""Spike T1/Q1: MCP server with one elicitation tool. Fail-closed: only an explicit
'accept' with valid values returns status=confirmed. Everything else returns not_confirmed."""
import json
import os
from typing import Literal

from typing import Annotated

from mcp.server.mcpserver import AcceptedElicitation, Context, Elicit, ElicitationResult, MCPServer, Resolve
from pydantic import BaseModel, Field

LOG = os.environ.get("GATE_SPIKE_LOG", "gate_server.log.jsonl")
mcp = MCPServer("gate-spike")


class Gates(BaseModel):
    review_gate: Literal["manual", "auto"] = Field(description="Review gate")
    uat_gate: Literal["manual", "auto"] = Field(description="UAT gate")


def _log(event: dict) -> None:
    with open(LOG, "a") as f:
        f.write(json.dumps(event) + "\n")


def _not_confirmed(reason: str) -> str:
    return json.dumps({"status": "not_confirmed", "reason": reason})


def ask_gates() -> Elicit[Gates]:
    return Elicit("Choose gates for this run", Gates)


@mcp.tool()
async def request_gates(
    ctx: Context, outcome: Annotated[ElicitationResult[Gates], Resolve(ask_gates)]
) -> str:
    """Ask the person to choose review_gate and uat_gate (manual or auto). Resolver (InputRequired) path."""
    cp = ctx.request_context.session.client_params
    _log({"event": "call_resolve", "client": cp.client_info.model_dump() if cp else None,
          "protocol": cp.protocol_version if cp else None,
          "capabilities": cp.capabilities.model_dump(exclude_none=True) if cp else None,
          "action": outcome.action})
    if not isinstance(outcome, AcceptedElicitation):
        return _not_confirmed(f"person_{outcome.action}")
    out = {"status": "confirmed", "review_gate": outcome.data.review_gate, "uat_gate": outcome.data.uat_gate}
    _log({"event": "result", **out})
    return json.dumps(out)


@mcp.tool()
async def request_gates_backchannel(ctx: Context) -> str:
    """Ask the person to choose review_gate and uat_gate (manual or auto)."""
    session = ctx.request_context.session
    cp = session.client_params
    caps = cp.capabilities.model_dump(exclude_none=True) if cp else None
    _log({"event": "call", "client": cp.client_info.model_dump() if cp else None,
          "protocol": cp.protocol_version if cp else None, "capabilities": caps})
    if not caps or "elicitation" not in caps:
        _log({"event": "result", "status": "not_confirmed", "reason": "no_elicitation_capability"})
        return _not_confirmed("client_without_elicitation_capability")
    try:
        res = await ctx.elicit("Choose gates for this run", Gates)
    except Exception as exc:  # noqa: BLE001 - any failure must fail closed
        _log({"event": "result", "status": "not_confirmed", "reason": f"error:{type(exc).__name__}:{exc}"})
        return _not_confirmed(f"elicitation_error:{type(exc).__name__}")
    _log({"event": "elicit_action", "action": res.action})
    if res.action != "accept":
        return _not_confirmed(f"person_{res.action}")
    out = {"status": "confirmed", "review_gate": res.data.review_gate, "uat_gate": res.data.uat_gate}
    _log({"event": "result", **out})
    return json.dumps(out)


if __name__ == "__main__":
    mcp.run("stdio")
