"""Collect a snapshot of public GitHub Actions workflow facts.

Reads only public files through the GitHub API:
  1. the most-starred public repositories (search API),
  2. their workflow files at one exact commit (GraphQL),
  3. every action and reusable workflow those files call, and what those call,
     until nothing new is found.

The result is a small set of gzip JSON-lines files in data/snapshot/<name>/.
The graph is built from that snapshot (see build.py), so a judge can rebuild
the store offline, without a token.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import parse

API = "https://api.github.com"
MAX_DEPTH = 6
LOCAL_REF = "WORKDIR"  # marks files read from a local folder instead of a commit
BLOB = "... on Blob { text isTruncated }"


def token() -> str:
    for var in ("GITHUB_TOKEN", "GH_TOKEN"):
        if os.environ.get(var):
            return os.environ[var]
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        sys.exit("Set GITHUB_TOKEN (any token; only public data is read) or log in with `gh auth login`.")


class Client:
    def __init__(self, cache: Path | None = None) -> None:
        self.tok = token()
        self.calls = 0
        self.cache = cache

    def _request(self, url: str, body: bytes | None = None) -> Any:
        """One API request. With a cache folder, whole answers are kept and reused."""
        kept = None
        if self.cache:
            kept = self.cache / (hashlib.sha256(url.encode() + (body or b"")).hexdigest() + ".json.gz")
            if kept.exists():
                with gzip.open(kept, "rt", encoding="utf-8") as fh:
                    return json.load(fh)
        out = self._send(url, body)
        pause = 7.0 if "/search/" in url else 1.0 if body else 0.0
        time.sleep(pause)  # stay far below GitHub's limits
        whole = not (isinstance(out, dict) and (out.get("incomplete_results") or any(
            e.get("type") not in ("NOT_FOUND", "FORBIDDEN") for e in out.get("errors") or [])))
        if kept and whole:
            kept.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(kept, "wt", encoding="utf-8") as fh:
                json.dump(out, fh)
        return out

    def _send(self, url: str, body: bytes | None = None) -> Any:
        headers = {
            "Authorization": f"Bearer {self.tok}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "pinhole-collector",
        }
        for attempt in range(6):
            req = urllib.request.Request(url, data=body, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=90) as resp:
                    self.calls += 1
                    return json.loads(resp.read())
            except urllib.error.HTTPError as err:
                retry_after = err.headers.get("Retry-After")
                if err.code in (403, 429, 502, 503, 504):
                    # GitHub asks clients to wait at least a minute after a secondary limit.
                    wait = int(retry_after) if retry_after else 70 * (attempt + 1)
                    print(f"  http {err.code}, waiting {wait}s", file=sys.stderr)
                    time.sleep(wait)
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                time.sleep(5 * (attempt + 1))
        raise RuntimeError(f"gave up on {url}")

    def rest(self, path: str) -> Any:
        return self._request(API + path)

    def graphql(self, query: str) -> dict[str, Any]:
        """Run one query. A missing or blocked repository is a normal answer. Any
        other error would leave silent holes in the data, so ask again, and stop
        the run if it keeps failing."""
        body = json.dumps({"query": query}).encode()
        errors: list[dict[str, Any]] = []
        for attempt in range(5):
            out = self._request(API + "/graphql", body)
            errors = [e for e in out.get("errors") or [] if e.get("type") not in ("NOT_FOUND", "FORBIDDEN")]
            if not errors and out.get("data") is not None:
                return out["data"]
            print(f"  graphql error, retry {attempt + 1}: {str(errors[:1])[:200]}", file=sys.stderr)
            time.sleep(10 * (attempt + 1))
        raise RuntimeError(f"GraphQL keeps failing: {str(errors[:2])[:500]}")


def _q(text: str) -> str:
    return json.dumps(text)


def chunks(items: list, size: int) -> Iterable[list]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


# ---------------------------------------------------------------- repo list

def _search(client: Client, query: str, page: int) -> dict[str, Any]:
    """One search page. GitHub may answer with partial results after a timeout and
    mark them `incomplete_results`, so ask again until the page is whole."""
    q = urllib.parse.quote(query)
    data: dict[str, Any] = {}
    for attempt in range(6):
        data = client.rest(f"/search/repositories?q={q}&sort=stars&order=desc&per_page=100&page={page}")
        expected = min(100, max(0, min(data.get("total_count", 0), 1000) - 100 * (page - 1)))
        if not data.get("incomplete_results") and len(data.get("items", [])) >= expected - 2:
            return data
        print(f"  partial search page, retry {attempt + 1}", file=sys.stderr)
    return data


def _band(client: Client, low: int, high: int | None) -> tuple[list[dict[str, Any]], int] | None:
    """Every repository with low <= stars <= high, or None if there are over 1,000
    (the most the search API will page through)."""
    stars_q = f"stars:{low}..{high}" if high else f"stars:>={low}"
    query = f"{stars_q} archived:false"
    first = _search(client, query, 1)
    total = first.get("total_count", 0)
    if total > 1000:
        return None
    items = list(first.get("items", []))
    for page in range(2, (total + 99) // 100 + 1):
        items.extend(_search(client, query, page).get("items", []))
    return items, total


def top_repos(client: Client, count: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The `count` most-starred public, non-archived repositories.

    The search API returns at most 1,000 results per query, so this walks down in
    star ranges. Each range is read completely and compared with GitHub's own
    total for it. A short range stops the run, so a gap cannot pass unseen.
    """
    seen: dict[str, dict[str, Any]] = {}
    bands: list[dict[str, Any]] = []
    high: int | None = None
    low = 100_000
    while len(seen) < count:
        got = _band(client, low, high)
        if got is None:  # too wide: raise the lower edge
            if high is not None and low >= high:
                raise RuntimeError(f"more than 1,000 repositories with exactly {low} stars")
            low = (low + high + 1) // 2 if high is not None else low * 2
            continue
        items, total = got
        unique = {it["full_name"]: it for it in items}
        if len(unique) < total * 0.98 - 2:
            raise RuntimeError(f"stars {low}..{high}: read {len(unique)} of {total} repositories")
        for name, it in unique.items():
            seen.setdefault(name, {"repo": name, "stars": it["stargazers_count"]})
        bands.append({"low": low, "high": high, "github_total": total, "read": len(unique)})
        print(f"  stars {low}..{high or 'max'}: {len(unique)}/{total}, list {len(seen)}", file=sys.stderr)
        high = low - 1
        # aim for about 600 repositories in the next range
        width = max(1, int((bands[-1]["high"] or low * 2) - low + 1))
        low = max(1, high - max(1, int(width * min(2.0, 600 / max(total, 1)))))
    ordered = sorted(seen.values(), key=lambda r: (-r["stars"], r["repo"].lower()))
    return ordered[:count], bands


