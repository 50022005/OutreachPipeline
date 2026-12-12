"""Capture up to ten operator-selected public seeds and preview strict screening.

This checks research plumbing, not automatic opportunity discovery. No company
identity, workforce size, buying need, or final assessment is inferred.
"""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.orchestrator.config import ROOT, PipelineError, load_yaml
from core.orchestrator.database import SCHEMA, RESEARCH_SCHEMA
from core.research.contracts import read_json
from core.research.pages import PublicFetcher, public_url
from core.research.stages import preview


SEEDS = {"type": "object", "properties": {"seeds": {"type": "array", "minItems": 1, "maxItems": 10,
    "items": {"type": "object", "properties": {"company": {"type": "string", "minLength": 1},
        "website": {"type": "string", "minLength": 1}}, "required": ["company", "website"], "additionalProperties": False}}},
    "required": ["seeds"], "additionalProperties": False}


def run(seeds):
    fetcher = PublicFetcher()
    bundle = {"candidates": [], "sources": []}
    captures = []
    for seed in seeds:
        name, url = seed["company"], public_url(seed["website"])
        try:
            source = fetcher.fetch(url, write_cache=False)
            quote = " ".join(source["text"].split()[:20])
            bundle["sources"].append({"url": url, "text": source["text"][:100000], "captured_at": source["captured_at"]})
            signal = {"claim": "Public page observed for screening; a buying need is not established.", "source_url": url, "quote": quote}
            captures.append({"company": name, "url": url, "captured": True, "quote": quote, "content_hash": source["content_hash"]})
        except PipelineError as exc:
            signal = {"claim": "Unverified public seed; reject without page evidence.", "source_url": url,
                      "quote": "No public page content was captured; this seed cannot be qualified."}
            captures.append({"company": name, "url": url, "captured": False, "error": str(exc)})
        print(f"{name}: {'captured' if captures[-1]['captured'] else captures[-1]['error']}", file=sys.stderr, flush=True)
        bundle["candidates"].append({"company": name, "website": url, "signal": signal})
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    try:
        db.executescript(SCHEMA + RESEARCH_SCHEMA)
        result = preview(db, bundle, {}, load_yaml(ROOT / "config/stella.yaml"), load_yaml(ROOT / "workflows/stella-outreach/offers.yaml"))
    finally:
        db.close()
    result["capture_summary"] = captures
    result["method"] = "Direct public capture, replayed as attributed snapshots in an in-memory database. No model assessment or inferred size/country/buying need."
    return result


def report(result):
    lines = ["# Public-seed screening dry-run", "", result["method"], "", "No live lead records changed and no messages sent.", "",
             "| Company | Source capture | Scout | Qualification |", "|---|---|---|---|"]
    decisions = {r["id"]: r for r in result["qualification"]}
    for capture, intake in zip(result["capture_summary"], result["scout"]):
        outcome = decisions.get(intake["id"], {}).get("decision", "not reached")
        name = intake["company"].replace("|", " ").replace("\n", " ")
        lines.append(f"| {name} | {'captured' if capture['captured'] else 'failed'} | {intake['result']} | {outcome} |")
    lines += ["", "## Decision reasons"]
    for decision in result["qualification"]:
        lines += ["", decision["company"]] + ["- " + reason for reason in decision["reasons"]]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--report", help="Explicit private output path outside the engine")
    args = parser.parse_args()
    try:
        destination = Path(args.report).resolve() if args.report else None
        if destination and (destination == ROOT or destination.is_relative_to(ROOT)):
            raise PipelineError("Real-company reports must remain outside the engine repository")
        result = run(read_json(args.input, SEEDS)["seeds"])
        if destination:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(report(result), encoding="utf-8")
            destination.with_suffix(".json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps({"attempted": len(result["capture_summary"]), "captured": sum(c["captured"] for c in result["capture_summary"]),
            "qualified": sum(r["decision"] == "qualified" for r in result["qualification"]), "report": str(destination) if destination else None}))
        return 0
    except (PipelineError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
