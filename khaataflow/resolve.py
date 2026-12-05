"""Turn a spoken item phrase into (SKU, integer base-unit quantity), validating the
local trade unit against that SKU's pack table."""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from fractions import Fraction

from . import lexicon as L
from .catalog import RETAILERS, SKUS, Retailer, Sku
from .parser import Clarify, Slots, parse_slots, part_value, split_partitive, tokenize


def fmt_num(v: Fraction) -> str:
    if v.denominator == 1:
        return str(v.numerator)
    f = float(v)
    s = f"{f:.2f}".rstrip("0").rstrip(".")
    return s


@dataclass
class ResolvedItem:
    sku: Sku
    qty_base: int
    parts: list[tuple[Fraction, str]]     # (value, canonical unit)
    flags: set[str] = field(default_factory=set)
    pct: Fraction | None = None
    damage_kind: str | None = None

    def spoken(self) -> str:
        pieces = [f"{fmt_num(v)} {L.UNIT_SPOKEN.get(u, u)}" for v, u in self.parts]
        s = " aur ".join(pieces)
        if not (len(self.parts) == 1 and self.parts[0][1] == self.sku.base_unit):
            s += f" ({self.qty_base} {L.UNIT_SPOKEN.get(self.sku.base_unit, self.sku.base_unit)})"
        return f"{s} {self.sku.name}"


def canon_unit(unit_key: str, sku: Sku) -> str | None:
    for c in L.UNIT_ALIASES[unit_key]:
        if c == "@base":
            if sku.base_unit != "kg":
                return sku.base_unit
            continue
        if c in sku.units:
            return c
    return None


def _score(alias: str, q_tokens: list[str]) -> float:
    a_tokens = tokenize(alias, _raw=True)
    n, m = len(a_tokens), len(q_tokens)
    for i in range(m - n + 1):
        if q_tokens[i:i + n] == a_tokens:
            return 1.0 + 0.01 * n                    # longer exact alias wins ("tin tel" > "tel")
    best = 0.0
    for t in q_tokens:                                # fuzzy, single-token alias only
        if n == 1 and len(t) >= 4:
            best = max(best, difflib.SequenceMatcher(None, t, a_tokens[0]).ratio())
    return best if best >= 0.8 else 0.0


def find_sku(sku_tokens: list[str], unit_keys: list[str], flags: set[str]) -> Sku:
    if not sku_tokens:
        raise Clarify("NO_SKU", "Kaun sa item? Naam bolo.")
    scored: dict[str, float] = {}
    for s in SKUS:
        sc = max((_score(a, sku_tokens) for a in (*s.aliases, s.name.lower())), default=0.0)
        if sc > 0:
            scored[s.sku_id] = sc
    if not scored:
        raise Clarify("UNKNOWN_SKU", f"'{' '.join(sku_tokens)}' item list mein nahi mila, dobara bolo.", heard=sku_tokens)
    cands = [s for s in SKUS if s.sku_id in scored]
    if unit_keys:
        supporting = [s for s in cands if all(canon_unit(u, s) for u in unit_keys)]
        if supporting:
            cands = supporting
    cands.sort(key=lambda s: -scored[s.sku_id])
    top = scored[cands[0].sku_id]
    tied = [s for s in cands if top - scored[s.sku_id] < 0.03]
    if len(tied) > 1:
        names = " ya ".join(s.name for s in tied)
        raise Clarify("AMBIGUOUS_SKU", f"Kaunsa wala: {names}?", options=[s.sku_id for s in tied])
    if top < 1.0:
        flags.add("FUZZY_SKU")
    chosen = cands[0]
    known = {t for a in (*chosen.aliases, chosen.name) for t in tokenize(a, _raw=True)}
    for t in sku_tokens:
        if t not in known and not any(difflib.SequenceMatcher(None, t, k).ratio() >= 0.8 for k in known if len(t) >= 4):
            flags.add("UNMATCHED_WORD")    # a word we could not place: never ignore it silently
    return chosen


def resolve_item(text: str, *, sku: Sku | None = None) -> ResolvedItem:
    slots = parse_slots(text)
    return _resolve_slots(slots, sku)


