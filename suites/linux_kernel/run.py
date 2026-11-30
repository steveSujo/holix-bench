#!/usr/bin/env python3
"""Linux kernel codebase retrieval benchmark for holix (sparse mm/include/nvme or full tree)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from suites.common.holix_client import PersistentHolixMcp, holix_version, run_holix_cli

DEFAULT_CORPUS = ROOT / "corpora" / "linux_kernel" / "linux"

QUERIES = [
    ("folio_lock", "folio_lock", "mm/"),
    ("dirty_writeback", "throttle dirty page writeback", "mm/page-writeback.c"),
    ("nvme_probe", "nvme_probe", "drivers/nvme/"),
    ("blk_mq_tag_set", "blk_mq_tag_set", "include/linux/"),
]


def corpus_stats(root: Path) -> tuple[int, int]:
    files = 0
    total_bytes = 0
    for p in root.rglob("*"):
        if ".git" in p.parts or ".holix" in p.parts:
            continue
        if p.is_file() and p.suffix in {".c", ".h", ".rs", ".S", ".md", ".txt", ".rst"}:
            files += 1
            total_bytes += p.stat().st_size
    return files, total_bytes


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Linux kernel benchmark against holix.")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS, help="Path to linux checkout.")
    parser.add_argument("--budget", type=int, default=256, help="Token budget per holix_discover query.")
    parser.add_argument("--skip-ingest", action="store_true", help="Reuse existing .holix index.")
    args = parser.parse_args()

    corpus = args.corpus.resolve()
    if not corpus.exists():
        print(
            f"Missing corpus at {corpus}. Run: python scripts/fetch_corpora.py --suite linux_kernel",
            file=sys.stderr,
        )
        sys.exit(1)

    file_count, raw_bytes = corpus_stats(corpus)
    ingest_ms = 0.0
    if not args.skip_ingest:
        _, ingest_ms = run_holix_cli(["ingest", "."], cwd=corpus, timeout=1800)

    db_path = corpus / ".holix" / "index.db"
    vdb_path = corpus / ".holix" / "router.vdb"
    db_mb = db_path.stat().st_size / (1024 * 1024) if db_path.exists() else 0.0
    vdb_mb = vdb_path.stat().st_size / (1024 * 1024) if vdb_path.exists() else 0.0

    discover_tokens = 0
    hydrate_tokens = 0
    hits = 0
    hydrated_ok = 0
    query_ms = 0.0

    with PersistentHolixMcp(corpus) as mcp:
        for _name, query, expected_sub in QUERIES:
            disc, ms = mcp.call_tool(
                "holix_discover",
                {"query": query, "max_token_budget": args.budget},
            )
            query_ms += ms
            discover_tokens += int(disc.get("total_tokens", 0))
            projs = disc.get("projections", [])
            matched = next((p for p in projs if expected_sub in p.get("uri", "")), None)
            if matched is None and projs:
                matched = projs[0]
            if any(expected_sub in p.get("uri", "") for p in projs):
                hits += 1
            if matched:
                hyd, h_ms = mcp.call_tool(
                    "holix_hydrate",
                    {"ref": matched["ref"], "discovery_mode": False},
                )
                query_ms += h_ms
                hydrate_tokens += min((int(hyd.get("byte_len", 0)) + 3) // 4, 256)
                if hyd.get("byte_len", 0) > 0:
                    hydrated_ok += 1

    raw_tokens = raw_bytes // 4
    holix_tokens = discover_tokens + hydrate_tokens
    reduction = 100.0 * (1.0 - (holix_tokens / max(raw_tokens, 1)))

    res = {
        "holix_version": holix_version(),
        "files": file_count,
        "raw_mb": round(raw_bytes / (1024 * 1024), 2),
        "raw_tokens": raw_tokens,
        "index_db_mb": round(db_mb, 2),
        "router_vdb_mb": round(vdb_mb, 2),
        "discover_tokens": discover_tokens,
        "holix_tokens": holix_tokens,
        "reduction_pct": round(reduction, 4),
        "recall": f"{hits}/{len(QUERIES)}",
        "hydrated_ok": hydrated_ok,
        "ingest_ms": round(ingest_ms, 1),
        "mcp_query_ms": round(query_ms, 1),
    }
    for k, v in res.items():
        print(f"{k}={v}")


if __name__ == "__main__":
    main()