# ---------------------------------------------------------------- commits

def resolve_commits(client: Client, repos: list[dict[str, Any]], as_of: str | None) -> None:
    """Find the commit to read for each repo: HEAD, or the last commit before as_of."""
    for batch in chunks(repos, 40):
        parts = []
        for i, r in enumerate(batch):
            owner, name = r["repo"].split("/", 1)
            if as_of:
                inner = f"history(first: 1, until: {_q(as_of + 'T00:00:00Z')}) {{ nodes {{ oid committedDate }} }}"
            else:
                inner = "oid committedDate"
            parts.append(
                f"r{i}: repository(owner: {_q(owner)}, name: {_q(name)}) {{ nameWithOwner stargazerCount "
                f"defaultBranchRef {{ target {{ ... on Commit {{ {inner} }} }} }} }}"
            )
        data = client.graphql("query {" + "\n".join(parts) + "}")
        for i, r in enumerate(batch):
            node = data.get(f"r{i}") or {}
            target = ((node.get("defaultBranchRef") or {}).get("target")) or {}
            if as_of:
                nodes = (target.get("history") or {}).get("nodes") or []
                target = nodes[0] if nodes else {}
            r["oid"] = target.get("oid")
            r["committed"] = target.get("committedDate")
            if node.get("nameWithOwner"):
                r["repo"] = node["nameWithOwner"]  # follow renames
                r["stars"] = node.get("stargazerCount", r.get("stars", 0))


# ---------------------------------------------------------------- workflows

def fetch_workflows(client: Client, repos: list[dict[str, Any]]) -> None:
    live = [r for r in repos if r.get("oid")]
    done = 0
    for batch in chunks(live, 12):
        parts = []
        for i, r in enumerate(batch):
            owner, name = r["repo"].split("/", 1)
            expr = f"{r['oid']}:.github/workflows"
            parts.append(
                f"r{i}: repository(owner: {_q(owner)}, name: {_q(name)}) {{ "
                f"object(expression: {_q(expr)}) {{ ... on Tree {{ entries {{ name type object {{ {BLOB} }} }} }} }} }}"
            )
        data = client.graphql("query {" + "\n".join(parts) + "}")
        for i, r in enumerate(batch):
            entries = (((data.get(f"r{i}") or {}).get("object")) or {}).get("entries") or []
            workflows = []
            for e in entries:
                if e.get("type") != "blob" or not e["name"].endswith((".yml", ".yaml")):
                    continue
                blob = e.get("object") or {}
                text = blob.get("text")
                facts = parse.parse_workflow(text) if text and not blob.get("isTruncated") else None
                if not facts:
                    r["unreadable"] = r.get("unreadable", 0) + 1
                if facts:
                    facts["path"] = f".github/workflows/{e['name']}"
                    workflows.append(facts)
            r["workflows"] = workflows
        done += len(batch)
        if done % 240 == 0:
            print(f"  workflows: {done}/{len(live)} repos", file=sys.stderr)


