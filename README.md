# holix-bench

`holix-bench` is the external benchmark harness repository for [`holix`](https://github.com/steveSujo/holix). Only the Python harnesses, corpus fetcher, and recorded Markdown result tables live in Git so that multi-gigabyte downloaded corpora stay gitignored inside `corpora/`.

## Suites

| Suite | Target Corpora | What It Stresses in `holix` |
| :--- | :--- | :--- |
| `suites/mixed_workspace` | Synthetic local `.csv`/`.eml` + mounted `.md` + decoys | Multi-repo federated mounts, tabular/email slicers, semantic memory, `Recall@128`, and drift self-healing |
| `suites/text_niah` | `gkamradt/needle-in-a-haystack` (Paul Graham essays) + `RULER` | `32k` to `128k+` token scaling at `max_token_budget = 128` over persistent `holix serve` |
| `suites/pdf_haystack` | Offline multi-page PDF generator or `AmazonScience/document-haystack` | Multi-page PDF page extraction (`lopdf`), `prose.rs` folding, and `#p:N` hydration |
| `suites/linux_kernel` | `torvalds/linux` (sparse `mm`/`include/linux`/`drivers/nvme` or full tree) | Kernel-scale ingest footprint, caller discovery (`folio_lock`), and comment-to-code retrieval |

## Prerequisites

Install `holix` (`v1.0.0` or newer) on `PATH`:

```bash
cargo install holix-cli --locked
```

Python `3.10+` runs `suites/mixed_workspace` and `suites/text_niah` with zero third-party packages. To fetch Hugging Face PDF or multimodal datasets, install `huggingface_hub`:

```bash
pip install huggingface_hub
```

## Quickstart

Run the offline multi-format workspace benchmark (`~164k` tokens):

```bash
python suites/mixed_workspace/run.py --tokens 160000
```

Run the `32k` / `64k` / `128k` text haystack sweep:

```bash
python suites/text_niah/run.py --lengths 32768 65536 131072
```

Run the offline multi-page PDF benchmark (`--synthetic` or automatic offline fallback):

```bash
python suites/pdf_haystack/run.py --limit 20 --pages 30 --budget 256
```

Fetch bounded external corpora subsets on demand (`--limit` file cap and `--max-mb` download cap):

```bash
python scripts/fetch_corpora.py --suite text_niah --limit 20 --max-mb 50
python scripts/fetch_corpora.py --suite pdf_haystack --limit 20 --max-mb 250
python suites/pdf_haystack/run.py --limit 10 --budget 256
python scripts/fetch_corpora.py --suite linux_kernel
python suites/linux_kernel/run.py
```

## Recorded Results

See [results/v1.0.0.md](results/v1.0.0.md), [results/v1.2.0.md](results/v1.2.0.md), [results/v1.3.0.md](results/v1.3.0.md), [results/v1.4.0.md](results/v1.4.0.md), and [results/v1.5.0.md](results/v1.5.0.md) for full run logs.

| Version | Suite | Raw Input | Holix Tokens | Reduction | Recall | Ingest Time | MCP Latency |
| :--- | :--- | :--- | ---: | ---: | :---: | ---: | ---: |
| `v1.5.0` | [`suites/linux_kernel`](suites/linux_kernel/run.py) | `7,921,288` tokens (`3,119` kernel files, `30.22 MB`) | `709` | `99.991%` | `4/4` | `~29.9 min` (`6.7 min` `index.db` + `23.2 min` `router.vdb`; hit `30 min` timeout) | `66.3 s` (`1.1 min`, `66,323.0 ms`) |
| `v1.5.0` | [`suites/mixed_workspace`](suites/mixed_workspace/run.py) | `161,574` tokens | `101` | `99.94%` | `3/3` | `3,537.2 ms` | `523.6 ms` |
| `v1.5.0` | [`suites/text_niah`](suites/text_niah/run.py) (`131k`) | `131,212` tokens | `23` | `99.98%` | `1/1` | `2,001.5 ms` | `93.0 ms` |
| `v1.5.0` | [`suites/pdf_haystack`](suites/pdf_haystack/run.py) (`document-haystack`) | `54.14 MB` (`6` PDFs, `> 4 MiB` each) | `1,799` | — | `6/6` | `8,214.3 ms` | `4,724.7 ms` |

Built for [`steveSujo/holix`](https://github.com/steveSujo/holix).

## License

Dual-licensed under `MIT OR Apache-2.0` ([LICENSE-MIT](LICENSE-MIT), [LICENSE-APACHE](LICENSE-APACHE)).
