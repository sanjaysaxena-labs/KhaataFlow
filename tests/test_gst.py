import random
from decimal import Decimal as D

from khaataflow.gst import ZERO_TAX, clamp_tax, compute_tax, q2


def test_intra_state_splits_symmetrically():
    t = compute_tax(D("1000.00"), D("18"), True)
    assert (t.cgst, t.sgst, t.igst) == (D("90.00"), D("90.00"), D("0.00"))


def test_inter_state_is_igst_only():
    t = compute_tax(D("1000.00"), D("18"), False)
    assert (t.cgst, t.sgst, t.igst) == (D("0.00"), D("0.00"), D("180.00"))


def test_zero_rated_goods():
    assert compute_tax(D("385.00"), D("0"), True).total == D("0.00")


def test_rounding_is_half_up_not_bankers():
    assert q2(D("0.125")) == D("0.13")
    assert q2(D("0.135")) == D("0.14")


def test_clamp_never_exceeds_ceiling():
    random.seed(1)
    for _ in range(500):
        taxable = D(random.randint(1, 10**6)) / 100
        full = compute_tax(taxable, D("12"), True)
        part = compute_tax(taxable + D("0.01"), D("12"), True)
        c = clamp_tax(part, full)
        assert c.cgst <= full.cgst and c.sgst <= full.sgst
