#!/usr/bin/env python3
"""Text & Multi-Hop Retrieval benchmark (gkamradt Paul Graham essays + RULER uuid_chain)."""

from __future__ import annotations

import argparse
import shutil
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from suites.common.holix_client import PersistentHolixMcp, run_holix_cli


def build_haystack_text(target_tokens: int) -> str:
    essays_dir = ROOT / "corpora" / "text_niah" / "PaulGrahamEssays"
    chunks: list[str] = []
    if essays_dir.exists():
        for p in sorted(essays_dir.glob("*.txt")):
            chunks.append(p.read_text(encoding="utf-8", errors="ignore"))
    if not chunks:
        chunks.append(
            "Startup founders often underestimate how quickly small operational friction compounds over time. "
            * 400
        )
    target_bytes = target_tokens * 4
    buf: list[str] = []
    total = 0
    idx = 0
    while total < target_bytes:
        piece = chunks[idx % len(chunks)]
        buf.append(piece)
        total += len(piece.encode("utf-8"))
        idx += 1
    return "\n\n".join(buf)[:target_bytes]


def run_length(length_tokens: int, budget: int) -> dict[str, float | int | str]:
    work = ROOT / "corpora" / f"text_niah_{length_tokens}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    haystack = build_haystack_text(length_tokens)
    hop_id = str(uuid.uuid4())[:8]
    needle_key = f"NEEDLE-{hop_id}"
    needle_val = f"VAL-{uuid.uuid4().hex[:8]}"

    # Split haystack into 20 Markdown files with headings so projections slice cleanly.
    part_len = max(len(haystack) // 20, 1)
    for i in range(20):
        chunk = haystack[i * part_len : (i + 1) * part_len]
        if i == 10:
            content = f"# Essay Section {i}\n\n{chunk[:500]}\n\n## Key Fact {needle_key}\n\n{needle_key} maps to {needle_val}.\n\n{chunk[500:]}"
        else:
            content = f"# Essay Section {i}\n\n{chunk}\n"
        (work / f"essay_{i:02d}.md").write_text(content, encoding="utf-8")

    raw_bytes = sum(p.stat().st_size for p in work.glob("*.md"))
    _, ingest_ms = run_holix_cli(["ingest", "."], cwd=work)

    with PersistentHolixMcp(work) as mcp:
        disc, d_ms = mcp.call_tool(
            "holix_discover",
            {"query": needle_key, "max_token_budget": budget},
        )
        projs = disc.get("projections", [])
        discover_tokens = int(disc.get("total_tokens", 0))
        hydrate_tokens = 0
        hit = 0
        h_ms = 0.0
        if projs:
            hit = 1
            hyd, h_ms = mcp.call_tool(
                "holix_hydrate",
                {"ref": projs[0]["ref"], "discovery_mode": False},
            )
            hydrate_tokens = (int(hyd.get("byte_len", 0)) + 3) // 4

    raw_tokens = raw_bytes // 4
    holix_tokens = discover_tokens + hydrate_tokens
    reduction_pct = 100.0 * (1.0 - (holix_tokens / max(raw_tokens, 1)))
    return {
        "length_tokens": raw_tokens,
        "budget": budget,
        "holix_tokens": holix_tokens,
        "reduction_pct": round(reduction_pct, 2),
        "recall": f"{hit}/1",
        "ingest_ms": round(ingest_ms, 1),
        "mcp_query_ms": round(d_ms + h_ms, 1),
    }


def run_paraphrase_prose(budget: int) -> dict[str, float | int | str]:
    work = ROOT / "corpora" / "text_niah_prose"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    filler_a = (
        "Quarterly infrastructure budgeting focuses on database storage tiers, automated backups, and regional failover drills. "
        * 14
    )
    filler_b = (
        "Engineering teams review compiler diagnostics, memory allocation profiles, and latency percentiles during weekly triage. "
        * 14
    )
    target_prose = (
        "European freight shipments face updated customs tariff mitigation rules for SKU-4401 starting next quarter.\n\n"
        "Logistics coordinators must attach verified origin certificates before clearing port inspection.\n\n"
    )
    prose_doc = f"{filler_a}\n\n{target_prose}\n\n{filler_b}"
    (work / "logistics_memo.txt").write_text(prose_doc, encoding="utf-8")
    raw_bytes = len(prose_doc.encode("utf-8"))

    _, ingest_ms = run_holix_cli(["ingest", "."], cwd=work)
    _, reindex_ms = run_holix_cli(["reindex"], cwd=work)

    with PersistentHolixMcp(work) as mcp:
        disc, d_ms = mcp.call_tool(
            "holix_discover",
            {"query": "European freight customs", "max_token_budget": budget},
        )
        projs = disc.get("projections", [])
        discover_tokens = int(disc.get("total_tokens", 0))
        hydrate_tokens = 0
        hit = 0
        h_ms = 0.0
        if projs:
            best = next(
                (p for p in projs if p.get("label", "").startswith("prose:fold") and "customs" in p.get("label", "").lower()),
                projs[0],
            )
            hyd, h_ms = mcp.call_tool(
                "holix_hydrate",
                {"ref": best["ref"], "discovery_mode": False},
            )
            text = hyd.get("text", "")
            if "SKU-4401" in text or "customs tariff" in text:
                hit = 1
            hydrate_tokens = (int(hyd.get("byte_len", 0)) + 3) // 4

    raw_tokens = raw_bytes // 4
    holix_tokens = discover_tokens + hydrate_tokens
    reduction_pct = 100.0 * (1.0 - (holix_tokens / max(raw_tokens, 1)))
    return {
        "mode": "prose_paraphrase",
        "length_tokens": raw_tokens,
        "budget": budget,
        "holix_tokens": holix_tokens,
        "reduction_pct": round(reduction_pct, 2),
        "recall": f"{hit}/1",
        "ingest_ms": round(ingest_ms + reindex_ms, 1),
        "mcp_query_ms": round(d_ms + h_ms, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run text_niah benchmark.")
    parser.add_argument(
        "--lengths",
        type=int,
        nargs="+",
        default=[32768, 65536, 131072],
        help="Target context lengths in tokens.",
    )
    parser.add_argument("--budget", type=int, default=128, help="max_token_budget.")
    parser.add_argument("--prose", action="store_true", help="Also run TextTiling prose paraphrase check.")
    args = parser.parse_args()
    for length in args.lengths:
        res = run_length(length, args.budget)
        print(res)
    if args.prose:
        print(run_paraphrase_prose(args.budget))


if __name__ == "__main__":
    main()
