#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional


def strip_symbols_except_choon(s: str) -> str:
    out = []
    for ch in s:
        if ch == "ー":
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat and cat[0] in ("P", "S"):
            continue
        out.append(ch)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def iter_jsonl(path: Path) -> Iterator[Dict[str, object]]:
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            yield json.loads(line)


def iter_tsv(path: Path) -> Iterator[Dict[str, str]]:
    """
    Assumes first line is header.
    """
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        header: Optional[List[str]] = None
        for raw in f:
            line = raw.rstrip("\n")
            if not line.strip():
                continue
            cols = line.split("\t")
            if header is None:
                header = cols
                continue
            row = {header[i]: (cols[i] if i < len(cols) else "") for i in range(len(header))}
            yield row


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Extract specified fields from collected TSV/JSONL and write deduplicated lines to txt."
    )
    ap.add_argument("--input", required=True, help="Path to collected.jsonl or collected.tsv")
    ap.add_argument("--out", required=True, help="Output txt path")
    ap.add_argument(
        "--fields",
        default="left_ngram",
        help="Comma-separated field names to extract per record. e.g. left_ngram,right_ngram",
    )
    ap.add_argument("--join", dest="joiner", default="\t", help="Joiner string if multiple fields are used (default: tab)")
    ap.add_argument("--skip_empty", action="store_true", help="Skip lines where all extracted fields are empty")
    ap.add_argument("--strip_symbols", action="store_true", help="Remove symbols/punctuations from output line (except 'ー').")
    ap.add_argument("--lower", action="store_true", help="Lower-case output (useful for Latin fields)")
    args = ap.parse_args()

    in_path = Path(args.input)
    if not in_path.exists():
        raise SystemExit(f"input not found: {in_path}")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    fields = [x.strip() for x in args.fields.split(",") if x.strip()]
    if not fields:
        raise SystemExit("--fields is empty")

    ext = in_path.suffix.lower()
    if ext == ".jsonl":
        rows: Iterable[Dict[str, object]] = iter_jsonl(in_path)
    elif ext == ".tsv":
        rows = iter_tsv(in_path)
    else:
        raise SystemExit("input must be .jsonl or .tsv")

    seen: set[str] = set()
    written = 0

    with out_path.open("w", encoding="utf-8", newline="\n") as out_fp:
        for row in rows:
            vals: List[str] = []
            for k in fields:
                v = row.get(k, "")
                if v is None:
                    v = ""
                vals.append(str(v))
            if args.skip_empty and all(not v.strip() for v in vals):
                continue

            line = args.joiner.join(vals).strip()
            if args.lower:
                line = line.lower()
            if args.strip_symbols:
                line = strip_symbols_except_choon(line)

            if not line:
                continue
            if line in seen:
                continue
            seen.add(line)
            out_fp.write(line + "\n")
            written += 1

    print(f"done: wrote={written} out={out_path} unique={len(seen)}")


if __name__ == "__main__":
    main()
