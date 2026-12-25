"""Lets a coding agent run the whole loop. Start it with: uv run python -m rawi.mcp_server"""
from mcp.server import MCPServer

from .sdk import Rawi

server = MCPServer("rawi")
rawi = Rawi()


@server.tool()
def list_everything() -> dict:
    """List datasets, models, recent jobs and deployments with their ids."""
    return rawi.overview()


@server.tool()
def draft_transcripts(dataset_id: str, model_id: str = "base") -> str:
    """Write draft transcripts for clips nobody has reviewed. Returns a job id."""
    return rawi.label(dataset_id, model_id)


@server.tool()
def clips_to_review(dataset_id: str, limit: int = 10) -> list:
    """Clips that need a person, least certain first."""
    return [{k: c[k] for k in ("id", "draft", "confidence", "seconds")} for c in rawi.clips(dataset_id, status="review", limit=limit)]


@server.tool()
def run_benchmark(name: str, dataset_id: str, model_ids: list[str]) -> str:
    """Compare models on the reviewed test clips. The first model is the baseline. Returns a job id."""
    return rawi.benchmark(name, dataset_id, model_ids)


@server.tool()
def train_model(name: str, dataset_id: str, recipe: str = "contextual", epochs: int = 2) -> str:
    """Train an adapter. recipe is contextual or standard. Returns a job id."""
    return rawi.train(name, dataset_id, recipe, epochs)


@server.tool()
def job_status(job_id: str) -> dict:
    """Status, progress and result of a job."""
    return rawi.job(job_id)


@server.tool()
def deploy_model(name: str, model_id: str) -> dict:
    """Put a model behind an API. The key in the answer is shown only once."""
    return rawi.deploy(name, model_id)


if __name__ == "__main__":
    server.run()
