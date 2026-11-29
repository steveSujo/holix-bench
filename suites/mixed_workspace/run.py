#!/usr/bin/env python3
"""Offline multi-format workspace benchmark (mounts + .csv/.eml + semantic memory + drift self-heal)."""

from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from suites.common.holix_client import PersistentHolixMcp, holix_version, run_holix_cli


def run_benchmark(target_tokens: int) -> dict[str, float | int | str]:
    work = ROOT / "corpora" / "mixed_workspace_run"
    if work.exists():
        shutil.rmtree(work)
    local_dir = work / "local"
    mount_dir = work / "mount_shared"
    local_dir.mkdir(parents=True)
    mount_dir.mkdir(parents=True)

    # Generate noisy decoy Markdown files up to target_tokens.
    target_bytes = target_tokens * 4
    filler = "quarterly architecture review filler text without target needle " * 280
    raw_bytes = 0
    idx = 0
    while raw_bytes < target_bytes:
        decoy = f"# Decoy Note {idx}\n\n{filler}\n"
        (local_dir / f"decoy_{idx:03d}.md").write_text(decoy, encoding="utf-8")
        raw_bytes += len(decoy.encode("utf-8"))
        idx += 1

    csv_doc = "id,owner,priority,eta_days\nTASK-BENCH-9042,core-team,1,14\n"
    eml_doc = (
        "From: ops@example.org\r\n"
        "To: eng@example.org\r\n"
        "Subject: RFC-7719\r\n  Review\r\n"
        'Content-Type: multipart/mixed; boundary="B1"\r\n\r\n'
        "--B1\r\nContent-Type: text/plain\r\n\r\n"
        "Please verify NEEDLE-EMAIL-BENCH-7719 for TASK-BENCH-9042 rollout.\r\n"
        "--B1\r\nContent-Type: application/pdf\r\nContent-Transfer-Encoding: base64\r\n\r\n"
        "JVBERi0xLjQKAAAA\r\n--B1--\r\n"
    )
    mount_needle = "# Shared Addendum NEEDLE-MOUNT-BENCH-4917\n\nSection 9: applies to all environments.\n"

    spec_doc = "# Architecture Spec\n\n## Section SPEC-BENCH-9042\nRollout target: core-team.\n"
    (local_dir / "records.csv").write_bytes(csv_doc.encode("utf-8"))
    (local_dir / "thread.eml").write_bytes(eml_doc.encode("utf-8"))
    (local_dir / "spec.md").write_bytes(spec_doc.encode("utf-8"))
    (mount_dir / "addendum.md").write_bytes(mount_needle.encode("utf-8"))
    raw_bytes += (
        len(csv_doc.encode())
        + len(eml_doc.encode())
        + len(spec_doc.encode())
        + len(mount_needle.encode())
    )

    _, ingest_mount_ms = run_holix_cli(["ingest", "."], cwd=mount_dir)
    _, ingest_local_ms = run_holix_cli(["ingest", "."], cwd=local_dir)
    run_holix_cli(["mount", "shared", str(mount_dir), "--rw"], cwd=local_dir)

    queries = [
        ("TASK-BENCH-9042", "records.csv"),
        ("NEEDLE-EMAIL-BENCH-7719", "thread.eml"),
        ("NEEDLE-MOUNT-BENCH-4917", "addendum.md"),
    ]

    discover_tokens = 0
    hydrate_tokens = 0
    hits = 0
    query_ms = 0.0
    thread_ref = "holix://local/thread.eml#b:0-128"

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
                if expected_uri == "thread.eml":
                    thread_ref = matched["ref"]
                hyd, h_ms = mcp.call_tool(
                    "holix_hydrate",
                    {"ref": matched["ref"], "discovery_mode": False},
                )
                query_ms += h_ms
                hydrate_tokens += (int(hyd.get("byte_len", 0)) + 3) // 4

        # Drifted-anchor self-heal check on local repo: edit file past 500ms sync cooldown, re-discover, and hydrate new ref
        time.sleep(0.55)
        drifted = ("# Header\n" * 20) + spec_doc
        (local_dir / "spec.md").write_text(drifted, encoding="utf-8")
        redisc, rd_ms = mcp.call_tool(
            "holix_discover",
            {"query": "SPEC-BENCH-9042", "max_token_budget": 128},
        )
        drifted_proj = next(
            (p for p in redisc.get("projections", []) if "spec.md" in p.get("uri", "")),
            redisc["projections"][0],
        )
        new_ref = drifted_proj["ref"]
        heal, heal_ms = mcp.call_tool(
            "holix_hydrate",
            {"ref": new_ref, "discovery_mode": False},
        )
        self_heal_ok = "SPEC-BENCH-9042" in heal.get("text", "")
        query_ms += rd_ms + heal_ms

        # Semantic memory checks: auto_entities + blackboard + annotation + expand_hops
        link_res, link_ms = mcp.call_tool("holix_link", {"action": "auto_entities"})
        bb_write, bbw_ms = mcp.call_tool(
            "holix_blackboard",
            {
                "action": "write",
                "session_id": "bench",
                "entry_type": "decision",
                "body": "Assign core-team to TASK-BENCH-9042",
                "linked_refs": "holix://local/records.csv#b:0-64",
            },
        )
        ann_res, ann_ms = mcp.call_tool(
            "holix_annotate",
            {
                "target_ref": thread_ref,
                "severity": "warn",
                "summary": "Confirm rollout window before deploy",
            },
        )
        hop_disc, hop_ms = mcp.call_tool(
            "holix_discover",
            {"query": "TASK-BENCH-9042", "max_token_budget": 256, "expand_hops": 1},
        )
        bb_query, bbq_ms = mcp.call_tool(
            "holix_blackboard",
            {"action": "query", "status": "active", "query": "core-team"},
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
    parser = argparse.ArgumentParser(description="Run offline mixed_workspace benchmark.")
    parser.add_argument("--tokens", type=int, default=160000, help="Target raw corpus tokens.")
    args = parser.parse_args()
    res = run_benchmark(args.tokens)
    for k, v in res.items():
        print(f"{k}={v}")


if __name__ == "__main__":
    main()
