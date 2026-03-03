#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Set

def main() -> None:
    ap = argparse.ArgumentParser(
        description="Build plain-text corpus from a Hugging Face dataset (hpprc/wikipedia-20240101)."
    )
    ap.add_argument("--mode", choices=["stream", "download"], default="stream",
                    help="stream: iterate without downloading full dataset; download: cache locally via datasets")
    ap.add_argument("--dataset", default="hpprc/wikipedia-20240101", help="HF dataset repo id")
    ap.add_argument("--split", default="train", help="split name (default: train)")
    ap.add_argument("--text_field", default="text", help="field name containing article text")
    ap.add_argument("--title_field", default="title", help="field name containing title")
    ap.add_argument("--out_txt", default="data/jawiki.txt", help="output corpus txt path")
    ap.add_argument("--max_rows", type=int, default=0, help="limit rows for quick tests (0 = unlimited)")
    ap.add_argument("--min_chars", type=int, default=200, help="skip rows shorter than this")
    ap.add_argument("--with_title", action="store_true", help="prepend title line before text")
    ap.add_argument("--dedup_id", action="store_true", help="deduplicate by id field if present")
    ap.add_argument("--id_field", default="id", help="field name for dedup id")
    args = ap.parse_args()

    try:
        from datasets import load_dataset
    except Exception as e:
        raise SystemExit(
            "Missing dependency. Install with: pip install -U datasets pyarrow\n"
            f"Original error: {e}"
        )

    out_path = Path(args.out_txt)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    streaming = (args.mode == "stream")
    ds = load_dataset(args.dataset, split=args.split, streaming=streaming)  # type: ignore

    seen: Optional[Set[str]] = set() if args.dedup_id else None
    written = 0
    seen_rows = 0

    with out_path.open("w", encoding="utf-8", newline="\n") as f:
        for row in ds:
            seen_rows += 1
            if args.max_rows > 0 and seen_rows > args.max_rows:
                break

            # dedup
            if seen is not None and args.id_field in row and row[args.id_field] is not None:
                rid = str(row[args.id_field])
                if rid in seen:
                    continue
                seen.add(rid)

            text = row.get(args.text_field, "")
            if not isinstance(text, str):
                continue
            text = text.strip()
            if len(text) < args.min_chars:
                continue

            if args.with_title:
                title = row.get(args.title_field, "")
                if isinstance(title, str) and title.strip():
                    f.write(title.strip())
                    f.write("\n")

            f.write(text)
            f.write("\n\n")
            written += 1

    print(f"done: rows_seen={seen_rows} rows_written={written} out={out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
