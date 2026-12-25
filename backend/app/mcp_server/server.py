"""Optional read-only MCP server wrapper exposing analyze_workflow, propose_patch, run_replay.

Deliberately contains no approve, apply, reject or rollback tools so an AI assistant can never
approve or apply a change. Approve/apply exist only in the human UI/API.
"""

from __future__ import annotations

from app.config import Settings, load_settings
from app.models.replay import AnalyzeRequest, PatchProposalRequest
from app.services import EntropyAIService


def build_read_only_server(settings: Settings | None = None):
    """Build a FastMCP server with the three read-only EntropyAI tools."""
    from mcp.server.fastmcp import FastMCP

    settings = settings or load_settings()
    service = EntropyAIService(settings)
    server = FastMCP("entropyai-readonly")

    @server.tool()
    def analyze_workflow(workflow_id: str) -> dict:
        """Analyze a workflow and return findings and Debt Score (redacted data only)."""
        analysis = service.analyze(AnalyzeRequest(workflow_id=workflow_id))
        return analysis.model_dump()

    @server.tool()
    def propose_patch_tool(workflow_id: str, strategy: str = "consolidate") -> dict:
        """Propose a patch as ops (estimated results are not tested)."""
        proposal = service.propose_patch(
            PatchProposalRequest(workflow_id=workflow_id, strategy=strategy)
        )
        return proposal.model_dump()

    @server.tool()
    def run_replay(patch_id: str, split: str = "all") -> dict:
        """Replay a stored patch against fixtures in mock mode and return per-fixture results."""
        run = service.start_replay_run(patch_id, split=split, mode="mock")
        final = service.execute_replay_run(run.run_id)
        return final.model_dump()

    return server


if __name__ == "__main__":  # pragma: no cover
    build_read_only_server().run()
