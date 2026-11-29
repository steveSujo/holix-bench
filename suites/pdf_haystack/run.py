#!/usr/bin/env python3
"""PDF & Long-Document Retrieval benchmark (AmazonScience/document-haystack)."""

from __future__ import annotations

import argparse
import csv
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from suites.common.holix_client import PersistentHolixMcp, run_holix_cli


def main() -> None:
    parser = argparse.ArgumentParser(description="Run pdf_haystack benchmark.")
    parser.add_argument("--budget", type=int, default=256)
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    src_dir = ROOT / "corpora" / "pdf_haystack" / "document-haystack"
    pdfs = sorted(src_dir.rglob("*.pdf"))[: args.limit]
    if not pdfs:
        print(
            "No PDFs found in corpora/pdf_haystack/document-haystack. "
            "Run: python scripts/fetch_corpora.py --suite pdf_haystack --limit 20",
            file=sys.stderr,
        )
        sys.exit(1)

    work = ROOT / "corpora" / "pdf_haystack_run"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    for pdf in pdfs:
        shutil.copy2(pdf, work / pdf.name)

    raw_bytes = sum(p.stat().st_size for p in work.glob("*.pdf"))
    _, ingest_ms = run_holix_cli(["ingest", "."], cwd=work)

    # Query each PDF filename / needle metadata if needles_info.csv is present.
    queries: list[str] = [p.stem for p in pdfs]
    csv_files = list(src_dir.rglob("needles_info.csv"))
    if csv_files:
        with csv_files[0].open(newline="", encoding="utf-8", errors="ignore") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                if row.get("needle"):
                    queries.append(row["needle"][:40])
                    if len(queries) >= args.limit:
                        break

    total_tokens = 0
    query_ms = 0.0
    hits = 0
    with PersistentHolixMcp(work) as mcp:
        for q in queries[: args.limit]:
            disc, d_ms = mcp.call_tool(
                "holix_discover",
                {"query": q, "max_token_budget": args.budget},
            )
            query_ms += d_ms
            total_tokens += int(disc.get("total_tokens", 0))
            if disc.get("projections"):
                hits += 1

    print(
        {
            "pdfs": len(pdfs),
            "raw_mb": round(raw_bytes / (1024 * 1024), 2),
            "discover_tokens": total_tokens,
            "hits": f"{hits}/{min(len(queries), args.limit)}",
            "ingest_ms": round(ingest_ms, 1),
            "mcp_query_ms": round(query_ms, 1),
        }
    )


if __name__ == "__main__":
    main()
