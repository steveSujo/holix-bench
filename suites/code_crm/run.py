#!/usr/bin/env python3
"""Offline multi-repo CRM/code benchmark (mounts + .csv/.eml + drift self-heal)."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from suites.common.holix_client import PersistentHolixMcp, holix_version, run_holix_cli


def run_benchmark(target_tokens: int) -> dict[str, float | int | str]:
    work = ROOT / "corpora" / "code_crm_run"
    if work.exists():
        shutil.rmtree(work)
    local_dir = work / "local"
    mount_dir = work / "mount_crm"
    local_dir.mkdir(parents=True)
    mount_dir.mkdir(parents=True)

    # Generate noisy decoy Markdown files up to target_tokens.
    target_bytes = target_tokens * 4
    filler = "quarterly pipeline review filler text without target needle " * 280
    raw_bytes = 0
    idx = 0
    while raw_bytes < target_bytes:
        decoy = f"# Decoy Note {idx}\n\n{filler}\n"
        (local_dir / f"decoy_{idx:03d}.md").write_text(decoy, encoding="utf-8")
        raw_bytes += len(decoy.encode("utf-8"))
        idx += 1

    csv_doc = "sku,supplier,price_usd,lead_days\nSKU-BENCH-9042,ApexForge,1420,14\n"
    eml_doc = (
        "From: buyer@acme.example\r\n"
        "To: sales@holix.example\r\n"
        "Subject: RFQ-7719\r\n  Urgent\r\n"
        'Content-Type: multipart/mixed; boundary="B1"\r\n\r\n'
        "--B1\r\nContent-Type: text/plain\r\n\r\n"
        "Please quote NEEDLE-EMAIL-BENCH-7719 for SKU-BENCH-9042 delivery.\r\n"
        "--B1\r\nContent-Type: application/pdf\r\nContent-Transfer-Encoding: base64\r\n\r\n"
        "JVBERi0xLjQKAAAA\r\n--B1--\r\n"
    )
    mount_needle = "# Contract Addendum NEEDLE-MOUNT-BENCH-4917\n\nClause 9: applies to all regions.\n"

    (local_dir / "catalog.csv").write_bytes(csv_doc.encode("utf-8"))
    (local_dir / "rfq.eml").write_bytes(eml_doc.encode("utf-8"))
    (mount_dir / "addendum.md").write_bytes(mount_needle.encode("utf-8"))
    raw_bytes += len(csv_doc.encode()) + len(eml_doc.encode()) + len(mount_needle.encode())

    _, ingest_mount_ms = run_holix_cli(["ingest", "."], cwd=mount_dir)
    _, ingest_local_ms = run_holix_cli(["ingest", "."], cwd=local_dir)
    run_holix_cli(["mount", "crm", str(mount_dir), "--rw"], cwd=local_dir)

    queries = [
        ("SKU-BENCH-9042", "catalog.csv"),
        ("NEEDLE-EMAIL-BENCH-7719", "rfq.eml"),
        ("NEEDLE-MOUNT-BENCH-4917", "addendum.md"),
    ]

    discover_tokens = 0
    hydrate_tokens = 0
    hits = 0
    query_ms = 0.0
    rfq_ref = "holix://local/rfq.eml#b:0-128"

    with PersistentHolixMcp(local_dir) as mcp:
        for q, expected_uri in queries:
            disc, d_ms = mcp.call_tool(
                "holix_discover",
                {"query": q, "max_token_budget": 128, "include_mounts": True},
            )
            query_ms += d_ms
            discover_tokens += int(disc.get("total_tokens", 0))
            projs = disc.get("projections", [])
            matched = next((p for p in projs if expected_uri in p.get("uri", "")), None)
            if matched:
                hits += 1
                if expected_uri == "rfq.eml":
                    rfq_ref = matched["ref"]
                hyd, h_ms = mcp.call_tool(
                    "holix_hydrate",
                    {"ref": matched["ref"], "discovery_mode": False},
                )
                query_ms += h_ms
                hydrate_tokens += (int(hyd.get("byte_len", 0)) + 3) // 4

        # Drifted-anchor self-heal check on local repo: edit file, re-discover, and hydrate new ref
        import time

        time.sleep(0.05)
        drifted = ("# Header\n" * 20) + "sku,supplier,price_usd,lead_days\nSKU-BENCH-9042,ApexForge,1420,14\n"
        (local_dir / "catalog.csv").write_text(drifted, encoding="utf-8")
        redisc, rd_ms = mcp.call_tool(
            "holix_discover",
            {"query": "SKU-BENCH-9042", "max_token_budget": 128},
        )
        new_ref = redisc["projections"][0]["ref"]
        heal, heal_ms = mcp.call_tool(
            "holix_hydrate",
            {"ref": new_ref, "discovery_mode": False},
        )
        self_heal_ok = "SKU-BENCH-9042" in heal.get("text", "")
        query_ms += rd_ms + heal_ms

        # M14/M15 semantic memory checks: auto_entities + blackboard + annotation + expand_hops
        link_res, link_ms = mcp.call_tool("holix_link", {"action": "auto_entities"})
        bb_write, bbw_ms = mcp.call_tool(
            "holix_blackboard",
            {
                "action": "write",
                "session_id": "bench",
                "entry_type": "decision",
                "body": "Prefer ApexForge for SKU-BENCH-9042",
                "linked_refs": "holix://local/catalog.csv#b:0-64",
            },
        )
        ann_res, ann_ms = mcp.call_tool(
            "holix_annotate",
            {
                "target_ref": rfq_ref,
                "severity": "warn",
                "summary": "Confirm lead_days before PO",
            },
        )
        hop_disc, hop_ms = mcp.call_tool(
            "holix_discover",
            {"query": "SKU-BENCH-9042", "max_token_budget": 256, "expand_hops": 1},
        )
        bb_query, bbq_ms = mcp.call_tool(
            "holix_blackboard",
            {"action": "query", "status": "active", "query": "ApexForge"},
        )
        semantic_ok = (
            int(link_res.get("linked_edges", 0)) >= 1
            and bb_write.get("status") == "active"
            and ann_res.get("annotation_id") is not None
            and len(hop_disc.get("annotations", [])) >= 1
            and len(hop_disc.get("semantic_edges", [])) >= 1
            and len(bb_query.get("entries", [])) >= 1
        )
        semantic_ms = link_ms + bbw_ms + ann_ms + hop_ms + bbq_ms

    raw_tokens = raw_bytes // 4
    holix_tokens = discover_tokens + hydrate_tokens
    reduction_pct = 100.0 * (1.0 - (holix_tokens / max(raw_tokens, 1)))
    return {
        "holix_version": holix_version(),
        "raw_tokens": raw_tokens,
        "discover_tokens": discover_tokens,
        "hydrate_tokens": hydrate_tokens,
        "holix_tokens": holix_tokens,
        "reduction_pct": round(reduction_pct, 2),
        "recall_128": f"{hits}/{len(queries)}",
        "self_heal": "pass" if self_heal_ok else "fail",
        "semantic_memory": "pass" if semantic_ok else "fail",
        "linked_edges": int(link_res.get("linked_edges", 0)),
        "ingest_ms": round(ingest_mount_ms + ingest_local_ms, 1),
        "mcp_query_ms": round(query_ms, 1),
        "semantic_ops_ms": round(semantic_ms, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run offline code_crm benchmark.")
    parser.add_argument("--tokens", type=int, default=160000, help="Target raw corpus tokens.")
    args = parser.parse_args()
    res = run_benchmark(args.tokens)
    for k, v in res.items():
        print(f"{k}={v}")


if __name__ == "__main__":
    main()
