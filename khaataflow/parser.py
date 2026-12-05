"""Noise-tolerant Hinglish quantity parser.

Design rule: the parser may *correct* noisy tokens, but every correction is
recorded as a flag. Flags force an explicit spoken confirmation upstream, so a
transcription slip can slow the user down but cannot silently change a ledger.
Anything genuinely ambiguous raises Clarify with a Hinglish question.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from fractions import Fraction

from . import lexicon as L
from .catalog import SKUS


class Clarify(Exception):
    """Input is unusable or ambiguous; `speak` is a Hinglish question for the user."""

    def __init__(self, code: str, speak: str, **detail):
        super().__init__(f"{code}: {speak}")
        self.code, self.speak, self.detail = code, speak, detail


def _sku_vocab() -> set[str]:
    out: set[str] = set()
    for s in SKUS:
        for a in s.aliases:
            out.update(tokenize(a, _raw=True))
        out.update(tokenize(s.name, _raw=True))
    return out


_PUNCT = re.compile(r"[\s,;:!?()\"'\-/|।\[\]{}]+")


def tokenize(text: str, _raw: bool = False) -> list[str]:
    text = text.lower().translate(L.DEVA_DIGITS).replace("%", " percent ")
    text = re.sub(r"(?<=\d)(?=[^\W\d_])|(?<=[^\W\d_])(?=\d)", " ", text)  # "10pcs" -> "10 pcs"
    toks = [t.strip(".") for t in _PUNCT.split(text)]
    toks = [t for t in toks if t]
    return toks if _raw else [L.DEVANAGARI.get(t, t) for t in toks]


_NUM_UNIT_DMG_VOCAB = sorted(
    set(L.NUMBER_WORDS) | set(L.MULTIPLIERS) | set(L.FRACTIONS) | set(L.MODIFIERS)
    | set(L.UNIT_ALIASES) | set(L.DAMAGE_WORDS)
)
_DIGITS = re.compile(r"^\d+(\.\d+)?$")


def classify_exact(tok: str):
    if _DIGITS.match(tok):
        return ("NUM", Fraction(tok))
    if tok in L.NUMBER_WORDS:
        return ("NUM", Fraction(L.NUMBER_WORDS[tok]))
    if tok in L.MULTIPLIERS:
        return ("MULT", Fraction(L.MULTIPLIERS[tok]))
    if tok in L.FRACTIONS:
        return ("NUM", L.FRACTIONS[tok])
    if tok in L.MODIFIERS:
        return ("MOD", L.MODIFIERS[tok])
    if tok in L.UNIT_ALIASES:
        return ("UNIT", tok)
    if tok in L.PERCENT:
        return ("PCT", None)
    if tok in L.CONNECTORS:
        return ("CONN", None)
    if tok in L.CORRECTION_MARKERS:
        return ("MARK", None)
    if tok in L.DAMAGE_WORDS:
        return ("DMG", L.DAMAGE_WORDS[tok])
    if tok in L.FILLERS:
        return ("FILL", None)
    return None


def _classify(tok: str, sku_vocab: set[str], flags: set[str]):
    c = classify_exact(tok)
    if c:
        return c
    if tok in L.AMBIG_NUM:                 # saath/sath: number only before a unit (decided in _segment)
        return ("FILL", None)
    if len(tok) >= 4 and not _DIGITS.match(tok):
        if tok in sku_vocab:
            return ("OTHER", tok)
        cands = difflib.get_close_matches(tok, _NUM_UNIT_DMG_VOCAB, n=3, cutoff=0.8)
        if cands:
            r = lambda w: difflib.SequenceMatcher(None, tok, w).ratio()
            sku_best = max((r(w) for w in sku_vocab), default=0.0)
            if sku_best < r(cands[0]):
                meanings = []
                for w in cands:
                    m = classify_exact(w)
                    if m not in meanings and r(w) >= r(cands[0]) - 0.05:
                        meanings.append(m)
                if len(meanings) > 1:
                    raise Clarify("AMBIGUOUS_WORD", f"'{tok}' samajh nahi aaya, number ya unit dobara bolo.", token=tok)
                flags.add("FUZZY_NUM" if meanings[0][0] in ("NUM", "MULT", "MOD") else "FUZZY_WORD")
                return meanings[0]
    return ("OTHER", tok)


@dataclass
class QtyPart:
    toks: list  # [(kind, Fraction)]
    unit_key: str | None


@dataclass
class Slots:
    parts: list[QtyPart] = field(default_factory=list)
    sku_tokens: list[str] = field(default_factory=list)
    flags: set[str] = field(default_factory=set)
    pct: Fraction | None = None
    damage_kind: str | None = None

    def empty(self) -> bool:
        return not (self.parts or self.sku_tokens)


def eval_number_tokens(toks: list) -> Fraction:
    """['do','sau','bees'] -> 220 ; ['sawa','teen'] -> 3.25 ; ['dedh','sau'] -> 150."""
    total, cur, mod = Fraction(0), Fraction(0), None
    for kind, val in toks:
        if kind == "MOD":
            mod = val
        elif kind == "NUM":
            cur += val + (mod or 0)
            mod = None
        elif kind == "MULT":
            base = (cur if cur else Fraction(1)) + (mod or 0)
            total += base * val
            cur, mod = Fraction(0), None
    if mod is not None:
        if mod < 0:
            cur += 1 + mod        # paune (alone) = 3/4
        elif mod == Fraction(1, 4):
            cur += 1 + mod        # sawa (alone) = 1.25
        else:
            raise Clarify("AMBIGUOUS_NUMBER", "Saade kitna? Poora number bolo.")
    return total + cur


def _segment(items: list, flags: set[str]) -> Slots:
    s = Slots(flags=flags)
    buf: list = []
    n = len(items)
    prev = None                                     # previous non-filler token, AFTER context resolution
    prev_num = None                                 # last number token since the last unit/word
    for i, (kind, val, tok) in enumerate(items):
        nxt = items[i + 1] if i + 1 < n else None
        nxt_is_unit = bool(nxt and nxt[0] == "UNIT" and nxt[2] != tok)   # "tin tin" is a stutter, not "3 tin"
        if tok in L.AMBIG_NUM:                      # tin / saath / sath
            if nxt_is_unit:
                kind, val = "NUM", Fraction(L.AMBIG_NUM[tok])
            elif tok == "tin":
                kind, val = ("UNIT", tok)
                if not buf:
                    flags.add("AMBIGUOUS_TIN")
            else:
                kind, val = "FILL", None            # "saath" = "with"
        if tok == "do" and i > 0 and items[i - 1][2] in L.VERBISH:
            kind = "FILL"                           # "likh do", "kar do" -> imperative, not 2
        if kind in ("NUM", "MULT") and prev_num == (kind, val):
            flags.add("STUTTER")                    # ASR repeat, even across a filler ("paanch umm paanch"): count once
            continue
        if kind == "UNIT" and prev == (kind, val):
            flags.add("STUTTER")
            continue
        if kind != "FILL":
            prev = (kind, val)
        if kind in ("NUM", "MULT"):
            prev_num = (kind, val)
        elif kind in ("UNIT", "OTHER", "CONN", "PCT"):
            prev_num = None
        if tok in L.RISKY_HOMOPHONES:
            flags.add("HOMOPHONE_RISK")             # ASR renders Hindi "teen" (3) as English "ten" (10)
        if kind in ("NUM", "MULT", "MOD"):
            buf.append((kind, val))
        elif kind == "UNIT":
            s.parts.append(QtyPart(buf, val if val in L.UNIT_ALIASES else tok))   # val = matched alias (fuzzy-safe)
            buf = []
        elif kind == "PCT":
            s.pct, buf = eval_number_tokens(buf), []
        elif kind == "DMG":
            s.damage_kind = s.damage_kind or val
        elif kind == "OTHER":
            s.sku_tokens.append(val if val else tok)
    if buf:
        s.parts.append(QtyPart(buf, None))
    # "teen peti maggi do" -> trailing "do" is "please do", not a second quantity
    if len(s.parts) >= 2 and s.parts[-1].unit_key is None and s.parts[-2].unit_key is not None:
        last = s.parts[-1]
        if len(last.toks) == 1 and last.toks[0] == ("NUM", Fraction(2)):
            s.parts.pop()
            flags.add("TRAILING_DO_DROPPED")
        else:
            raise Clarify("AMBIGUOUS_TRAILING_NUMBER", "Ek number bina unit ke bacha hai, kaunsa unit hai?")
    return s


def _merge(prev: Slots, nxt: Slots) -> Slots:
    """Self-correction: the later segment overrides matching slots of the earlier one."""
    prev.flags |= nxt.flags | {"SELF_CORRECTED"}
    if nxt.parts:
        if prev.parts:
            old = prev.parts[-1]
            first = nxt.parts[0]
            if first.unit_key is None:
                first.unit_key = old.unit_key
            if not first.toks and old.toks:
                first.toks = old.toks
            prev.parts = prev.parts[:-1] + nxt.parts
        else:
            prev.parts = nxt.parts
    if nxt.sku_tokens:
        prev.sku_tokens = nxt.sku_tokens
    prev.pct = nxt.pct if nxt.pct is not None else prev.pct
    prev.damage_kind = nxt.damage_kind or prev.damage_kind
    return prev


def parse_slots(text: str) -> Slots:
    flags: set[str] = set()
    sku_vocab = _sku_vocab()
    items = []
    for tok in tokenize(text):
        kind, val = _classify(tok, sku_vocab, flags)
        items.append((kind, val, tok))
    segs: list[list] = [[]]
    for it in items:
        if it[0] == "MARK":
            if segs[-1]:
                segs.append([])
        else:
            segs[-1].append(it)
    result: Slots | None = None
    for seg in segs:
        s = _segment(seg, flags)
        if s.empty() and s.pct is None and s.damage_kind is None:
            continue
        result = s if result is None else _merge(result, s)
    if result is None:
        raise Clarify("EMPTY", "Kuch samajh nahi aaya, dobara bolo.")
    result.flags |= flags
    return result


def part_value(p: QtyPart, flags: set[str]) -> Fraction:
    if not p.toks:
        flags.add("ASSUMED_COUNT_1")
        return Fraction(1)
    v = eval_number_tokens(p.toks)
    if v <= 0:
        raise Clarify("NON_POSITIVE", "Quantity zero ya negative nahi ho sakti.")
    return v


def split_partitive(text: str) -> tuple[str, str] | None:
    """'ek peti mein se 5 packet phate' -> ('ek peti', '5 packet phate').

    Only splits when the left side holds a quantity and the right side too.
    """
    toks = tokenize(text)
    for marker in L.PARTITIVE_MARKERS:
        m = len(marker)
        for i in range(1, len(toks) - m):
            if tuple(toks[i:i + m]) == marker:
                left, right = toks[:i], toks[i + m:]
                def has_qty(ts):
                    return any((c := classify_exact(t)) and c[0] in ("NUM", "UNIT", "MULT") for t in ts)
                if has_qty(left) and has_qty(right):
                    return " ".join(left), " ".join(right)
    return None
