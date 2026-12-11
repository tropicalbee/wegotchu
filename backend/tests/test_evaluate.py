import asyncio

from backend.app.config import Settings
from backend.scripts.evaluate import evaluate_scenario


def test_mock_evaluation_row_has_metrics(tmp_path):
    settings = Settings(_env_file=None, llm_provider="mock", embeddings="mock")
    row = asyncio.run(
        evaluate_scenario(
            "Sarah's weekly sync is running till 18:30", tmp_path / "scenario", settings
        )
    )
    assert row["scenario"].startswith("Sarah")
    assert row["graph_flexibility_coverage"]["total"] > 0
    for side in ("graph", "baseline"):
        assert row[side]["error"] is None
        assert {
            "valid_plan",
            "violation_count",
            "rules",
            "overloaded",
            "model_calls",
            "wall_seconds",
            "error",
        } <= row[side].keys()
