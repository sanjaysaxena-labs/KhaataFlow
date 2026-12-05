"""Partial-damage dispute validation. Pure functions, no I/O, no LLM.

Hard failures (REJECT) are things that cannot be true on the invoice:
  * claiming an SKU that was not delivered,
  * claiming more than was delivered (cumulative across earlier claims),
  * "5 packets from 1 peti" when a peti holds only 4,
  * "2 peti out of 1" style container claims.
Soft failures (NEEDS_SUPERVISOR) are business-policy breaches that a human may
approve: value/ratio above auto limit, claim window expired, frequent claimant,
missing photo. Everything else auto-approves.

Credit-note GST re-uses the original invoice line's rate and never reverses more
tax than the invoice charged.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from enum import Enum

from .gst import Tax, ZERO_TAX, add_tax, clamp_tax, compute_tax, q2, sub_tax


class Decision(str, Enum):
    AUTO_APPROVE = "AUTO_APPROVE"
    NEEDS_SUPERVISOR = "NEEDS_SUPERVISOR"
    REJECT = "REJECT"


HARD = {"SKU_NOT_ON_INVOICE", "OVER_CLAIM", "PARTITIVE_EXCEEDS_PACK", "CONTAINER_EXCEEDS_DELIVERY",
        "BAD_DAMAGE_PCT", "NOTHING_CLAIMABLE"}

REASON_SPEAK = {
    "SKU_NOT_ON_INVOICE": "{sku} is invoice mein nahi tha.",
    "OVER_CLAIM": "{sku} invoice mein {delivered} tha, pehle {prior} ka claim ho chuka, ab sirf {remaining} bacha hai, aap {claimed} bol rahe ho.",
    "PARTITIVE_EXCEEDS_PACK": "{sku} ki ek peti mein {pack} packet hote hain, {claimed} nahi ho sakte.",
    "CONTAINER_EXCEEDS_DELIVERY": "{sku} invoice mein {delivered} tha, aap {container} ka container bol rahe ho.",
    "BAD_DAMAGE_PCT": "Damage percent 1 se 100 ke beech hona chahiye.",
    "NOTHING_CLAIMABLE": "Claim karne ke liye kuch nahi bacha.",
    "VALUE_ABOVE_AUTO_LIMIT": "Claim value auto limit se upar hai.",
    "RATIO_ABOVE_AUTO_LIMIT": "Damage invoice ke hisaab se zyada hai.",
    "WINDOW_EXPIRED": "Claim window nikal chuki hai.",
    "FREQUENT_CLAIMANT": "Is retailer ke haal hi mein kaafi claims hue hain.",
    "PHOTO_REQUIRED": "Is value par photo chahiye.",
}


@dataclass(frozen=True)
class DamagePolicy:
    auto_value_limit: Decimal = Decimal("1000.00")       # credit-note total incl. GST
    auto_ratio_limit: Decimal = Decimal("0.05")           # credit taxable / invoice taxable
    photo_over: Decimal = Decimal("1000.00")
    claim_window: timedelta = timedelta(hours=72)
    frequent_claims_n: int = 3                            # in the last 7 days -> supervisor


@dataclass
class ClaimLine:
    sku_id: str
    qty_base: int
    pct: Decimal = Decimal("100")                         # value damaged, 1..100
    kind: str = "OTHER"
    container_base: int | None = None                     # "X mein se Y": X in base units


@dataclass
class InvoiceLine:
    sku_id: str
    sku_name: str
    qty_base: int
    price: Decimal
    rate: Decimal
    taxable: Decimal
    tax: Tax


@dataclass
class Delivery:
    delivery_id: str
    invoice_no: str
    retailer_id: str
    created_at: datetime
    intra_state: bool
    lines: list[InvoiceLine]

    @property
    def taxable(self) -> Decimal:
        return sum((l.taxable for l in self.lines), Decimal("0.00"))

    @property
    def tax(self) -> Tax:
        t = ZERO_TAX
        for l in self.lines:
            t = add_tax(t, l.tax)
        return t

    @property
    def total(self) -> Decimal:
        return self.taxable + self.tax.total


@dataclass
class CreditLine:
    sku_id: str
    sku_name: str
    qty_base: int
    pct: Decimal
    kind: str
    taxable: Decimal
    tax: Tax


@dataclass
class Assessment:
    decision: Decision
    reasons: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    lines: list[CreditLine] = field(default_factory=list)
    taxable: Decimal = Decimal("0.00")
    tax: Tax = ZERO_TAX
    requires_photo: bool = False

    @property
    def total(self) -> Decimal:
        return self.taxable + self.tax.total


def assess_damage(
    delivery: Delivery,
    claims: list[ClaimLine],
    *,
    prior_qty: dict[str, int] | None = None,
    prior_tax: dict[str, Tax] | None = None,
    recent_claim_count: int = 0,
    now: datetime,
    policy: DamagePolicy = DamagePolicy(),
    photo_attached: bool = False,
) -> Assessment:
    prior_qty = prior_qty or {}
    prior_tax = prior_tax or {}
    by_sku = {l.sku_id: l for l in delivery.lines}
    hard: list[tuple[str, dict]] = []

    # --- structural validation -------------------------------------------------
    claimed_now: dict[str, int] = {}
    for c in claims:
        line = by_sku.get(c.sku_id)
        if line is None:
            hard.append(("SKU_NOT_ON_INVOICE", {"sku": c.sku_id}))
            continue
        if not (Decimal("1") <= c.pct <= Decimal("100")):
            hard.append(("BAD_DAMAGE_PCT", {}))
            continue
        if c.container_base is not None:
            if c.container_base > line.qty_base:
                hard.append(("CONTAINER_EXCEEDS_DELIVERY", {"sku": line.sku_name, "delivered": line.qty_base,
                                                            "container": c.container_base}))
                continue
            if c.qty_base > c.container_base:
                hard.append(("PARTITIVE_EXCEEDS_PACK", {"sku": line.sku_name, "pack": c.container_base,
                                                        "claimed": c.qty_base}))
                continue
        claimed_now[c.sku_id] = claimed_now.get(c.sku_id, 0) + c.qty_base
    for sku_id, q in claimed_now.items():
        line = by_sku[sku_id]
        prior = prior_qty.get(sku_id, 0)
        remaining = line.qty_base - prior
        if q > remaining:
            hard.append(("OVER_CLAIM", {"sku": line.sku_name, "delivered": line.qty_base, "prior": prior,
                                        "remaining": max(remaining, 0), "claimed": q}))
    if hard:
        reasons = [h[0] for h in hard]
        msgs = [REASON_SPEAK[r].format(**d) for r, d in hard]
        return Assessment(Decision.REJECT, reasons, msgs)

    # --- valuation (invoice price, invoice rate, bounded by tax actually charged) ---
    lines: list[CreditLine] = []
    running_tax: dict[str, Tax] = {}
    for c in claims:
        line = by_sku[c.sku_id]
        taxable = q2(Decimal(c.qty_base) * line.price * c.pct / Decimal(100))
        tax = compute_tax(taxable, line.rate, delivery.intra_state)
        already = add_tax(prior_tax.get(c.sku_id, ZERO_TAX), running_tax.get(c.sku_id, ZERO_TAX))
        tax = clamp_tax(tax, sub_tax(line.tax, already))
        running_tax[c.sku_id] = add_tax(running_tax.get(c.sku_id, ZERO_TAX), tax)
        lines.append(CreditLine(c.sku_id, line.sku_name, c.qty_base, c.pct, c.kind, taxable, tax))
    if not lines:
        return Assessment(Decision.REJECT, ["NOTHING_CLAIMABLE"], [REASON_SPEAK["NOTHING_CLAIMABLE"]])
    taxable = sum((l.taxable for l in lines), Decimal("0.00"))
    tax = ZERO_TAX
    for l in lines:
        tax = add_tax(tax, l.tax)
    a = Assessment(Decision.AUTO_APPROVE, lines=lines, taxable=taxable, tax=tax)

    # --- policy ---------------------------------------------------------------
    soft: list[str] = []
    if a.total > policy.auto_value_limit:
        soft.append("VALUE_ABOVE_AUTO_LIMIT")
    if delivery.taxable > 0 and (taxable / delivery.taxable) > policy.auto_ratio_limit:
        soft.append("RATIO_ABOVE_AUTO_LIMIT")
    if now - delivery.created_at > policy.claim_window:
        soft.append("WINDOW_EXPIRED")
    if recent_claim_count >= policy.frequent_claims_n:
        soft.append("FREQUENT_CLAIMANT")
    a.requires_photo = a.total > policy.photo_over
    if a.requires_photo and not photo_attached:
        soft.append("PHOTO_REQUIRED")
    if soft:
        a.decision = Decision.NEEDS_SUPERVISOR
        a.reasons = soft
        a.messages = [REASON_SPEAK[r] for r in soft]
    return a
