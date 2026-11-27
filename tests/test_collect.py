"""The repository list must have no gaps, even when GitHub returns partial pages."""
import urllib.parse

import pytest

from pinhole import collect


class FakeSearch:
    """Pretends to be GitHub search over a known set of repositories."""

    def __init__(self, stars, partial_every=0, drop_forever=False):
        self.repos = sorted(({"full_name": f"o/r{i}", "stargazers_count": s} for i, s in enumerate(stars)),
                            key=lambda r: -r["stargazers_count"])
        self.partial_every, self.drop_forever, self.calls = partial_every, drop_forever, 0

    def rest(self, path):
        self.calls += 1
        params = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
        term = params["q"][0].split()[0].removeprefix("stars:")
        if term.startswith(">="):
            low, high = int(term[2:]), 10**9
        else:
            low, high = map(int, term.split(".."))
        match = [r for r in self.repos if low <= r["stargazers_count"] <= high]
        page = int(params["page"][0])
        items = match[:1000][(page - 1) * 100: page * 100]
        partial = self.partial_every and self.calls % self.partial_every == 0
        if (partial or self.drop_forever) and items:
            return {"total_count": len(match), "incomplete_results": True, "items": items[: len(items) // 3]}
        return {"total_count": len(match), "incomplete_results": False, "items": items}


STARS = [int(400_000 / (1 + i * 0.01)) for i in range(6000)]


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(collect.time, "sleep", lambda _: None)


def names_of_top(n, fake):
    return {r["full_name"] for r in fake.repos[:n]}


def test_top_repos_is_exact():
    fake = FakeSearch(STARS)
    got, bands = collect.top_repos(fake, 3000)
    assert {r["repo"] for r in got} == names_of_top(3000, fake)
    assert all(b["read"] == b["github_total"] <= 1000 for b in bands)


def test_partial_pages_are_asked_again():
    fake = FakeSearch(STARS, partial_every=4)
    got, _ = collect.top_repos(fake, 2000)
    assert {r["repo"] for r in got} == names_of_top(2000, fake)


def test_a_gap_stops_the_run():
    with pytest.raises(RuntimeError):
        collect.top_repos(FakeSearch(STARS, drop_forever=True), 500)


def graphql_client(monkeypatch, answers):
    monkeypatch.setattr(collect, "token", lambda: "test-token")
    client = collect.Client()
    monkeypatch.setattr(client, "_request", lambda url, body=None: answers.pop(0))
    return client


def test_graphql_retries_errors_that_would_leave_holes(monkeypatch):
    client = graphql_client(monkeypatch, [{"data": {"r0": None}, "errors": [{"message": "timeout"}]},
                                          {"data": {"r0": {"ok": 1}}}])
    assert client.graphql("query {}") == {"r0": {"ok": 1}}


def test_graphql_accepts_a_missing_repository(monkeypatch):
    client = graphql_client(monkeypatch, [{"data": {"r0": None}, "errors": [{"type": "NOT_FOUND"}]}])
    assert client.graphql("query {}") == {"r0": None}


def test_graphql_stops_the_run_if_it_keeps_failing(monkeypatch):
    client = graphql_client(monkeypatch, [{"errors": [{"message": "boom"}]}] * 5)
    with pytest.raises(RuntimeError):
        client.graphql("query {}")
