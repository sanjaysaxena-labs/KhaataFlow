"""GST arithmetic. Decimal only, never float.

Intra-state supply: CGST + SGST (each half the rate, computed symmetrically).
Inter-state supply: IGST. A credit note re-uses the *original invoice line's*
rate, so a damage deduction reverses exactly the tax that was charged.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

PAISE = Decimal("0.01")


def q2(x: Decimal) -> Decimal:
    return x.quantize(PAISE, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Tax:
    cgst: Decimal
    sgst: Decimal
    igst: Decimal

    @property
    def total(self) -> Decimal:
        return self.cgst + self.sgst + self.igst


ZERO_TAX = Tax(Decimal("0.00"), Decimal("0.00"), Decimal("0.00"))


def compute_tax(taxable: Decimal, rate_pct: Decimal, intra_state: bool) -> Tax:
    if intra_state:
        half = q2(taxable * rate_pct / Decimal(200))
        return Tax(half, half, Decimal("0.00"))
    return Tax(Decimal("0.00"), Decimal("0.00"), q2(taxable * rate_pct / Decimal(100)))


def clamp_tax(tax: Tax, ceiling: Tax) -> Tax:
    """Never reverse more tax than was originally charged (rounding guard)."""
    return Tax(min(tax.cgst, ceiling.cgst), min(tax.sgst, ceiling.sgst), min(tax.igst, ceiling.igst))


def sub_tax(a: Tax, b: Tax) -> Tax:
    return Tax(a.cgst - b.cgst, a.sgst - b.sgst, a.igst - b.igst)


def add_tax(a: Tax, b: Tax) -> Tax:
    return Tax(a.cgst + b.cgst, a.sgst + b.sgst, a.igst + b.igst)
