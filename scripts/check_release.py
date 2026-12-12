"""Read-only publication inventory; complements human review, not a secret guarantee."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tarfile
import zipfile


PRIVATE_ROOTS = {"data", "leads", "builds", "logs", "transcripts", "chat", "exports", "cache", "reports", "retros"}
PRIVATE_EXTENSIONS = {".db", ".sqlite", ".sqlite3", ".pem", ".key", ".pfx", ".p12"}
SECRET = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\r\n]+[A-Za-z0-9+/=]{40}|(?:ghp_|github_pat_|sk-proj-)[A-Za-z0-9_\-]{40,}")


def private_name(name):
    path = Path(name)
    return ((path.name.startswith(".env") and path.name != ".env.example")
            or path.suffix.lower() in PRIVATE_EXTENSIONS or "__pycache__" in path.parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", action="append", default=[], help="Trusted local wheel or source archive to inspect")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = subprocess.check_output(["git", "-c", "safe.directory=" + root.as_posix(), "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=root)
    names = sorted(set(filter(None, output.decode("utf-8").split("\0"))))
    blocked, suspected, manifest = [], [], []
    for folder in ("core", "adapters", "scripts", "tests"):
        for path in (root / folder).rglob("*.py"):
            relative = path.relative_to(root).as_posix()
            if "__pycache__" not in path.parts and relative not in names:
                blocked.append("Python source omitted by Git inventory: " + relative)
    for name in names:
        path = root / name
        if path.is_symlink() or Path(name).parts[0] in PRIVATE_ROOTS or private_name(name):
            blocked.append(name)
            continue
        content = path.read_bytes()
        manifest.append(name + "\0" + hashlib.sha256(content).hexdigest())
        if SECRET.search(content.decode("utf-8", errors="replace")):
            suspected.append(name)
    artifacts = []
    for name in args.artifact:
        path = Path(name)
        if path.suffix == ".whl":
            with zipfile.ZipFile(path) as archive:
                members = archive.namelist()
        else:
            with tarfile.open(path) as archive:
                members = archive.getnames()
        blocked.extend(path.name + ":" + member for member in members if private_name(member))
        artifacts.append({"name": path.name, "members": len(members), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    result = {"public_files": len(names), "inventory_sha256": hashlib.sha256("\n".join(manifest).encode()).hexdigest(),
              "blocked_paths": blocked, "strong_secret_pattern_matches": suspected, "artifacts": artifacts}
    print(json.dumps(result, indent=2))
    return int(bool(blocked or suspected))


if __name__ == "__main__":
    raise SystemExit(main())
