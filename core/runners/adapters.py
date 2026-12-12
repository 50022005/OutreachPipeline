from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess

from core.orchestrator.config import PipelineError
from core.orchestrator.security import redact


RUNNERS = {"codex": "codex", "claude_code": "claude", "gemini": "gemini"}


def discover():
    # Detection is read-only and does not invoke a model or inspect credential files.
    return {name: {"executable": shutil.which(binary), "authenticated": "unverified"}
            for name, binary in RUNNERS.items()}


@dataclass(frozen=True)
class Result:
    output: str
    exit_status: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    transcript: str = ""


def parse_codex_events(text):
    usages = []
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
            usages.append(event["usage"])
    if usages and all(isinstance(u.get(k), int) and not isinstance(u.get(k), bool) and u[k] >= 0
                      for u in usages for k in ("input_tokens", "output_tokens")):
        return sum(u["input_tokens"] for u in usages), sum(u["output_tokens"] for u in usages)
    return None, None


class CLIAdapter:
    """Run one verified CLI with argv arrays, never a shell command string.

    Claude/Gemini/generic adapters require a locally verified argv template rather
    than baking unverified vendor flags into the engine.
    """

    def __init__(self, name, settings):
        self.name = name
        self.settings = settings
        self.capabilities = set(settings.get("capabilities", []))

    def ready(self):
        if self.name not in {*RUNNERS, "generic_shell"}:
            raise PipelineError("Unknown runner")
        if not self.settings.get("authenticated") or not self.settings.get("verified_at"):
            raise PipelineError(f"{self.name}: verify local CLI help and authentication first")
        # Most CLIs have no hard total-token flag. Never represent a timeout as a token cap.
        if not self.settings.get("external_quota_enforced"):
            raise PipelineError(f"{self.name}: an independently enforced per-invocation token quota is required")
        binary = self.settings.get("executable") or RUNNERS.get(self.name)
        if not binary or not shutil.which(binary):
            raise PipelineError(f"{self.name}: executable unavailable")
        if self.name != "codex" and not self.settings.get("verified_argv"):
            raise PipelineError(f"{self.name}: configure verified_argv from this runner's local help")
        return shutil.which(binary)

    def run(self, prompt, model, schema_path, workdir, token_limit):
        binary = self.ready()
        ceiling = self.settings.get("quota_tokens")
        if isinstance(ceiling, bool) or not isinstance(ceiling, int) or not 0 < ceiling <= token_limit:
            raise PipelineError("Verified external quota must be positive and fit the token reservation")
        workdir = Path(workdir)
        output_path = workdir / "last-message.json"
        if self.name == "codex":
            argv = [binary, "exec", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check",
                    "--sandbox", "read-only", "--model", model, "--json", "--color", "never",
                    "--output-schema", str(schema_path), "--output-last-message", str(output_path), "-"]
        else:
            template = self.settings["verified_argv"]
            if not isinstance(template, list) or not all(isinstance(x, str) for x in template):
                raise PipelineError("verified_argv must be a list of arguments; prompt is supplied on stdin")
            values = {"model": model, "schema": str(schema_path), "output": str(output_path), "max_tokens": str(token_limit)}
            try:
                argv = [binary, *(arg.format_map(values) for arg in template)]
            except (KeyError, ValueError) as exc:
                raise PipelineError("Invalid argv template placeholder") from exc
        # Deliberately do not inherit arbitrary API keys, email credentials, or .env.
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "CODEX_HOME"
        }}
        timeout = self.settings.get("timeout_seconds", 60)
        if not isinstance(timeout, (int, float)) or not 0 < timeout <= 300:
            raise PipelineError("Runner timeout must be between 1 and 300 seconds")
        try:
            proc = subprocess.run(argv, input=prompt, text=True, encoding="utf-8", errors="replace",
                                  cwd=workdir, env=env, capture_output=True, timeout=timeout, shell=False)
        except subprocess.TimeoutExpired as exc:
            # No retries inside an adapter; the router owns the global attempt bound.
            raise PipelineError(f"{self.name}: timeout; usage unknown, reservation retained") from exc
        except OSError as exc:
            raise PipelineError(f"{self.name}: failed to launch ({type(exc).__name__})") from exc
        known_secrets = [v for k, v in os.environ.items() if any(s in k.upper() for s in ("TOKEN", "SECRET", "PASSWORD", "API_KEY"))]
        transcript = redact(proc.stdout + "\n" + proc.stderr, known_secrets)
        output = output_path.read_text(encoding="utf-8") if output_path.is_file() else proc.stdout
        tokens = parse_codex_events(proc.stdout) if self.name == "codex" else (None, None)
        return Result(redact(output, known_secrets), proc.returncode, *tokens, transcript)
