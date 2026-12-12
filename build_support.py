"""Bundle canonical neutral sources for non-editable wheel installations."""
from pathlib import Path
import shutil

from setuptools.command.build_py import build_py


class BuildPy(build_py):
    def run(self):
        super().run()
        root = Path(__file__).resolve().parent
        target = Path(self.build_lib) / "core" / "_assets"
        if target.exists():
            if not target.resolve().is_relative_to(Path(self.build_lib).resolve()):
                raise ValueError("Bundled assets must remain inside the build directory")
            shutil.rmtree(target)
        for name in ("config", "agents", "workflows", "runners", "docs", "knowledge", ".claude", ".githooks", ".github"):
            shutil.copytree(root / name, target / name, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "registry.yaml", ".env.example", "README.md",
                     "LICENSE", "SECURITY.md", "CONTRIBUTING.md", "CHANGELOG.md",
                     "stella-pipeline-master-prompt.md", "stella-pipeline-master-prompt-v2.md",
                     "core/constitution.md", "core/guards/approved-agents.json"):
            destination = target / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / name, destination)
