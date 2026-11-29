"""Turn workflow and action YAML text into plain facts.

Nothing here talks to the network or to Relate. The functions take YAML text
and return small dicts, so they are easy to test.
"""
from __future__ import annotations

import re
from typing import Any, Iterator

import yaml

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
DIGEST_RE = re.compile(r"@sha256:[0-9a-f]{64}$")
EXPR_RE = re.compile(r"\$\{\{(.*?)\}\}", re.S)
# `secrets.NAME` or `secrets['NAME']`, not `steps.secrets.x` or a file called `.secrets.x`
SECRET_RE = re.compile(r"(?<![\w.\-])secrets(?:\.([A-Za-z_]\w*)|\[\s*['\"]([A-Za-z_]\w*)['\"]\s*\])")
ALL_SECRETS_RE = re.compile(r"toJSON\(\s*secrets\s*\)", re.I)
META = ("__line__", "__lines__")  # line numbers added by the loader
# owner/repo[/path]@ref
USES_RE = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)((?:/[^@]+)?)@(.+)$")

WRITE_SCOPES = (
    "contents", "packages", "actions", "id-token", "deployments",
    "pull-requests", "issues", "security-events", "pages", "attestations",
)


class _LineLoader(yaml.SafeLoader):
    """SafeLoader that remembers the line of every mapping and of every value."""


def _construct_mapping(loader: _LineLoader, node: yaml.MappingNode, deep: bool = False):
    mapping = yaml.SafeLoader.construct_mapping(loader, node, deep=deep)
    mapping["__line__"] = node.start_mark.line + 1
    # The line where each value is written. For a YAML alias this is the line of
    # the anchor, which is where the text really is.
    mapping["__lines__"] = {k.value: v.start_mark.line + 1 for k, v in node.value
                            if isinstance(k, yaml.ScalarNode)}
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


def untab(text: str) -> str:
    """A tab after the first word of a line becomes a space.

    GitHub accepts a tab between words (`if: a\t== b`). PyYAML refuses it outside
    quotes. The change keeps every line and every column where it was. A tab used
    to indent a line is left alone: that is an error for GitHub too.
    web/live/yamlpy.js does the same, so both readers see the same text.
    """
    if "\t" not in text:
        return text
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if "\t" in line:
            head = len(line) - len(line.lstrip(" \t"))
            lines[i] = line[:head] + line[head:].replace("\t", " ")
    return "\n".join(lines)


