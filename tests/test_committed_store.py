"""The store in data/pinhole is committed, so it must open with the relate-db that pyproject.toml allows.

relate-db 1.5.0 changed the names of the store's marker files and refuses to open a store with the old names
read-only. `pytest` did not notice, because every other test builds its own store. This one opens the committed one.
"""
from pinhole import cli


def test_the_committed_store_opens_read_only_and_gives_the_headline_numbers():
    db = cli.open_store(cli.DEFAULT_STORE)
    try:
        repos = cli.summary_data(db)["repos"]
    finally:
        db.close()
    assert repos["all_own_files_pinned_repos"] == 494
    assert repos["all_own_files_pinned_but_exposed_repos"] == 127
