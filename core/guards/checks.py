import json
from pathlib import Path
import subprocess

import yaml

from adapters.render import render
from core.orchestrator.config import ROOT, PipelineError


PROTECTED = ("core/constitution.md", "core/guards/", ".github/workflows/", ".githooks/")
REVIEWED = ("config/", "workflows/", "agents/", "registry.yaml", "core/", "adapters/", "pyproject.toml")


def git(root, *args):
    proc = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8")
    if proc.returncode:
        raise PipelineError("Git guard failed; initialize Git and provide a valid baseline ref")
    return proc.stdout


def check_permissions(registry, baseline):
    approved = {a["name"]: a for a in baseline["agents"]}
    for agent in registry["agents"]:
        reference = approved.get(agent["name"])
        if not reference or any(agent.get(k) != reference.get(k) for k in ("status", "tier", "tools", "budget_tokens", "version")):
            raise PipelineError(f"Agent {agent['name']} differs from its approved permission record")


def check(root=ROOT, *, staged=False, base_ref=None, human_approved=False):
    root = Path(root)
    if staged and base_ref:
        raise PipelineError("Choose staged or base-ref comparison")
    def read(name):
        if staged:
            return git(root, "show", f":{name}")
        return (root / name).read_text(encoding="utf-8")
    if staged:
        changed = git(root, "diff", "--cached", "--name-only", "--no-renames").splitlines()
    elif base_ref:
        changed = git(root, "diff", "--name-only", "--no-renames", base_ref, "HEAD").splitlines()
    else:
        changed = []
    blocked = [p for p in changed if p.startswith(PROTECTED + REVIEWED)]
    if blocked and not human_approved:
        raise PipelineError("Human-reviewed change required: " + ", ".join(blocked))
    registry = yaml.safe_load(read("registry.yaml"))
    baseline = json.loads(read("core/guards/approved-agents.json"))
    check_permissions(registry, baseline)
    render(root, check=True, read=read)
    return {"changed": changed, "permissions": "ok", "generated_files": "ok"}
