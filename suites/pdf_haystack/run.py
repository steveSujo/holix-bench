#!/usr/bin/env python3
"""PDF & Long-Document Retrieval benchmark (AmazonScience/document-haystack + offline synthetic PDFs)."""

from __future__ import annotations

import argparse
import csv
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from suites.common.holix_client import PersistentHolixMcp, holix_version, run_holix_cli


def build_pdf_bytes(title: str, pages: list[str]) -> bytes:
    """Build a valid multi-page PDF 1.4 document with zero external dependencies."""
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")  # placeholder 1
    pages_id = add_obj(b"")    # placeholder 2
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for page_text in pages:
        safe = (
            page_text.replace("\\", "\\\\")
            .replace("(", "\\(")
            .replace(")", "\\)")
        )
        stream = f"BT /F1 11 Tf 48 740 Td ({safe}) Tj ET\n".encode("latin-1", errors="replace")
        content_id = add_obj(
            b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"endstream"
        )
        page_id = add_obj(
            (
                f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
    objects[pages_id - 1] = (
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    )

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    safe_title = title.replace("(", "").replace(")", "")
    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n% {safe_title}\n"
        ).encode("ascii")
    )
    return bytes(out)


def populate_synthetic_pdfs(work: Path, count: int, pages_per_pdf: int) -> list[tuple[str, str]]:
    """Generate multi-page decoy PDFs and 3 target PDFs for offline benchmarking."""
    filler = "Distributed storage telemetry and quarterly index compaction metrics. " * 6
    for i in range(count):
        pages = [f"Decoy Document {i} Page {p + 1}: {filler}" for p in range(pages_per_pdf)]
        (work / f"decoy_archive_{i:03d}.pdf").write_bytes(
            build_pdf_bytes(f"Decoy {i}", pages)
        )

    targets = [
        ("architecture_rfc_2026", "RFC-2026-041", "architecture_rfc_2026.pdf"),
        ("security_advisory_cve_4401", "CVE-2026-4401", "security_advisory_cve_4401.pdf"),
        ("latency_postmortem_q3", "INC-2026-8821", "latency_postmortem_q3.pdf"),
    ]
    queries: list[tuple[str, str]] = []
    for stem, marker, fname in targets:
        pages = [f"{stem} Page {p + 1}: {filler}" for p in range(pages_per_pdf)]
        mid = len(pages) // 2
        pages[mid] = f"{stem} Page {mid + 1}: Target marker {marker} verified on page {mid + 1}."
        (work / fname).write_bytes(build_pdf_bytes(stem, pages))
        queries.append((stem, fname))
    return queries


def main() -> None:
    parser = argparse.ArgumentParser(description="Run pdf_haystack benchmark.")
    parser.add_argument("--budget", type=int, default=256)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--pages", type=int, default=30, help="Pages per synthetic PDF.")
    parser.add_argument("--synthetic", action="store_true", help="Force offline synthetic PDF corpus.")
    args = parser.parse_args()

    work = ROOT / "corpora" / "pdf_haystack_run"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    src_dir = ROOT / "corpora" / "pdf_haystack" / "document-haystack"
    pdfs = [] if args.synthetic else sorted(src_dir.rglob("*.pdf"))[: args.limit]
    mode = "document-haystack"

    if pdfs:
        for pdf in pdfs:
            shutil.copy2(pdf, work / pdf.name)
        queries: list[tuple[str, str]] = [(p.stem, p.name) for p in pdfs]
        csv_files = list(src_dir.rglob("needles_info.csv"))
        if csv_files:
            with csv_files[0].open(newline="", encoding="utf-8", errors="ignore") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    stem = (row.get("file_name") or row.get("pdf_name") or "").strip()
                    if stem and len(queries) < args.limit:
                        queries.append((Path(stem).stem, stem))
    else:
        mode = "synthetic"
        queries = populate_synthetic_pdfs(work, args.limit, args.pages)
        pdfs = sorted(work.glob("*.pdf"))

    raw_bytes = sum(p.stat().st_size for p in work.glob("*.pdf"))
    raw_tokens = raw_bytes // 4
    _, ingest_ms = run_holix_cli(["ingest", "."], cwd=work)

    discover_tokens = 0
    hydrate_tokens = 0
    query_ms = 0.0
    hits = 0
    hydrated_ok = 0
    fail_closed_oversized = 0

    with PersistentHolixMcp(work) as mcp:
        for q, expected_name in queries[: args.limit]:
            disc, d_ms = mcp.call_tool(
                "holix_discover",
                {"query": q, "max_token_budget": args.budget},
            )
            query_ms += d_ms
            discover_tokens += int(disc.get("total_tokens", 0))
            projs = disc.get("projections", [])
            matched = next((p for p in projs if expected_name in p.get("uri", "")), None)
            if matched:
                hits += 1
                if hydrated_ok < 3:
                    try:
                        hyd, h_ms = mcp.call_tool(
                            "holix_hydrate",
                            {"ref": matched["ref"], "discovery_mode": False},
                        )
                        query_ms += h_ms
                        hydrate_tokens += min((int(hyd.get("byte_len", 0)) + 3) // 4, 256)
                        if hyd.get("byte_len", 0) > 0:
                            hydrated_ok += 1
                    except RuntimeError as exc:
                        if "SpanExceedsMaxBytes" not in str(exc):
                            raise
                        fail_closed_oversized += 1

    holix_tokens = discover_tokens + hydrate_tokens
    reduction_pct = 100.0 * (1.0 - (holix_tokens / max(raw_tokens, 1)))
    res = {
        "holix_version": holix_version(),
        "mode": mode,
        "pdfs": len(pdfs),
        "raw_mb": round(raw_bytes / (1024 * 1024), 2),
        "raw_tokens": raw_tokens,
        "discover_tokens": discover_tokens,
        "holix_tokens": holix_tokens,
        "reduction_pct": round(reduction_pct, 2),
        "recall": f"{hits}/{min(len(queries), args.limit)}",
        "hydrated_ok": hydrated_ok,
        "fail_closed_oversized": fail_closed_oversized,
        "ingest_ms": round(ingest_ms, 1),
        "mcp_query_ms": round(query_ms, 1),
    }
    for k, v in res.items():
        print(f"{k}={v}")


if __name__ == "__main__":
    main()
