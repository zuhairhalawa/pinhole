"""Turn workflow and action YAML text into plain facts.

Nothing here talks to the network or to Relate. The functions take YAML text
and return small dicts, so they are easy to test.
"""
from __future__ import annotations

import re
from typing import Any

import yaml

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
DIGEST_RE = re.compile(r"@sha256:[0-9a-f]{64}$")
SECRET_RE = re.compile(r"secrets\.([A-Za-z_][A-Za-z0-9_]*)")
# owner/repo[/path]@ref
USES_RE = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)((?:/[^@]+)?)@(.+)$")

WRITE_SCOPES = (
    "contents", "packages", "actions", "id-token", "deployments",
    "pull-requests", "issues", "security-events", "pages", "attestations",
)


class _LineLoader(yaml.SafeLoader):
    """SafeLoader that remembers the line of every mapping."""


def _construct_mapping(loader: _LineLoader, node: yaml.MappingNode, deep: bool = False):
    mapping = yaml.SafeLoader.construct_mapping(loader, node, deep=deep)
    mapping["__line__"] = node.start_mark.line + 1
    return mapping


_LineLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping
)
# YAML 1.1 reads the key `on` as boolean True. Keep it as the string "on".
for ch in list("OoYyNn"):
    resolvers = _LineLoader.yaml_implicit_resolvers.get(ch, [])
    _LineLoader.yaml_implicit_resolvers[ch] = [
        (tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:bool"
    ]
_LineLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)


def load_yaml(text: str) -> Any:
    try:
        return yaml.load(text, Loader=_LineLoader)  # noqa: S506 - subclass of SafeLoader
    except yaml.YAMLError:
        return None
    except (ValueError, RecursionError):
        return None


def classify_uses(uses: str) -> dict[str, Any] | None:
    """Describe one `uses:` value.

    kind is one of: action, reusable, local, docker.
    `pinned` is True only when the reference cannot move: a full commit SHA,
    an image digest, or a local path (same commit as the caller).
    """
    uses = str(uses).strip()
    if not uses:
        return None
    if uses.startswith("docker://"):
        return {
            "kind": "docker",
            "key": uses,
            "name": uses[len("docker://"):].split("@")[0].rsplit(":", 1)[0],
            "ref": uses.split("@", 1)[1] if "@" in uses else (uses.rsplit(":", 1)[1] if ":" in uses[9:] else "latest"),
            "pinned": bool(DIGEST_RE.search(uses)),
        }
    if uses.startswith("./") or uses.startswith(".\\") or uses == ".":
        path = uses[2:].strip("/")
        is_wf = path.endswith((".yml", ".yaml"))
        return {"kind": "local", "path": path, "reusable": is_wf, "pinned": True}
    m = USES_RE.match(uses)
    if not m:
        return None
    owner, repo, path, ref = m.group(1), m.group(2), m.group(3).strip("/"), m.group(4).strip()
    name = f"{owner}/{repo}" + (f"/{path}" if path else "")
    reusable = path.endswith((".yml", ".yaml"))
    return {
        "kind": "reusable" if reusable else "action",
        "owner": owner,
        "repo": f"{owner}/{repo}",
        "path": path,
        "name": name,
        "ref": ref,
        "key": f"{name}@{ref}",
        "pinned": bool(SHA_RE.match(ref)),
    }


def _strip(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip(v) for k, v in obj.items() if k != "__line__"}
    if isinstance(obj, list):
        return [_strip(v) for v in obj]
    return obj


def _secrets_in(obj: Any) -> list[str]:
    text = yaml.safe_dump(_strip(obj), default_flow_style=False) if obj is not None else ""
    found = set(SECRET_RE.findall(text))
    return sorted(found)


def _token_writes(perms: Any) -> list[str] | None:
    """Scopes with write access. None means 'not declared' (repo default applies)."""
    if perms is None:
        return None
    if isinstance(perms, str):
        if perms == "write-all":
            return ["all"]
        return []  # read-all or {}
    if isinstance(perms, dict):
        return sorted(k for k, v in perms.items() if k != "__line__" and v == "write")
    return None


def _triggers(on: Any) -> list[str]:
    if isinstance(on, str):
        return [on]
    if isinstance(on, list):
        return sorted(str(x) for x in on)
    if isinstance(on, dict):
        return sorted(str(k) for k in on if k != "__line__")
    return []


def _uses_from_steps(steps: Any) -> list[dict[str, Any]]:
    out = []
    if not isinstance(steps, list):
        return out
    for idx, step in enumerate(steps):
        if not isinstance(step, dict) or "uses" not in step:
            continue
        c = classify_uses(step["uses"])
        if c is None:
            continue
        c["step"] = idx + 1
        c["line"] = step.get("__line__", 0)
        c["raw"] = str(step["uses"]).strip()
        out.append(c)
    return out


def parse_workflow(text: str) -> dict[str, Any] | None:
    """Facts from one workflow file (also used for reusable workflows)."""
    doc = load_yaml(text)
    if not isinstance(doc, dict) or not isinstance(doc.get("jobs"), dict):
        return None
    top_perms = _token_writes(doc.get("permissions"))
    jobs = []
    for job_id, job in doc["jobs"].items():
        if job_id == "__line__" or not isinstance(job, dict):
            continue
        uses = []
        if "uses" in job:  # the job calls a reusable workflow
            c = classify_uses(job["uses"])
            if c:
                c["step"] = 0
                c["line"] = job.get("__line__", 0)
                c["raw"] = str(job["uses"]).strip()
                uses.append(c)
        uses.extend(_uses_from_steps(job.get("steps")))
        perms = _token_writes(job.get("permissions"))
        if perms is None:
            perms = top_perms
        jobs.append({
            "id": str(job_id),
            "line": job.get("__line__", 0),
            "uses": uses,
            "secrets": _secrets_in(job),
            "inherits_secrets": job.get("secrets") == "inherit",
            "token_writes": perms,  # None = not declared
        })
    name = doc.get("name")
    return {
        "name": str(name) if isinstance(name, (str, int, float)) else "",
        "triggers": _triggers(doc.get("on")),
        "jobs": jobs,
    }


def parse_action(text: str) -> dict[str, Any] | None:
    """Facts from one action.yml."""
    doc = load_yaml(text)
    if not isinstance(doc, dict) or not isinstance(doc.get("runs"), dict):
        return None
    runs = doc["runs"]
    using = str(runs.get("using", "")).lower()
    uses: list[dict[str, Any]] = []
    if using == "composite":
        runtime = "composite"
        uses = _uses_from_steps(runs.get("steps"))
    elif using == "docker":
        runtime = "docker"
        image = str(runs.get("image", ""))
        if image.startswith("docker://"):
            c = classify_uses(image)
            if c:
                c.update(step=0, line=runs.get("__line__", 0), raw=image)
                uses.append(c)
    elif using.startswith("node"):
        runtime = "node"
    else:
        runtime = using or "unknown"
    return {"runtime": runtime, "uses": uses}
