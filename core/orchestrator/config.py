from dataclasses import dataclass
import os
from pathlib import Path

import yaml
from core.orchestrator.security import is_linked_path


ROOT = Path(__file__).resolve().parents[2]
if not (ROOT / "registry.yaml").is_file() or not (ROOT / "core/constitution.md").is_file():
    ROOT = Path(__file__).resolve().parents[1] / "_assets"


class PipelineError(ValueError):
    """An actionable configuration or workflow error."""


def load_yaml(path: Path) -> dict:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise PipelineError(f"Cannot read configuration {path.name}: {type(exc).__name__}") from exc
    if not isinstance(value, dict):
        raise PipelineError(f"{path.name} must contain a mapping")
    return value


@dataclass(frozen=True)
class Paths:
    home: Path
    workspace: Path

    @classmethod
    def resolve(cls, home=None, workspace=None, root=ROOT):
        engine = Path(root).resolve()
        selected_workspace = workspace or os.environ.get("PIPELINE_WORKSPACE") or Path.home() / "work"
        if workspace is None and not os.environ.get("PIPELINE_WORKSPACE"):
            default_work = Path(selected_workspace).expanduser().resolve()
            if default_work == engine or default_work.is_relative_to(engine) or engine.is_relative_to(default_work):
                selected_workspace = Path.home() / "pipeline-projects"
        values = [Path(v).expanduser().resolve() for v in (
            home or os.environ.get("PIPELINE_HOME") or Path.home() / ".pipeline",
            selected_workspace,
        )]
        for value in values:
            # Ancestors are unsafe too: a work repository must not contain the engine.
            if value == engine or value.is_relative_to(engine) or engine.is_relative_to(value):
                raise PipelineError("Private state and workspace must be separate from the engine repository")
        if values[0] == values[1] or any(a.is_relative_to(b) for a, b in (values, values[::-1])):
            raise PipelineError("PIPELINE_HOME and PIPELINE_WORKSPACE must not overlap")
        return cls(*values)

    @property
    def db(self):
        return self.home / "pipeline.db"


def private_file(home: Path, relative: str) -> Path:
    root = home.resolve()
    path = Path(os.path.abspath(root / relative))
    if not path.is_relative_to(root):
        raise PipelineError("Artefact path escapes private state")
    current = root
    for part in path.relative_to(root).parts:
        current /= part
        if is_linked_path(current):
            raise PipelineError("Linked private artefact paths are prohibited")
        if part.casefold().startswith(".env") and part.casefold() != ".env.example":
            raise PipelineError("Private artefacts cannot target credential files")
    return path.resolve()
