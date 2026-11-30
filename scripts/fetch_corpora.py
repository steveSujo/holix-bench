#!/usr/bin/env python3
"""On-demand bounded corpus fetcher for holix-bench."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPORA = ROOT / "corpora"


def dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return total / (1024 * 1024)


def fetch_text_niah(limit: int, max_mb: float) -> None:
    dest = CORPORA / "text_niah"
    dest.mkdir(parents=True, exist_ok=True)
    repo_dir = dest / "needle-in-a-haystack"
    if not repo_dir.exists():
        print("[fetch] Cloning gkamradt/needle-in-a-haystack (shallow)...")
        subprocess.run(
            [
                "git",
                "clone",
                "--depth",
                "1",
                "https://github.com/gkamradt/needle-in-a-haystack.git",
                str(repo_dir),
            ],
            check=True,
        )
    essays_src = repo_dir / "needlehaystack" / "PaulGrahamEssays"
    essays_dst = dest / "PaulGrahamEssays"
    essays_dst.mkdir(parents=True, exist_ok=True)
    if essays_src.exists():
        files = sorted(essays_src.glob("*.txt"))[:limit]
        for f in files:
            if dir_size_mb(essays_dst) >= max_mb:
                print(f"[fetch] Reached --max-mb={max_mb} cap in {essays_dst}")
                break
            shutil.copy2(f, essays_dst / f.name)
        print(f"[fetch] Copied {len(list(essays_dst.glob('*.txt')))} Paul Graham essays.")


def fetch_pdf_haystack(limit: int, max_mb: float) -> None:
    try:
        from huggingface_hub import HfApi, hf_hub_download
    except ImportError:
        print(
            "Install huggingface_hub first: pip install huggingface_hub",
            file=sys.stderr,
        )
        sys.exit(1)

    dest = CORPORA / "pdf_haystack" / "document-haystack"
    dest.mkdir(parents=True, exist_ok=True)
    api = HfApi()
    print("[fetch] Listing AmazonScience/document-haystack PDF and metadata files...")
    repo_files = api.list_repo_files(
        repo_id="AmazonScience/document-haystack", repo_type="dataset"
    )
    wanted = [
        f
        for f in repo_files
        if f.endswith("needles_info.csv")
        or (f.lower().endswith(".pdf") and "/images/" not in f.lower())
    ]
    downloaded = 0
    for rel in wanted:
        if downloaded >= limit:
            break
        if dir_size_mb(dest) >= max_mb:
            print(f"[fetch] Reached --max-mb={max_mb} cap in {dest}")
            break
        hf_hub_download(
            repo_id="AmazonScience/document-haystack",
            repo_type="dataset",
            filename=rel,
            local_dir=str(dest),
        )
        downloaded += 1
    print(f"[fetch] Downloaded {downloaded} files into {dest}.")


def fetch_hf_snapshot(repo_id: str, subdir: str, limit: int, max_mb: float) -> None:
    try:
        from huggingface_hub import HfApi, hf_hub_download
    except ImportError:
        print(
            "Install huggingface_hub first: pip install huggingface_hub",
            file=sys.stderr,
        )
        sys.exit(1)

    dest = CORPORA / subdir
    dest.mkdir(parents=True, exist_ok=True)
    api = HfApi()
    files = api.list_repo_files(repo_id=repo_id, repo_type="dataset")
    count = 0
    for rel in files:
        if count >= limit or dir_size_mb(dest) >= max_mb:
            break
        if rel.startswith(".git"):
            continue
        hf_hub_download(
            repo_id=repo_id,
            repo_type="dataset",
            filename=rel,
            local_dir=str(dest),
        )
        count += 1
    print(f"[fetch] Downloaded {count} files from {repo_id} into {dest}.")


def fetch_linux_kernel(full: bool = False) -> None:
    dest = CORPORA / "linux_kernel" / "linux"
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        if full:
            print("[fetch] Cloning torvalds/linux (--depth 1 full tree)...")
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "https://github.com/torvalds/linux.git",
                    str(dest),
                ],
                check=True,
            )
        else:
            print("[fetch] Cloning torvalds/linux (sparse: mm, include/linux, drivers/nvme)...")
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--filter=blob:none",
                    "--sparse",
                    "https://github.com/torvalds/linux.git",
                    str(dest),
                ],
                check=True,
            )
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(dest),
                    "sparse-checkout",
                    "set",
                    "mm",
                    "include/linux",
                    "drivers/nvme",
                ],
                check=True,
            )
    elif full:
        subprocess.run(["git", "-C", str(dest), "sparse-checkout", "disable"], check=True)
    print(f"[fetch] Linux kernel corpus ready at {dest} ({dir_size_mb(dest):.2f} MB).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch bounded corpora for holix-bench.")
    parser.add_argument(
        "--suite",
        choices=["all", "text_niah", "pdf_haystack", "mm_niah", "vhs", "linux_kernel"],
        default="text_niah",
        help="Benchmark suite corpus to fetch (default: text_niah).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Maximum files to download per suite (default: 20).",
    )
    parser.add_argument(
        "--max-mb",
        type=float,
        default=250.0,
        help="Maximum download budget in MiB per suite (default: 250).",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Fetch full tree for linux_kernel instead of sparse mm/include/nvme subset.",
    )
    args = parser.parse_args()

    if args.suite in ("all", "text_niah"):
        fetch_text_niah(args.limit, args.max_mb)
    if args.suite in ("all", "pdf_haystack"):
        fetch_pdf_haystack(args.limit, args.max_mb)
    if args.suite in ("all", "mm_niah"):
        fetch_hf_snapshot("OpenGVLab/MM-NIAH", "mm_niah", args.limit, args.max_mb)
    if args.suite in ("all", "vhs"):
        fetch_hf_snapshot("tsunghanwu/visual_haystacks", "vhs", args.limit, args.max_mb)
    if args.suite == "linux_kernel":
        fetch_linux_kernel(full=args.full)


if __name__ == "__main__":
    main()
