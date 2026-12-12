import json
from pathlib import Path
import subprocess
import sys


def test_release_inventory_detects_ignored_engine_source(tmp_path):
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    (tmp_path / "scripts").mkdir()
    source = Path(__file__).resolve().parents[1] / "scripts" / "check_release.py"
    scanner = tmp_path / "scripts" / "check_release.py"
    scanner.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "core" / "builds").mkdir(parents=True)
    (tmp_path / "core" / "builds" / "service.py").write_text("# Synthetic source\n", encoding="utf-8")
    ignore = tmp_path / ".gitignore"
    ignore.write_text("builds/\n", encoding="utf-8")
    failed = subprocess.run([sys.executable, str(scanner)], check=False, capture_output=True, text=True)
    assert failed.returncode == 1
    assert "core/builds/service.py" in json.loads(failed.stdout)["blocked_paths"][0]
    ignore.write_text("/builds/\n", encoding="utf-8")
    passed = subprocess.run([sys.executable, str(scanner)], check=True, capture_output=True, text=True)
    assert json.loads(passed.stdout)["blocked_paths"] == []