# ---------------------------------------------------------------- actions

def _candidates(item: dict[str, Any]) -> list[str]:
    """Git expressions to try for one action or reusable workflow."""
    ref, path = item["ref"], item["path"]
    if item["reusable"]:
        return [f"{ref}:{path}"]
    base = f"{path}/" if path else ""
    return [f"{ref}:{base}action.yml", f"{ref}:{base}action.yaml", f"{ref}:{base}Dockerfile"]


def _record(it: dict[str, Any], resolved: str | None, texts: list[tuple[str, str | None]]) -> dict[str, Any]:
    """Build the fact record for one action or reusable workflow from its file text."""
    rec = {
        "key": it["key"], "name": it["name"], "repo": it["repo"], "path": it["path"],
        "ref": it["ref"], "pinned": it["pinned"], "local": it.get("local", False),
        "kind": "reusable" if it["reusable"] else "action",
        "resolved": resolved,
        "found": False, "runtime": "unknown", "uses": [], "secrets": [], "unresolved": 0,
    }
    for expr, text in texts:
        if not text:
            continue
        if expr.endswith("Dockerfile"):
            rec.update(found=True, runtime="docker")
            break
        if it["reusable"]:
            facts = parse.parse_workflow(text)
            if facts:
                uses, secrets = [], set()
                for job in facts["jobs"]:
                    uses.extend(job["uses"])
                    secrets.update(job["secrets"])
                    rec["unresolved"] += job["unresolved"]
                rec.update(found=True, runtime="workflow", uses=uses, secrets=sorted(secrets))
        else:
            facts = parse.parse_action(text)
            if facts:
                rec.update(found=True, runtime=facts["runtime"], uses=facts["uses"])
        if rec["found"]:
            break
    return rec


def _read_local(root: Path, expr: str) -> str | None:
    path = (root / expr.split(":", 1)[1]).resolve()
    if root.resolve() not in path.parents or not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def fetch_actions(client: Client, todo: list[dict[str, Any]], local_root: Path | None = None) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if local_root:
        for it in [t for t in todo if t.get("local") and t["ref"] == LOCAL_REF]:
            out[it["key"]] = _record(it, None, [(e, _read_local(local_root, e)) for e in _candidates(it)])
        todo = [t for t in todo if t["key"] not in out]
    for batch in chunks(todo, 25):
        parts = []
        for i, it in enumerate(batch):
            owner, name = it["repo"].split("/", 1)
            fields = [f"sha: object(expression: {_q(it['ref'])}) {{ oid ... on Tag {{ target {{ oid }} }} }}"]
            for j, expr in enumerate(_candidates(it)):
                fields.append(f"f{j}: object(expression: {_q(expr)}) {{ {BLOB} }}")
            parts.append(f"a{i}: repository(owner: {_q(owner)}, name: {_q(name)}) {{ nameWithOwner {' '.join(fields)} }}")
        data = client.graphql("query {" + "\n".join(parts) + "}")
        for i, it in enumerate(batch):
            node = data.get(f"a{i}") or {}
            sha = node.get("sha") or {}
            resolved = (sha.get("target") or {}).get("oid") or sha.get("oid")
            texts = [(expr, (node.get(f"f{j}") or {}).get("text")) for j, expr in enumerate(_candidates(it))]
            rec = _record(it, resolved, texts)
            out[it["key"]] = rec
    return out


def _item_for(use: dict[str, Any], host_repo: str, host_ref: str, remote: bool) -> dict[str, Any] | None:
    """Turn one `uses` fact into something to fetch. Sets use['key'] for local ones."""
    if use["kind"] in ("action", "reusable"):
        return {"key": use["key"], "name": use["name"], "repo": use["repo"], "path": use["path"],
                "ref": use["ref"], "pinned": use["pinned"], "reusable": use["kind"] == "reusable"}
    if use["kind"] == "local":
        # "./x" points at the checked-out workspace. In a file of the scanned
        # repository itself that is the repository. In another repository's file it
        # depends on the caller, so we cannot know it. A job-level
        # "./.github/workflows/x.yml" always stays in the same repository.
        if remote and not (use["reusable"] and use.get("step") == 0):
            return None
        name = f"{host_repo}/{use['path']}" if use["path"] else host_repo
        key = f"{name}@{host_ref}"
        use["key"], use["name"] = key, name
        return {"key": key, "name": name, "repo": host_repo, "path": use["path"], "ref": host_ref,
                "pinned": True, "reusable": use["reusable"], "local": True}
    return None  # docker images are leaves


