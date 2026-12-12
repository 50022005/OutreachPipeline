"""Bounded text repositories; no generated shell commands or credential reads."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess

from core.orchestrator.config import ROOT, PipelineError
from core.orchestrator.security import is_linked_path as linked


def safe_name(name):
    if not isinstance(name, str) or not name or "\\" in name or any(c in name for c in ':<>"|?*') or len(name) > 180:
        raise PipelineError("Project path must be a bounded relative POSIX path")
    parts = PurePosixPath(name).parts
    if (PurePosixPath(name).is_absolute() or any(p in {".", ".."} or p.endswith((" ", ".")) for p in parts)
            or "/".join(parts) != name or any(re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", p) for p in parts)):
        raise PipelineError("Project path escapes its repository or uses a reserved name")
    for part in parts:
        lower = part.casefold()
        if (lower.startswith(".env") and lower != ".env.example" or lower in {".git", ".gitmodules", ".gitattributes", ".pipeline", "secrets", "credentials"}
                or lower.endswith((".pem", ".key", ".pfx", ".p12")) or any(ord(c) < 32 for c in part)):
            raise PipelineError("Project input cannot read/write secrets, Git control files, or engine handoff files")
    return name


def secret_check(text):
    if re.search(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|\b(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,})", text):
        raise PipelineError("Project content may contain secret material")
    for match in re.finditer(r"(?im)\b(?:api[_-]?key|password|access[_-]?token|secret)\s*[=:]\s*[\"']?([^\s\"',}]+)", text):
        if not re.fullmatch(r"(?i)(?:YOUR_[A-Z_]+|CHANGE_ME|PLACEHOLDER|example|none|null|TODO|\$\{[A-Z_]+\})", match[1]):
            raise PipelineError("Use placeholders instead of credential values")
    if re.search(r"\.env(?!\.example)(?:[\"'\s/\\)]|$)|load_dotenv\s*\(", text, re.I):
        raise PipelineError("Build/QA code cannot request access to .env or live credentials")


def repository_path(workspace, name):
    workspace = Path(workspace).resolve()
    root = workspace / name
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name) or root.resolve().parent != workspace:
        raise PipelineError("Build repository must be a direct child of the approved workspace")
    if linked(root):
        raise PipelineError("Linked repository paths are prohibited")
    if root.resolve().is_relative_to(ROOT.resolve()) or ROOT.resolve().is_relative_to(root.resolve()):
        raise PipelineError("Client repositories must stay outside the engine")
    return root


def tree(root):
    root = Path(root)
    if linked(root):
        raise PipelineError("Linked repository paths are prohibited")
    result, size = {}, 0
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in list(dirs):
            path = Path(folder) / name
            if linked(path):
                raise PipelineError("Project symlinks/junctions are prohibited")
            if name == ".git" and Path(folder) == root:
                dirs.remove(name)
            else:
                safe_name(path.relative_to(root).as_posix())
        for name in files:
            path = Path(folder) / name
            if linked(path):
                raise PipelineError("Project symlinks/junctions are prohibited")
            relative = safe_name(path.relative_to(root).as_posix())
            size += path.stat().st_size
            if path.stat().st_size > 100000 or size > 1000000 or len(result) >= 250:
                raise PipelineError("Project exceeds the bounded text repository allowance")
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeError:
                raise PipelineError("Project import supports UTF-8 text files only") from None
            secret_check(text)
            result[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def tree_hash(root):
    return hashlib.sha256(json.dumps(tree(root), sort_keys=True).encode()).hexdigest()


def process_env():
    env = {k: v for k, v in os.environ.items() if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"}}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", GIT_CONFIG_COUNT="0")
    return env


def git(root, *args):
    binary = shutil.which("git")
    if not binary:
        raise PipelineError("Git is required for isolated project repositories")
    argv = [binary, "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false", "-c", "core.autocrlf=false",
            "-c", "user.name=Pipeline Operator", "-c", "user.email=operator@pipeline.invalid", *args]
    try:
        done = subprocess.run(argv, cwd=root, env=process_env(), capture_output=True, text=True, timeout=30, shell=False)
    except (OSError, subprocess.TimeoutExpired):
        raise PipelineError("Local Git operation failed or timed out") from None
    if done.returncode:
        raise PipelineError("Local Git operation failed; inspect the project repository")
    return done.stdout.strip()
