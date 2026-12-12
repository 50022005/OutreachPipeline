"""A tiny standard-library-only dummy project and separately authored QA plan."""

from core.builds.contracts import CATEGORIES
from core.inbox.ingest import ingest
from core.orchestrator.workflow import record_approval
from core.solution.handoff import accept, confirm_quoted, export_quote
from core.solution.service import save
from core.solution.synthetic import incoming, interested


REPORT = '''"""Regional CSV totals; local execution, no network services or credentials."""
import csv
from decimal import Decimal, InvalidOperation
import io
from pathlib import Path
import sys


def summarize(source: str) -> str:
    """Return sorted exact decimal totals; reject malformed/oversized input."""
    if not isinstance(source, str):
        raise TypeError("CSV input must be text")
    if len(source) > 1000000:
        raise ValueError("CSV input exceeds the size limit")
    reader = csv.DictReader(io.StringIO(source))
    if reader.fieldnames != ["region", "amount"]:
        raise ValueError("Expected header region,amount")
    totals: dict[str, Decimal] = {}
    for row in reader:
        region = row.get("region", "")
        if not region or len(region) > 100 or region[0] in "=+-@" or set(row) != {"region", "amount"}:
            raise ValueError("Malformed region/amount row")
        try:
            amount = Decimal(row["amount"])
        except (InvalidOperation, TypeError):
            raise ValueError("Invalid amount") from None
        if not amount.is_finite() or abs(amount) > Decimal("1e12"):
            raise ValueError("Amount must be finite and within bounds")
        totals[region] = totals.get(region, Decimal(0)) + amount
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\\n")
    writer.writerow(["region", "total"])
    writer.writerows((region, str(total)) for region, total in sorted(totals.items()))
    return output.getvalue()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python report.py input.csv")
    print(summarize(Path(sys.argv[1]).read_text(encoding="utf-8")), end="")
'''

CHECKS = '''"""Independent scripted checks for the synthetic local CSV application."""
import ast
from decimal import Decimal
import inspect
from pathlib import Path
import subprocess
import sys
import tempfile
import typing
import unittest
import venv

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
from report import summarize


class TotalsTests(unittest.TestCase):
    def test_exact_totals(self):
        self.assertEqual(summarize("region,amount\\nEast,10\\nEast,20\\n"), "region,total\\nEast,30\\n")

    def test_decimal_and_order(self):
        self.assertEqual(summarize("region,amount\\nWest,0.1\\nEast,2\\nWest,0.2\\n"), "region,total\\nEast,2\\nWest,0.3\\n")

    def test_empty_rows(self):
        self.assertEqual(summarize("region,amount\\n"), "region,total\\n")

    def test_malformed(self):
        for text in ("", "amount,region\\n", "region,amount\\nEast,nope\\n", "region,amount\\nEast,NaN\\n",
                     "region,amount\\nEast,Infinity\\n", "region,amount\\n,2\\n", "region,amount\\nEast,2,3\\n"):
            with self.assertRaises(ValueError):
                summarize(text)

    def test_wrong_types(self):
        for value in (None, 12, ["East", 10], {"region": "East"}):
            with self.assertRaises(TypeError):
                summarize(value)

    def test_large_and_negative(self):
        self.assertIn("East,-10", summarize("region,amount\\nEast,-10\\n"))
        self.assertIn("East,10000", summarize("region,amount\\n" + "East,1\\n" * 10000))
        with self.assertRaises(ValueError):
            summarize("x" * 1000001)


def cli_check(python):
    done = subprocess.run([str(python), "-I", str(ROOT / "report.py"), str(ROOT / "sample.csv")],
                          capture_output=True, text=True, check=True)
    assert done.stdout == "region,total\\nEast,30\\n", done.stdout


def main(category):
    if category == "clean_install":
        # README specifies a fresh venv and no package installation/dependencies.
        folder = Path(tempfile.mkdtemp(prefix="dummy-clean-install-"))
        venv.EnvBuilder(with_pip=False).create(folder / "venv")
        python = folder / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        cli_check(python)
        print("README clean setup passed in a fresh venv; no third-party install required")
    elif category in {"unit", "edge"}:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(TotalsTests)
        if category == "unit":
            suite.addTests(unittest.defaultTestLoader.discover(str(ROOT), pattern="test*.py"))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        assert result.wasSuccessful()
        print("Coverage: six named behavior tests; no percentage measured")
    elif category in {"integration", "e2e"}:
        cli_check(sys.executable)
        print("AC1 end-to-end: sample CSV to exact regional output through the executable CLI")
    elif category == "security":
        source = (ROOT / "report.py").read_text()
        nodes = list(ast.walk(ast.parse(source)))
        assert not any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in {"eval", "exec"} for n in nodes)
        assert not any(isinstance(n, ast.Import) and any(a.name in {"socket", "requests", "subprocess"} for a in n.names) for n in nodes)
        TotalsTests("test_malformed").test_malformed()
        try:
            summarize("region,amount\\n=1+2,3\\n")
        except ValueError:
            pass
        else:
            raise AssertionError("Formula-like region must be rejected")
        print("Local CLI only: no protected HTTP routes/auth surface or API retries. Input validation and formula-like region rejection checked.")
    elif category == "dependency_audit":
        for path in ROOT.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
                for module in modules:
                    assert module.split(".")[0] in sys.stdlib_module_names | {"report"}, module
        assert not list(ROOT.glob("requirements*.txt")) and not (ROOT / "pyproject.toml").exists()
        print("Dependency inventory audit: standard library only; zero third-party packages. No advisory coverage is claimed for the Python runtime itself.")
    elif category == "lint":
        for path in ROOT.glob("*.py"):
            source = path.read_text()
            ast.parse(source)
            assert source.endswith("\\n") and all(line == line.rstrip() and "\\t" not in line for line in source.splitlines())
        print("AST/syntax and whitespace lint checks passed")
    elif category == "types":
        assert typing.get_type_hints(summarize) == {"source": str, "return": str}
        assert len(inspect.signature(summarize).parameters) == 1
        TotalsTests("test_wrong_types").test_wrong_types()
        assert isinstance(summarize("region,amount\\n"), str)
        print("Python runtime type-contract checks passed; no static typechecker is installed or claimed")
    else:
        raise ValueError("Unknown check category")


if __name__ == "__main__":
    main(sys.argv[1])
'''