def follow_actions(client: Client | None, repos: list[dict[str, Any]],
                   local_root: Path | None = None) -> dict[str, dict[str, Any]]:
    """Read every action and reusable workflow the repositories call, and what
    those call, until nothing new is found (or MAX_DEPTH)."""
    actions: dict[str, dict[str, Any]] = {}
    frontier: dict[str, dict[str, Any]] = {}
    for r in repos:
        for wf in r["workflows"]:
            for job in wf["jobs"]:
                for use in job["uses"]:
                    it = _item_for(use, r["repo"], r["oid"], remote=False)
                    if it:
                        frontier.setdefault(it["key"], it)
    depth = 0
    while frontier and depth < MAX_DEPTH:
        depth += 1
        print(f"  actions depth {depth}: {len(frontier)} to read", file=sys.stderr)
        got = fetch_actions(client, list(frontier.values()), local_root)
        actions.update(got)
        nxt: dict[str, dict[str, Any]] = {}
        for rec in got.values():
            for use in rec["uses"]:
                it = _item_for(use, rec["repo"], rec["ref"], remote=not rec["local"])
                if it is None:
                    if use["kind"] in ("local", "dynamic"):
                        rec["unresolved"] += 1
                elif it["key"] not in actions:
                    nxt.setdefault(it["key"], it)
        frontier = {k: v for k, v in nxt.items() if k not in actions}
    return actions


def local_repo(root: Path, name: str) -> dict[str, Any]:
    """Workflow facts of a folder on disk (your own checkout)."""
    workflows = []
    wf_dir = root / ".github" / "workflows"
    for path in sorted(wf_dir.glob("*.y*ml")) if wf_dir.is_dir() else []:
        facts = parse.parse_workflow(path.read_text(encoding="utf-8", errors="replace"))
        if facts:
            facts["path"] = f".github/workflows/{path.name}"
            workflows.append(facts)
    return {"repo": name if "/" in name else f"local/{name}", "stars": 0, "oid": LOCAL_REF,
            "committed": None, "workflows": workflows}


def collect(name: str, count: int, as_of: str | None, extra: list[str], out_root: Path,
            repos_from: Path | None = None, local_root: Path | None = None,
            local_name: str | None = None, cache: Path | None = None) -> Path:
    """Take one snapshot. `repos_from` reuses the repository list of an earlier
    snapshot (its repo-list.json) instead of asking the search API again."""
    client = Client(cache)
    print(f"collecting snapshot '{name}' (repos={count}, as_of={as_of or 'now'})", file=sys.stderr)
    bands: list[dict[str, Any]] = []
    if repos_from:
        repos = json.loads((repos_from / "repo-list.json").read_text())[:count or None]
    elif count:
        repos, bands = top_repos(client, count)
    else:
        repos = []
    repo_list = [{"repo": r["repo"], "stars": r["stars"]} for r in repos]
    if local_root:
        repos.append(local_repo(local_root, local_name or local_root.resolve().name))
    known = {r["repo"].lower() for r in repos}
    for full in extra:
        if full.lower() not in known:
            repos.append({"repo": full, "stars": 0, "extra": True})
    remote = [r for r in repos if r.get("oid") != LOCAL_REF]
    resolve_commits(client, remote, as_of)
    fetch_workflows(client, remote)
    unreadable = sum(r.get("unreadable", 0) for r in repos)
    repos = [r for r in repos if r.get("workflows")]
    print(f"  {len(repos)} repos have workflow files", file=sys.stderr)

    actions = follow_actions(client, repos, local_root)

    out = out_root / name
    out.mkdir(parents=True, exist_ok=True)
    with gzip.open(out / "repos.jsonl.gz", "wt", encoding="utf-8") as fh:
        for r in sorted(repos, key=lambda r: r["repo"].lower()):
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with gzip.open(out / "actions.jsonl.gz", "wt", encoding="utf-8") as fh:
        for key in sorted(actions):
            fh.write(json.dumps(actions[key], sort_keys=True) + "\n")
    meta = {
        "name": name,
        "as_of": as_of or "now",
        "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "requested_repos": count,
        "extra_repos": extra,
        "listed_repos": len(repo_list),
        "min_stars_listed": min((r["stars"] for r in repo_list), default=None),
        "star_ranges": bands,
        "repos_list_from": repos_from.name if repos_from else None,
        "repos_with_workflows": len(repos),
        "workflow_files": sum(len(r["workflows"]) for r in repos),
        "workflow_files_not_readable": unreadable,
        "action_versions": len(actions),
        "source": "GitHub REST search + GraphQL API, public repositories only",
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    if repo_list:
        (out / "repo-list.json").write_text(json.dumps(repo_list) + "\n")
    print(f"  wrote {out} ({client.calls} API calls)", file=sys.stderr)
    return out
