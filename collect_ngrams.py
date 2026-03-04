#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Tuple


# ============================================================
# Robust-ish sentence splitting
# ============================================================

_SENT_END = set("。！？!?")
_OPEN_TO_CLOSE = {
    "(": ")",
    "（": "）",
    "[": "]",
    "［": "］",
    "{": "}",
    "｛": "｝",
    "【": "】",
    "〔": "〕",
    "〈": "〉",
    "《": "》",
    "「": "」",
    "『": "』",
    "“": "”",
    "‘": "’",
    '"': '"',
    "'": "'",
}
_CLOSE_SET = set(_OPEN_TO_CLOSE.values())

_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[・●○◯▪▫■□◆◇※]|[-*#;]|[0-9]+[.)]|[０-９]+[．。）)])")


def _is_bullet_line(line: str) -> bool:
    return bool(_BULLET_PREFIX_RE.match(line))


ProgressHook = Callable[[int, int], None]  # (line_no, bytes_read_total)


def iter_sentences_from_txt_robust(
    path: Path,
    *,
    max_buf_chars: int = 20000,
    progress_hook: ProgressHook | None = None,
) -> Iterator[str]:
    """
    Heuristics:
      - Split at 。！？!? only when NOT inside brackets/quotes.
      - Blank lines flush.
      - Bullet lines are treated as standalone units.
    """
    stack: List[str] = []
    buf: List[str] = []
    buf_len = 0

    line_no = 0
    bytes_read_total = 0

    def norm_and_yield(s: str) -> Iterator[str]:
        s = re.sub(r"\s+", " ", s).strip()
        if s:
            yield s

    def flush_all() -> Iterator[str]:
        nonlocal stack, buf, buf_len
        if not buf:
            return iter(())
        s = "".join(buf)
        buf = []
        buf_len = 0
        stack = []
        return norm_and_yield(s)

    def handle_brackets(ch: str) -> None:
        if ch in _OPEN_TO_CLOSE:
            close = _OPEN_TO_CLOSE[ch]
            # symmetric quotes toggle
            if close == ch:
                if stack and stack[-1] == ch:
                    stack.pop()
                else:
                    stack.append(ch)
            else:
                stack.append(close)
        elif ch in _CLOSE_SET:
            if stack and stack[-1] == ch:
                stack.pop()

    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for raw in f:
            line_no += 1
            # bytes progress (approx but stable)
            bytes_read_total += len(raw.encode("utf-8", "ignore"))
            if progress_hook is not None:
                progress_hook(line_no, bytes_read_total)

            line = raw.rstrip("\n")
            if not line.strip():
                yield from flush_all()
                continue

            if _is_bullet_line(line):
                yield from flush_all()
                text = line.strip()
            else:
                # NOTE: ここで行末にスペースを足すため、Tokenizer が空白トークンを返すケースがある
                text = line.strip() + " "

            for ch in text:
                buf.append(ch)
                buf_len += 1
                handle_brackets(ch)

                if ch in _SENT_END and not stack:
                    yield from flush_all()

                if buf_len >= max_buf_chars:
                    yield from flush_all()

        yield from flush_all()


# ============================================================
# Aho-Corasick with per-pattern "mask" labels
# ============================================================

MASK_LEFT = 1
MASK_RIGHT = 2
MASK_BOTH = 4  # BOTH means "belongs to both-list"; effective flags => LEFT|RIGHT too


def _mask_to_label(mask: int) -> str:
    parts: List[str] = []
    if mask & MASK_LEFT:
        parts.append("left")
    if mask & MASK_RIGHT:
        parts.append("right")
    if mask & MASK_BOTH:
        parts.append("both")
    return "+".join(parts) if parts else ""


@dataclass
class _Node:
    nxt: Dict[str, int]
    fail: int
    out: List[int]  # indexes into patterns list


def _build_automaton(patterns: List[str]) -> List[_Node]:
    nodes: List[_Node] = [_Node(nxt={}, fail=0, out=[])]
    for pi, pat in enumerate(patterns):
        cur = 0
        for ch in pat:
            nx = nodes[cur].nxt.get(ch)
            if nx is None:
                nx = len(nodes)
                nodes[cur].nxt[ch] = nx
                nodes.append(_Node(nxt={}, fail=0, out=[]))
            cur = nx
        nodes[cur].out.append(pi)

    from collections import deque
    q = deque()
    for _, nx in nodes[0].nxt.items():
        nodes[nx].fail = 0
        q.append(nx)

    while q:
        v = q.popleft()
        for ch, nx in nodes[v].nxt.items():
            q.append(nx)
            f = nodes[v].fail
            while f != 0 and ch not in nodes[f].nxt:
                f = nodes[f].fail
            nodes[nx].fail = nodes[f].nxt[ch] if ch in nodes[f].nxt else 0
            nodes[nx].out.extend(nodes[nodes[nx].fail].out)

    return nodes


def _iter_matches(nodes: List[_Node], patterns: List[str], text: str) -> Iterator[Tuple[int, int, int]]:
    state = 0
    for i, ch in enumerate(text):
        while state != 0 and ch not in nodes[state].nxt:
            state = nodes[state].fail
        state = nodes[state].nxt[ch] if ch in nodes[state].nxt else 0

        outs = nodes[state].out
        if outs:
            end = i + 1
            for pi in outs:
                pat = patterns[pi]
                start = end - len(pat)
                if start >= 0:
                    yield (pi, start, end)


# ============================================================
# Tokenization (for morpheme-based n-grams)
# ============================================================

@dataclass
class Tok:
    surface: str
    start: int  # char start (inclusive)
    end: int    # char end (exclusive)
    pos0: str = ""  # 品詞大分類（例: "助詞"）


class Tokenizer:
    def tokenize(self, text: str) -> List[Tok]:
        raise NotImplementedError


class CharTokenizer(Tokenizer):
    def tokenize(self, text: str) -> List[Tok]:
        return [Tok(surface=ch, start=i, end=i + 1, pos0="char") for i, ch in enumerate(text)]


class FugashiTokenizer(Tokenizer):
    def __init__(self) -> None:
        try:
            from fugashi import Tagger  # type: ignore
        except Exception as e:
            raise SystemExit(
                "Tokenizer 'mecab' requires fugashi. Install:\n"
                "  pip install fugashi unidic-lite\n"
                f"Original error: {e}"
            )
        self.tagger = Tagger()

    def _get_pos0(self, w) -> str:
        # unidic-lite の場合、w.feature.pos1 があることが多い
        try:
            pos1 = getattr(getattr(w, "feature", None), "pos1", "")
            if pos1:
                return str(pos1)
        except Exception:
            pass
        # 予備：feature を文字列化して先頭カンマ区切りを使う
        try:
            feat = getattr(w, "feature", "")
            s = str(feat)
            if s:
                return s.split(",")[0]
        except Exception:
            pass
        return ""

    def tokenize(self, text: str) -> List[Tok]:
        toks: List[Tok] = []
        for w in self.tagger(text):
            start = getattr(w, "pos", None)
            surf = w.surface
            if start is None:
                cursor = toks[-1].end if toks else 0
                idx = text.find(surf, cursor)
                start = idx if idx >= 0 else cursor
            end = int(start) + len(surf)
            toks.append(Tok(surface=surf, start=int(start), end=end, pos0=self._get_pos0(w)))
        return toks


class SudachiTokenizer(Tokenizer):
    def __init__(self, mode: str = "C") -> None:
        try:
            from sudachipy import dictionary  # type: ignore
            from sudachipy import tokenizer as sudachi_tokenizer  # type: ignore
        except Exception as e:
            raise SystemExit(
                "Tokenizer 'sudachi' requires SudachiPy. Install:\n"
                "  pip install sudachipy sudachidict_core\n"
                f"Original error: {e}"
            )
        self.tk = dictionary.Dictionary().create()
        self.mode = getattr(sudachi_tokenizer.Tokenizer.SplitMode, mode)

    def tokenize(self, text: str) -> List[Tok]:
        toks: List[Tok] = []
        for m in self.tk.tokenize(text, self.mode):
            pos = ""
            try:
                p = m.part_of_speech()
                pos = p[0] if p else ""
            except Exception:
                pos = ""
            toks.append(Tok(surface=m.surface(), start=m.begin(), end=m.end(), pos0=pos))
        return toks


def _span_to_token_range(toks: List[Tok], start: int, end: int) -> Tuple[int, int]:
    """
    Map character [start, end) to token indices [ti0, ti1] inclusive.
    If nothing overlaps, return (-1, -1).
    """
    ti0 = -1
    ti1 = -1
    for i, t in enumerate(toks):
        if t.end <= start:
            continue
        if t.start >= end:
            break
        if ti0 < 0:
            ti0 = i
        ti1 = i
    return (ti0, ti1)


# ============================================================
# n-gram token filtering:
#  - drop spaces / numbers
#  - if token-count>=3 and leading token is particle, drop ONLY the leading particle
# ============================================================

_NUM_TOKEN_RE = re.compile(r"^[0-9０-９]+$")


def _is_noise_ngram_token(surf: str) -> bool:
    if not surf or surf.strip() == "":
        return True
    if _NUM_TOKEN_RE.match(surf):
        return True
    return False


def _is_particle_token(tok: Tok) -> bool:
    return tok.pos0 == "助詞"


def _maybe_drop_leading_particle(picked: List[Tok], *, min_len: int = 3) -> List[Tok]:
    if len(picked) >= min_len and picked and _is_particle_token(picked[0]):
        return picked[1:]
    return picked


def _join_surfaces_filtered(toks: List[Tok]) -> str:
    return "".join(t.surface for t in toks if not _is_noise_ngram_token(t.surface))


def _token_ngram_left(toks: List[Tok], ti_end: int, n: int) -> str:
    if n <= 0 or ti_end < 0:
        return ""
    picked: List[Tok] = []
    i = ti_end
    while i >= 0 and len(picked) < n:
        t = toks[i]
        if not _is_noise_ngram_token(t.surface):
            picked.append(t)
        i -= 1
    picked.reverse()
    picked = _maybe_drop_leading_particle(picked, min_len=3)
    return _join_surfaces_filtered(picked)


def _token_ngram_right(toks: List[Tok], ti_start: int, n: int) -> str:
    if n <= 0 or ti_start < 0:
        return ""
    picked: List[Tok] = []
    i = ti_start
    while i < len(toks) and len(picked) < n:
        t = toks[i]
        if not _is_noise_ngram_token(t.surface):
            picked.append(t)
        i += 1
    picked = _maybe_drop_leading_particle(picked, min_len=3)
    return _join_surfaces_filtered(picked)


# ============================================================
# Symbol stripping for ngrams (keep ー only)
# ============================================================

def strip_symbols_except_choon(s: str) -> str:
    """
    Remove Unicode punctuation/symbol chars except 'ー' (U+30FC).
    Collapse whitespace.
    """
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


# ============================================================
# IO helpers
# ============================================================

def _safe_filename(name: str) -> str:
    s = re.sub(r"[\\/:*?\"<>|\s]+", "_", name.strip())
    return s if s else "EMPTY"


def _open_writer(out_path: Path):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    return out_path.open("w", encoding="utf-8", newline="\n")


def _write_tsv_line(fp, cols: List[str]) -> None:
    fp.write("\t".join(c.replace("\t", " ").replace("\n", " ") for c in cols) + "\n")


def _write_jsonl_line(fp, obj: dict) -> None:
    fp.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _tail(s: str, n: int) -> str:
    return s[-n:] if n > 0 and len(s) > n else (s if n > 0 else s)


def _head(s: str, n: int) -> str:
    return s[:n] if n > 0 else s


def _read_targets_file(path: Path) -> List[str]:
    if not path.exists():
        raise SystemExit(f"targets file not found: {path}")
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    return [ln.strip() for ln in lines if ln.strip()]


def _merge_targets(
    *,
    legacy_targets_txt: Path | None,
    left_txt: Path | None,
    right_txt: Path | None,
    both_txt: Path | None,
) -> Tuple[List[str], List[int]]:
    """
    Returns:
      patterns: list[str] unique patterns
      masks:    list[int]  pattern -> mask bits
    """
    pat2mask: Dict[str, int] = {}

    # legacy: treat as BOTH (left+right)
    if legacy_targets_txt is not None:
        for t in _read_targets_file(legacy_targets_txt):
            pat2mask[t] = pat2mask.get(t, 0) | (MASK_LEFT | MASK_RIGHT)

    if left_txt is not None:
        for t in _read_targets_file(left_txt):
            pat2mask[t] = pat2mask.get(t, 0) | MASK_LEFT

    if right_txt is not None:
        for t in _read_targets_file(right_txt):
            pat2mask[t] = pat2mask.get(t, 0) | MASK_RIGHT

    if both_txt is not None:
        for t in _read_targets_file(both_txt):
            pat2mask[t] = pat2mask.get(t, 0) | MASK_BOTH | MASK_LEFT | MASK_RIGHT

    if not pat2mask:
        raise SystemExit(
            "No targets provided. Use --targets_left_txt/--targets_right_txt/--targets_both_txt (or legacy --targets_txt)."
        )

    patterns = list(pat2mask.keys())
    masks = [pat2mask[p] for p in patterns]
    return patterns, masks


# ============================================================
# Progress
# ============================================================

def _fmt_bytes(n: int) -> str:
    # 1024-based
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    x = float(n)
    for u in units:
        if x < 1024.0 or u == units[-1]:
            if u == "B":
                return f"{int(x)}{u}"
            return f"{x:.2f}{u}"
        x /= 1024.0
    return f"{n}B"


@dataclass
class Progress:
    total_bytes: int
    enabled: bool
    every_lines: int
    every_sec: float

    start_t: float = 0.0
    last_t: float = 0.0
    last_line_reported: int = 0

    # live stats
    bytes_read: int = 0
    lines: int = 0
    sentences: int = 0
    matches: int = 0
    last_target: str = ""

    def start(self) -> None:
        self.start_t = time.monotonic()
        self.last_t = self.start_t

    def on_line(self, line_no: int, bytes_read_total: int) -> None:
        if not self.enabled:
            return
        self.lines = line_no
        self.bytes_read = bytes_read_total
        self._maybe_report(force=False)

    def on_sentence(self) -> None:
        self.sentences += 1
        self._maybe_report(force=False)

    def on_match_written(self, target: str, total_written: int) -> None:
        self.matches = total_written
        self.last_target = target
        self._maybe_report(force=False)

    def finish(self) -> None:
        if not self.enabled:
            return
        self._maybe_report(force=True)
        sys.stderr.write("\n")
        sys.stderr.flush()

    def _maybe_report(self, *, force: bool) -> None:
        if not self.enabled:
            return
        now = time.monotonic()
        time_ok = (now - self.last_t) >= self.every_sec
        lines_ok = (self.lines - self.last_line_reported) >= self.every_lines

        if not force and not (time_ok and lines_ok):
            return

        elapsed = max(1e-6, now - self.start_t)
        sps = self.sentences / elapsed
        mps = self.matches / elapsed

        pct = 0.0
        if self.total_bytes > 0:
            pct = min(100.0, (self.bytes_read / self.total_bytes) * 100.0)

        msg = (
            f"\r[progress] "
            f"bytes={_fmt_bytes(self.bytes_read)}/{_fmt_bytes(self.total_bytes)} ({pct:5.1f}%) "
            f"lines={self.lines:,} sents={self.sentences:,} matches={self.matches:,} "
            f"sents/s={sps:,.1f} matches/s={mps:,.1f}"
        )
        if self.last_target:
            msg += f" last_target={self.last_target}"

        # pad to overwrite previous
        msg += " " * 10

        sys.stderr.write(msg)
        sys.stderr.flush()
        self.last_t = now
        self.last_line_reported = self.lines


# ============================================================
# Main
# ============================================================

def main() -> None:
    ap = argparse.ArgumentParser(
        description="Collect sentences containing targets from Wikipedia TXT, with token (morpheme) n-grams and contexts. Supports separate target lists for left/right/both."
    )
    ap.add_argument("--corpus", required=True, help="Path to Wikipedia corpus txt")

    ap.add_argument("--targets_txt", default="", help="[legacy] single targets file. Treated as BOTH (left+right). Prefer --targets_left_txt/--targets_right_txt/--targets_both_txt.")
    ap.add_argument("--targets_left_txt", default="", help="Targets file for LEFT features (left_ngram).")
    ap.add_argument("--targets_right_txt", default="", help="Targets file for RIGHT features (right_ngram).")
    ap.add_argument("--targets_both_txt", default="", help="Targets file for BOTH features (left+right).")

    ap.add_argument("--out_dir", default="out/collect", help="Output directory")
    ap.add_argument("--format", choices=["tsv", "jsonl"], default="tsv", help="Output format")
    ap.add_argument("--split", choices=["merge", "per_target"], default="merge", help="Write one file or one file per target")

    # token count (NOT chars)
    ap.add_argument("--left_ngram", type=int, default=0, help="N TOKENS ending at match token end (includes target token(s)). 0 disables.")
    ap.add_argument("--right_ngram", type=int, default=0, help="N TOKENS starting at match token start (includes target token(s)). 0 disables.")

    # Your requested behavior: if not specified (0), output empty
    ap.add_argument("--left_context_max", type=int, default=0, help="Keep only last N chars of left_context. 0 = DISABLE (empty).")
    ap.add_argument("--right_context_max", type=int, default=0, help="Keep only first N chars of right_context. 0 = DISABLE (empty).")

    ap.add_argument("--context_window", type=int, default=0, help="If >0, also output fixed window: leftW + target + rightW")
    ap.add_argument("--max_buf_chars", type=int, default=20000, help="Sentence splitter buffer safety limit")

    ap.add_argument("--dedup", action="store_true", help="Deduplicate identical (target, sentence) pairs")
    ap.add_argument("--max_per_target", type=int, default=0, help="Stop writing after N matches per target (0 = unlimited).")
    ap.add_argument("--max_total", type=int, default=0, help="Stop writing after N matches overall (0 = unlimited).")

    ap.add_argument("--tokenizer", choices=["mecab", "sudachi", "char"], default="mecab", help="Tokenizer for n-grams: mecab (fugashi), sudachi, or char.")
    ap.add_argument("--sudachi_mode", choices=["A", "B", "C"], default="C", help="Sudachi split mode (only used when --tokenizer sudachi).")

    ap.add_argument(
        "--strip_symbols",
        action="store_true",
        help="Remove symbols/punctuations from left_ngram/right_ngram only (except 'ー').",
    )

    # progress
    ap.add_argument("--progress", action="store_true", help="Show progress to stderr.")
    ap.add_argument("--progress_every_lines", type=int, default=5000, help="Progress refresh requires at least this many new lines.")
    ap.add_argument("--progress_every_sec", type=float, default=1.0, help="Progress refresh requires at least this many seconds.")

    args = ap.parse_args()

    corpus_path = Path(args.corpus)
    if not corpus_path.exists():
        raise SystemExit(f"corpus not found: {corpus_path}")

    total_bytes = 0
    try:
        total_bytes = corpus_path.stat().st_size
    except Exception:
        total_bytes = 0

    prog = Progress(
        total_bytes=total_bytes,
        enabled=bool(args.progress),
        every_lines=max(1, int(args.progress_every_lines)),
        every_sec=max(0.05, float(args.progress_every_sec)),
    )
    prog.start()

    legacy = Path(args.targets_txt) if args.targets_txt else None
    left_txt = Path(args.targets_left_txt) if args.targets_left_txt else None
    right_txt = Path(args.targets_right_txt) if args.targets_right_txt else None
    both_txt = Path(args.targets_both_txt) if args.targets_both_txt else None

    patterns, masks = _merge_targets(
        legacy_targets_txt=legacy,
        left_txt=left_txt,
        right_txt=right_txt,
        both_txt=both_txt,
    )
    nodes = _build_automaton(patterns)

    # Tokenizer selection
    if args.tokenizer == "mecab":
        tokenizer: Tokenizer = FugashiTokenizer()
    elif args.tokenizer == "sudachi":
        tokenizer = SudachiTokenizer(mode=args.sudachi_mode)
    else:
        tokenizer = CharTokenizer()

    out_dir = Path(args.out_dir)
    writers: Dict[str, any] = {}
    merge_key = "__MERGE__"

    header_cols = [
        "target",
        "target_group",
        "left_ngram",
        "right_ngram",
        "left_context",
        "right_context",
    ]
    if args.context_window > 0:
        header_cols += ["window_text", "window_left", "window_right"]
    header_cols += ["sentence", "match_start", "match_end"]

    def get_writer_for(target: str):
        if args.split == "merge":
            key = merge_key
            if key not in writers:
                out_path = out_dir / f"collected.{args.format}"
                writers[key] = _open_writer(out_path)
                if args.format == "tsv":
                    _write_tsv_line(writers[key], header_cols)
            return writers[key]
        else:
            key = target
            if key not in writers:
                out_path = out_dir / f"{_safe_filename(target)}.{args.format}"
                writers[key] = _open_writer(out_path)
                if args.format == "tsv":
                    _write_tsv_line(writers[key], header_cols)
            return writers[key]

    seen_pairs = set()  # (target, sentence)
    per_target_count: Dict[str, int] = {}
    total_written = 0

    def can_write(target: str) -> bool:
        if args.max_total > 0 and total_written >= args.max_total:
            return False
        if args.max_per_target > 0 and per_target_count.get(target, 0) >= args.max_per_target:
            return False
        return True

    def note_written(target: str) -> None:
        nonlocal total_written
        per_target_count[target] = per_target_count.get(target, 0) + 1
        total_written += 1
        prog.on_match_written(target, total_written)

    def on_line(line_no: int, bytes_read_total: int) -> None:
        prog.on_line(line_no, bytes_read_total)

    for sent in iter_sentences_from_txt_robust(
        corpus_path,
        max_buf_chars=args.max_buf_chars,
        progress_hook=on_line if args.progress else None,
    ):
        prog.on_sentence()

        if args.max_total > 0 and total_written >= args.max_total:
            break

        toks = tokenizer.tokenize(sent)

        for (pi, start, end) in _iter_matches(nodes, patterns, sent):
            target = patterns[pi]
            mask = masks[pi]

            if not can_write(target):
                continue

            if args.dedup:
                key = (target, sent)
                if key in seen_pairs:
                    continue
                seen_pairs.add(key)

            left_ctx = _tail(sent[:start], args.left_context_max) if args.left_context_max > 0 else ""
            right_ctx = _head(sent[end:], args.right_context_max) if args.right_context_max > 0 else ""

            left_ng = ""
            right_ng = ""

            ti0, ti1 = _span_to_token_range(toks, start, end)

            if (mask & MASK_LEFT) and args.left_ngram > 0:
                left_ng = _token_ngram_left(toks, ti1, args.left_ngram)
            if (mask & MASK_RIGHT) and args.right_ngram > 0:
                right_ng = _token_ngram_right(toks, ti0, args.right_ngram)

            if args.strip_symbols:
                left_ng = strip_symbols_except_choon(left_ng)
                right_ng = strip_symbols_except_choon(right_ng)

            # last safety: remove any whitespace that slipped in
            left_ng = re.sub(r"\s+", "", left_ng)
            right_ng = re.sub(r"\s+", "", right_ng)

            window_text = ""
            window_left = ""
            window_right = ""
            if args.context_window > 0:
                w = args.context_window
                window_left = sent[max(0, start - w):start]
                window_right = sent[end:min(len(sent), end + w)]
                window_text = window_left + target + window_right

            group_label = _mask_to_label(mask)

            fp = get_writer_for(target)
            if args.format == "tsv":
                cols = [target, group_label, left_ng, right_ng, left_ctx, right_ctx]
                if args.context_window > 0:
                    cols += [window_text, window_left, window_right]
                cols += [sent, str(start), str(end)]
                _write_tsv_line(fp, cols)
            else:
                obj = {
                    "target": target,
                    "target_group": group_label,
                    "left_ngram": left_ng,
                    "right_ngram": right_ng,
                    "left_context": left_ctx,
                    "right_context": right_ctx,
                    "sentence": sent,
                    "match_start": start,
                    "match_end": end,
                }
                if args.context_window > 0:
                    obj["window_text"] = window_text
                    obj["window_left"] = window_left
                    obj["window_right"] = window_right
                _write_jsonl_line(fp, obj)

            note_written(target)

            if args.max_total > 0 and total_written >= args.max_total:
                break

        if args.max_total > 0 and total_written >= args.max_total:
            break

    for fp in writers.values():
        fp.close()

    prog.finish()

    print(
        f"done: matches_written={total_written} out_dir={out_dir} "
        f"(max_per_target={args.max_per_target}, max_total={args.max_total}, context_window={args.context_window}, tokenizer={args.tokenizer})"
    )


if __name__ == "__main__":
    main()
