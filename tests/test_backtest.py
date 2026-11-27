"""The headline claim about March 2025, checked against the committed snapshot."""
import relate

from pinhole import backtest, build, cli


def test_graph_finds_the_2025_chain(tmp_path):
    store = tmp_path / "2025.rl"
    build.build(cli.SNAPSHOTS / "2025-03-10", store, quiet=True)
    db = relate.connect(str(store), read_only=True)
    result = backtest.run(db)
    assert backtest.passed(result), result
    first, second, third = result["links"]
    assert "PAT_TOKEN" in first["secrets"] and first["path"][-1] == "reviewdog/action-setup@v1"
    assert second["path"][-1].startswith("tj-actions/eslint-changed-files@")
    assert third["repo"] == "coinbase/agentkit"
    assert result["start_named_in_target_workflows"] == 0
    db.close()