def _resolve_slots(slots: Slots, sku: Sku | None) -> ResolvedItem:
    flags = set(slots.flags)
    unit_keys = [p.unit_key for p in slots.parts if p.unit_key]
    if sku is None:
        sku = find_sku(slots.sku_tokens, unit_keys, flags)
    if not slots.parts:
        raise Clarify("NO_QTY", f"{sku.name} kitna? Quantity bolo.")
    parts: list[tuple[Fraction, str]] = []
    qty = Fraction(0)
    for p in slots.parts:
        v = part_value(p, flags)
        if p.unit_key is None:
            unit = sku.default_unit
            flags.add("ASSUMED_UNIT")
        else:
            unit = canon_unit(p.unit_key, sku)
            if unit is None:
                valid = ", ".join(L.UNIT_SPOKEN.get(u, u) for u in sku.units)
                raise Clarify("UNIT_NOT_VALID_FOR_SKU",
                              f"{sku.name} ke liye '{p.unit_key}' valid nahi hai. {valid} mein bolo.",
                              sku=sku.sku_id, unit=p.unit_key, valid=list(sku.units))
        parts.append((v, unit))
        qty += v * sku.units[unit]
    if qty.denominator != 1:
        raise Clarify("FRACTIONAL_BASE_UNIT",
                      f"{sku.name} mein {fmt_num(qty)} {sku.base_unit} nahi ho sakta, poora {sku.base_unit} bolo.",
                      qty=str(qty))
    qty_i = int(qty)
    if qty_i <= 0:
        raise Clarify("NON_POSITIVE", "Quantity zero nahi ho sakti.")
    default_equiv = qty / sku.units[sku.default_unit]
    if default_equiv > sku.typical_max:
        flags.add("LARGE_QTY")
    return ResolvedItem(sku, qty_i, parts, flags, slots.pct, slots.damage_kind)


@dataclass
class PartitiveClaim:
    """'1 peti mein se 5 packet phate': container is context, claim is the 5 packets."""
    item: ResolvedItem
    container_base: int | None


def resolve_damage_phrase(text: str) -> PartitiveClaim:
    split = split_partitive(text)
    if split:
        left, right = split
        lslots = parse_slots(left)
        rslots = parse_slots(right)
        flags = set(lslots.flags | rslots.flags)
        unit_keys = [p.unit_key for p in lslots.parts + rslots.parts if p.unit_key]
        sku = find_sku(lslots.sku_tokens + rslots.sku_tokens, unit_keys, flags)
        container = _resolve_slots(lslots, sku)
        claim = _resolve_slots(rslots, sku)
        claim.flags |= flags | {"PARTITIVE"}
        claim.damage_kind = rslots.damage_kind or lslots.damage_kind
        claim.pct = rslots.pct if rslots.pct is not None else lslots.pct
        return PartitiveClaim(claim, container.qty_base)
    item = resolve_item(text)
    return PartitiveClaim(item, None)


def find_retailer(query: str) -> Retailer:
    q = [t for t in tokenize(query) if classify_noise(t)]
    qs = " ".join(q)
    if not qs:
        raise Clarify("NO_RETAILER", "Kis retailer ke liye? Naam bolo.")
    scored = []
    for r in RETAILERS:
        best = 0.0
        for a in (*r.aliases, r.name.lower()):
            at = tokenize(a, _raw=True)
            if all(t in q for t in at):
                best = max(best, 1.0 + 0.01 * len(at))
            else:
                best = max(best, difflib.SequenceMatcher(None, qs, a).ratio() if len(qs) >= 4 else 0)
        scored.append((best, r))
    scored.sort(key=lambda x: -x[0])
    top, r1 = scored[0]
    if top < 0.8:
        raise Clarify("UNKNOWN_RETAILER", f"'{query}' naam ka retailer nahi mila. Dobara bolo.")
    if len(scored) > 1 and top - scored[1][0] < 0.03:
        raise Clarify("AMBIGUOUS_RETAILER", f"{r1.name} ya {scored[1][1].name}?")
    return r1


def classify_noise(tok: str) -> bool:
    return tok not in L.FILLERS and tok not in L.CORRECTION_MARKERS
