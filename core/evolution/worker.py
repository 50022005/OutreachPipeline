"""Run trusted deterministic code against neutral fixtures, never candidate Python."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.orchestrator import config


def main():
    config.ROOT = Path(sys.argv[1]).resolve()
    from core.orchestrator.cli import main as cli
    return cli(["eval"])


if __name__ == "__main__":
    raise SystemExit(main())