def load_yaml(text: str) -> Any:
    try:
        return yaml.load(untab(text), Loader=_LineLoader)  # noqa: S506 - subclass of SafeLoader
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
        name, _, digest = uses[len("docker://"):].partition("@")
        last = name.rsplit("/", 1)[-1]           # a registry port is not a tag
        tag = last.split(":", 1)[1] if ":" in last else ""
        if tag:
            name = name[: -len(tag) - 1]
        return {
            "kind": "docker",
            "key": uses,
            "name": name,
            "ref": digest or tag or "latest",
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


def _line_of(mapping: dict, key: str) -> int:
    return mapping.get("__lines__", {}).get(key, mapping.get("__line__", 0))


def _expressions(obj: Any) -> Iterator[str]:
    """Every expression under obj: the inside of ${{ }}, and whole `if:` values.

    A YAML alias gives the same list or mapping in many places, and a list can
    even hold itself. Each one is read once, with a work list and no recursion,
    so a hostile file cannot make this run for ever or overflow the stack.
    """
    seen: set[tuple[int, bool]] = set()
    todo: list[tuple[Any, str]] = [(obj, "")]
    while todo:
        cur, key = todo.pop()
        if isinstance(cur, (dict, list)):
            mark = (id(cur), isinstance(cur, list) and key == "if")
            if mark in seen:
                continue
            seen.add(mark)
            if isinstance(cur, dict):
                todo.extend((v, str(k)) for k, v in cur.items() if k not in META)
            else:
                todo.extend((v, key) for v in cur)
        elif isinstance(cur, str):
            found = EXPR_RE.findall(cur)
            yield from found
            if key == "if" and not found:
                yield cur


def _secrets_in(obj: Any) -> tuple[set[str], bool]:
    """Secret names read under obj, and whether it reads the whole secrets set.
    GITHUB_TOKEN is left out: what it may do is set by `permissions`."""
    names: set[str] = set()
    everything = False
    for expr in _expressions(obj):
        everything = everything or bool(ALL_SECRETS_RE.search(expr))
        names.update(a or b for a, b in SECRET_RE.findall(expr))
    return {n for n in names if n.upper() != "GITHUB_TOKEN"}, everything


def _image_use(value: Any, line: int, via: str) -> dict[str, Any] | None:
    """A `container:` or `services:` image. It runs code just like an action does."""
    if isinstance(value, (list, dict)):
        return None  # not an image name
    image = str(value or "").strip()
    if not image:
        return None
    if "${{" in image:
        return {"kind": "dynamic"}  # chosen while the job runs; we cannot know it
    c = classify_uses("docker://" + image.removeprefix("docker://"))
    if c:
        c.update(step=0, line=line, raw=image, via=via)
    return c


def _images_of_job(job: dict) -> list[dict[str, Any]]:
    found = []
    container = job.get("container")
    if isinstance(container, str):
        found.append(_image_use(container, _line_of(job, "container"), "container"))
    elif isinstance(container, dict):
        found.append(_image_use(container.get("image"), _line_of(container, "image"), "container"))
    services = job.get("services")
    if isinstance(services, dict):
        for name, svc in services.items():
            if name not in META and isinstance(svc, dict):
                found.append(_image_use(svc.get("image"), _line_of(svc, "image"), "service"))
    return [f for f in found if f]


def _token_writes(perms: Any) -> list[str] | None:
    """Scopes with write access. None means 'not declared' (repo default applies)."""
    if perms is None:
        return None
    if isinstance(perms, str):
        if perms == "write-all":
            return ["all"]
        return []  # read-all or {}
    if isinstance(perms, dict):
        return sorted(k for k, v in perms.items() if k not in META and v == "write")
    return None


def _triggers(on: Any) -> list[str]:
    if isinstance(on, str):
        return [on]
    if isinstance(on, list):
        return sorted(str(x) for x in on)
    if isinstance(on, dict):
        return sorted(str(k) for k in on if k not in META)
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
        c["line"] = _line_of(step, "uses")
        c["raw"] = str(step["uses"]).strip()
        out.append(c)
    return out


def parse_workflow(text: str) -> dict[str, Any] | None:
    """Facts from one workflow file (also used for reusable workflows)."""
    doc = load_yaml(text)
    if not isinstance(doc, dict) or not isinstance(doc.get("jobs"), dict):
        return None
    top_perms = _token_writes(doc.get("permissions"))
    top_secrets, top_all = _secrets_in(doc.get("env"))  # reaches every job
    jobs = []
    for job_id, job in doc["jobs"].items():
        if job_id in META or not isinstance(job, dict):
            continue
        uses = []
        if "uses" in job:  # the job calls a reusable workflow
            c = classify_uses(job["uses"])
            if c:
                c["step"] = 0
                c["line"] = _line_of(job, "uses")
                c["raw"] = str(job["uses"]).strip()
                uses.append(c)
        uses.extend(_uses_from_steps(job.get("steps")))
        images = _images_of_job(job)
        uses.extend(i for i in images if i["kind"] != "dynamic")
        perms = _token_writes(job.get("permissions"))
        if perms is None:
            perms = top_perms
        names, everything = _secrets_in(job)
        jobs.append({
            "id": str(job_id),
            "line": job.get("__line__", 0),
            "uses": uses,
            "unresolved": sum(1 for i in images if i["kind"] == "dynamic"),
            "secrets": sorted(names | top_secrets),
            # passes every secret on, or reads the whole set
            "inherits_secrets": job.get("secrets") == "inherit" or everything or top_all,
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
                c.update(step=0, line=_line_of(runs, "image"), raw=image)
                uses.append(c)
    elif using.startswith("node"):
        runtime = "node"
    else:
        runtime = using or "unknown"
    return {"runtime": runtime, "uses": uses}