def accepted(db, paths):
    _, _, settings, _, lead, payload = interested(db, paths)
    spec = save(db, payload)
    record_approval(db, "G4", "spec", spec["id"], "approved", "Synthetic simulated human specification review")
    export_quote(db, spec["id"])
    confirm_quoted(db, spec["id"], "Synthetic simulated manual quote handoff; no real send")
    excerpt = "I accept the quote version 1 for USD 400.00."
    reply = ingest(db, incoming(excerpt, "<accept@example.test>"), settings=settings)
    accept(db, spec["id"], reply["reply_id"], excerpt, "Synthetic simulated acceptance verification")
    return lead, spec["id"], payload


def manifest(lead, spec_id):
    files = {"report.py": REPORT, "sample.csv": "region,amount\nEast,10\nEast,20\n",
             "README.md": "# Regional report\n\nRequires Python 3.11+. Standard library only; no packages or credentials.\n\nSetup: create a fresh virtual environment with `python -m venv .venv`, then use its Python to run `python -I report.py sample.csv`. Output is CSV text on stdout. Run product tests with `python -m unittest discover -v`.\n\nThe local CSV uses region,amount headers. Malformed/non-finite/oversized inputs raise errors. No server, login, network API, retry workflow, or deployment is in scope. Review CSV formula-like values as plain text.\n",
             ".env.example": "# No credentials or environment variables required.\n", "test_report.py": 'import unittest\nfrom report import summarize\n\nclass TotalsTest(unittest.TestCase):\n    def test_total(self):\n        self.assertEqual(summarize("region,amount\\nEast,10\\nEast,20\\n"), "region,total\\nEast,30\\n")\n'}
    return {"lead_id": lead, "spec_id": spec_id, "summary": "Synthetic local regional CSV totals", "decision_reasons": ["Dummy project only"],
            "files": [{"path": p, "content": text} for p, text in files.items()],
            "milestones": [{"id": "M1", "message": "Implement validated regional CSV totals", "paths": ["report.py", "sample.csv"]},
                           {"id": "M2", "message": "Add setup guide and product unit test", "paths": ["README.md", ".env.example", "test_report.py"]}],
            "tests": [{"criterion_id": "AC1", "path": "test_report.py", "description": "Exact regional total for supplied sample"}],
            "change_requests": []}


def plan():
    return {"files": [{"path": "checks.py", "content": CHECKS}],
            "checks": [{"id": category, "category": category, "argv": ["{python}", "-I", "{qa}/checks.py", category],
                        "criterion_ids": ["AC1"] if category == "e2e" else [], "timeout_seconds": 30} for category in CATEGORIES],
            "manual_checklist": ["Run the local CLI with the supplied sample and inspect output usability.",
                                 "Review CSV handling and the absence of network/auth requirements.",
                                 "Review the runtime type-contract and standard-library audit limits before G5."]}
