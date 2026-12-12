"""Same-machine fresh-clone bootstrap proof; never claim a new host/live runners."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import venv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.builds.repository import git, process_env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-archive", required=True, help="Trusted engine source distribution built locally")
    args = parser.parse_args()
    root = Path(tempfile.mkdtemp(prefix="pipeline-fresh-clone-"))
    carrier = root / "source-fixture"
    carrier.mkdir()
    with tarfile.open(args.source_archive) as archive:
        members = [m for m in archive.getmembers() if m.isfile()]
        if len(members) > 3000 or sum(m.size for m in members) > 30000000:
            raise RuntimeError("Source archive exceeds fixture allowance")
        for member in members:
            relative = Path(*Path(member.name).parts[1:])
            target = carrier / relative
            if not relative.parts or relative.is_absolute() or not target.resolve().is_relative_to(carrier.resolve()) or any(p.casefold() == ".env" for p in relative.parts):
                raise RuntimeError("Unsafe source archive path")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.extractfile(member).read())
    # A synthetic source-carrier commit enables a real local clone without committing
    # the user's unreviewed/untracked live engine or bypassing its installed hooks.
    git(carrier, "init", "--quiet", "--initial-branch=codex/source-fixture")
    git(carrier, "add", "-A")
    git(carrier, "commit", "--quiet", "-m", "Disposable public-source portability fixture")
    checkout = root / "checkout"
    git(root, "clone", "--quiet", "--no-hardlinks", "--", str(carrier), str(checkout))
    venv.EnvBuilder(with_pip=True, system_site_packages=True).create(root / "venv")
    python = root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = process_env()
    env["PIP_CONFIG_FILE"] = os.devnull
    subprocess.run([str(python), "-m", "pip", "install", "--no-index", "--no-deps", "--no-build-isolation", "-e", str(checkout)], cwd=root, env=env, check=True, capture_output=True, text=True)
    probe = subprocess.run([str(python), "-I", "-c", "import core; print(core.__file__)"], cwd=root, env=env, check=True, capture_output=True, text=True)
    if not Path(probe.stdout.strip()).resolve().is_relative_to(checkout):
        raise RuntimeError("Bootstrap imported another installed engine instead of the fresh clone")
    def run(*args, structured=True):
        done = subprocess.run([str(python), "-I", "-m", "core", *args], cwd=root, env=env, capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(done.stderr)
        return json.loads(done.stdout) if structured else done.stdout
    before = run("--home", str(root / "private"), "--workspace", str(root / "projects"), "assist")
    assert before["background_runner_required"] is False and not before["initialized"]
    initialized = run("--home", str(root / "private"), "--workspace", str(root / "projects"), "init")
    assert initialized["doctor"]["interaction"]["default"] == "current_chat_assistance"
    evaluation = run("eval")
    assert evaluation["passed"] == evaluation["total"]
    assert run("render", "--check")["files"] == []
    common = ["--home", str(root / "private"), "--workspace", str(root / "projects")]
    ready = run(*common, "assist")
    brief = run(*common, "report", "weekly", "--format", "markdown", structured=False)
    assert brief.startswith("# Private pipeline brief")
    profile = run(*common, "report", "portability")
    assert profile["live_cross_runner_acceptance"] == "not_run"
    assert "Use the current chat as the outreach brain" in (checkout / "AGENTS.md").read_text(encoding="utf-8")
    result = {"local_fresh_clone_verified": True, "fresh_machine_verified": False, "dependency_mode": "fresh venv with installed host dependencies; offline editable bootstrap",
              "eval_cases": evaluation["total"], "chat_background_runner_required": ready["background_runner_required"],
              "live_cross_runner_acceptance": "not_run", "model_calls": 0, "engine_module_path": probe.stdout.strip(), "root": str(root)}
    (root / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (root / "results.md").write_text("# Local fresh-clone proof\n\nA real local clone of a disposable public-source fixture bootstrapped in a fresh virtual environment, initialized private state, loaded chat instructions, passed all deterministic evals, and rendered a private brief. No actual live-engine commit or model/credential use occurred.\n\nThis is the same host, using existing installed dependencies, not a fresh-machine or live two-runner acceptance claim.\n", encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
