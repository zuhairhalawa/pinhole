"""A copy installed from a wheel has the code but not data/: the commands that need the snapshot must say so.

The wheel holds the `pinhole` package only. The store and the snapshots are files of the repository, so in an
installed copy `cli.DEFAULT_STORE` and `cli.SNAPSHOTS` point at folders that do not exist.
"""
import pytest

from pinhole import cli


@pytest.fixture
def installed_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "DEFAULT_STORE", tmp_path / "data" / "pinhole")
    monkeypatch.setattr(cli, "SNAPSHOTS", tmp_path / "data" / "snapshot")
    return tmp_path


@pytest.mark.parametrize("argv", [
    ["summary"], ["check", "actions/checkout@v4"], ["tag", "actions/checkout@v4"], ["takeover", "actions/cache"],
    ["hubs"], ["query", "RETURN 1"], ["backtest"], ["build"], ["export-web"],
])
def test_commands_that_need_the_snapshot_say_where_it_is(installed_copy, argv):
    with pytest.raises(SystemExit) as stop:
        cli.main(argv)
    message = str(stop.value)
    assert "github.com/zuhairhalawa/pinhole" in message
    assert "pinhole scan --path" in message
    assert "Traceback" not in message


def test_a_store_the_user_named_keeps_its_own_message(installed_copy):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--store", str(installed_copy / "mine.rl"), "summary"])
    assert "Store not found" in str(stop.value) and "pinhole build" in str(stop.value)


def test_a_missing_snapshot_name_is_reported_by_name(tmp_path):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--store", str(tmp_path / "x.rl"), "build", "--snapshot", "1999-01-01"])
    assert "Snapshot not found" in str(stop.value) and "1999-01-01" in str(stop.value)
