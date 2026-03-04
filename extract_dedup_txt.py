#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple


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


def kata_to_hira(s: str) -> str:
    # Katakana (ァ-ヶ) -> Hiragana (ぁ-ゖ)
    # Also keep prolonged sound mark "ー" as-is.
    out = []
    for ch in s:
        code = ord(ch)
        if ch == "ー":
            out.append(ch)
            continue
        # Katakana range
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return "".join(out)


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


class YomiMaker:
    def __init__(self, analyzer: str, sudachi_mode: str) -> None:
        self.analyzer = analyzer
        self.sudachi_mode = sudachi_mode
        self._sudachi_tokenizer = None

        if analyzer == "sudachi":
            try:
                from sudachipy import dictionary  # type: ignore
                from sudachipy import tokenizer as _tokenizer  # type: ignore
            except Exception as e:
                raise SystemExit(
                    "SudachiPy not available. Install with:\n"
                    "  pip install -U sudachipy sudachidict_core\n"
                    f"original error: {e}"
                )

            self._sudachi_dict = dictionary.Dictionary()
            self._sudachi_tokenizer = self._sudachi_dict.create()
            self._sudachi_mode_enum = {
                "A": _tokenizer.Tokenizer.SplitMode.A,
                "B": _tokenizer.Tokenizer.SplitMode.B,
                "C": _tokenizer.Tokenizer.SplitMode.C,
            }[sudachi_mode]
        else:
            raise SystemExit(f"unsupported analyzer: {analyzer}")

    def make_yomi_hira(self, text: str) -> str:
        # Sudachi reading_form() returns Katakana for most tokens.
        assert self._sudachi_tokenizer is not None
        ms = self._sudachi_tokenizer.tokenize(text, self._sudachi_mode_enum)

        readings: List[str] = []
        for m in ms:
            r = m.reading_form()
            if not r:
                # Fallback to surface
                r = m.surface()
            readings.append(r)

        yomi_kata = "".join(readings)
        yomi_hira = kata_to_hira(yomi_kata)
        # Normalize spaces a bit
        yomi_hira = re.sub(r"\s+", "", yomi_hira).strip()
        return yomi_hira


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Extract specified fields from collected TSV/JSONL and write deduplicated lines to txt/tsv."
    )
    ap.add_argument("--input", required=True, help="Path to collected.jsonl or collected.tsv")
    ap.add_argument("--out", required=True, help="Output path (txt/tsv).")

    ap.add_argument(
        "--fields",
        default="left_ngram",
        help="Comma-separated field names to extract per record. e.g. left_ngram,right_ngram",
    )
    ap.add_argument("--join", dest="joiner", default="\t", help="Joiner string if multiple fields are used (default: tab)")
    ap.add_argument("--skip_empty", action="store_true", help="Skip lines where all extracted fields are empty")
    ap.add_argument("--strip_symbols", action="store_true", help="Remove symbols/punctuations from output line (except 'ー').")
    ap.add_argument("--lower", action="store_true", help="Lower-case output (useful for Latin fields)")

    # NEW: build yomi<TAB>expected from an n-gram field
    ap.add_argument(
        "--make_yomi_expected_from",
        default="",
        help="If set, ignore --fields and output yomi<TAB>expected, where expected is this field and yomi is its hiragana reading.",
    )
    ap.add_argument(
        "--analyzer",
        choices=["sudachi"],
        default="sudachi",
        help="Analyzer to generate yomi (default: sudachi).",
    )
    ap.add_argument(
        "--sudachi_mode",
        choices=["A", "B", "C"],
        default="C",
        help="Sudachi split mode (A=short, C=long). Default: C",
    )
    args = ap.parse_args()

    in_path = Path(args.input)
    if not in_path.exists():
        raise SystemExit(f"input not found: {in_path}")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ext = in_path.suffix.lower()
    if ext == ".jsonl":
        rows: Iterable[Dict[str, object]] = iter_jsonl(in_path)
    elif ext == ".tsv":
        rows = iter_tsv(in_path)
    else:
        raise SystemExit("input must be .jsonl or .tsv")

    make_pair = bool(args.make_yomi_expected_from.strip())
    yomi_maker: Optional[YomiMaker] = None
    if make_pair:
        yomi_maker = YomiMaker(analyzer=args.analyzer, sudachi_mode=args.sudachi_mode)

    if not make_pair:
        fields = [x.strip() for x in args.fields.split(",") if x.strip()]
        if not fields:
            raise SystemExit("--fields is empty")
    else:
        fields = []

    seen: set[str] = set()
    written = 0

    with out_path.open("w", encoding="utf-8", newline="\n") as out_fp:
        for row in rows:
            if make_pair:
                src = args.make_yomi_expected_from.strip()
                v = row.get(src, "")
                if v is None:
                    v = ""
                expected = str(v).strip()

                if args.strip_symbols:
                    expected_for_yomi = strip_symbols_except_choon(expected)
                else:
                    expected_for_yomi = expected

                if args.skip_empty and not expected_for_yomi.strip():
                    continue

                assert yomi_maker is not None
                yomi = yomi_maker.make_yomi_hira(expected_for_yomi)

                line = f"{yomi}\t{expected}".strip()
            else:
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
