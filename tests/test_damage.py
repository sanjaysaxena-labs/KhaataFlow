"""Partial-damage dispute validation, covering the cases the jury asked about."""
import random
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from khaataflow.damage import ClaimLine, Decision, Delivery, InvoiceLine, assess_damage
from khaataflow.gst import compute_tax, q2

NOW = datetime(2026, 12, 5, 12, 0)


def delivery(qty=288, intra=True, age_h=2, price=D("12.50"), rate=D("12")):
    taxable = q2(D(qty) * price)
    line = InvoiceLine("MAGGI", "Maggi Masala 70g", qty, price, rate, taxable, compute_tax(taxable, rate, intra))
    return Delivery("D1", "INV-00001", "R001", NOW - timedelta(hours=age_h), intra, [line])


def test_partial_pack_five_packets_of_one_peti_auto_approves():
    a = assess_damage(delivery(), [ClaimLine("MAGGI", 5, D("100"), "TORN", container_base=96)], now=NOW)
    assert a.decision == Decision.AUTO_APPROVE
    assert a.taxable == D("62.50") and a.tax.total == D("7.50") and a.total == D("70.00")


def test_more_packets_than_a_peti_holds_is_rejected():
    a = assess_damage(delivery(), [ClaimLine("MAGGI", 100, D("100"), container_base=96)], now=NOW)
    assert a.decision == Decision.REJECT and a.reasons == ["PARTITIVE_EXCEEDS_PACK"]


def test_container_larger_than_delivery_is_rejected():
    a = assess_damage(delivery(qty=96), [ClaimLine("MAGGI", 10, D("100"), container_base=288)], now=NOW)
    assert a.reasons == ["CONTAINER_EXCEEDS_DELIVERY"]


def test_sku_not_on_invoice_is_rejected():
    a = assess_damage(delivery(), [ClaimLine("PARLEG", 5)], now=NOW)
    assert a.decision == Decision.REJECT and a.reasons == ["SKU_NOT_ON_INVOICE"]


def test_over_claim_against_delivered_quantity():
    a = assess_damage(delivery(qty=96), [ClaimLine("MAGGI", 97)], now=NOW)
    assert a.reasons == ["OVER_CLAIM"] and "96" in a.messages[0]


def test_cumulative_claims_cannot_exceed_delivered():
    a = assess_damage(delivery(qty=96), [ClaimLine("MAGGI", 30)], prior_qty={"MAGGI": 70}, now=NOW)
    assert a.reasons == ["OVER_CLAIM"] and "26" in a.messages[0]


def test_partial_value_damage_is_prorated():
    # 10 packets, 40% value damaged (dented, salvageable): 10 * 12.50 * 0.40 = 50.00
    a = assess_damage(delivery(), [ClaimLine("MAGGI", 10, D("40"), "OTHER")], now=NOW)
    assert a.taxable == D("50.00") and a.tax.cgst == D("3.00") == a.tax.sgst


def test_inter_state_credit_note_uses_igst():
    a = assess_damage(delivery(intra=False), [ClaimLine("MAGGI", 10)], now=NOW)
    assert a.tax.igst == D("15.00") and a.tax.cgst == 0


@pytest.mark.parametrize("pct", [D("0"), D("101"), D("-5")])
def test_bad_percent_rejected(pct):
    assert assess_damage(delivery(), [ClaimLine("MAGGI", 5, pct)], now=NOW).reasons == ["BAD_DAMAGE_PCT"]


def test_value_above_auto_limit_escalates():
    a = assess_damage(delivery(qty=2880), [ClaimLine("MAGGI", 96)], now=NOW)   # 96*12.5*1.12 = 1344
    assert a.decision == Decision.NEEDS_SUPERVISOR
    assert "VALUE_ABOVE_AUTO_LIMIT" in a.reasons and "PHOTO_REQUIRED" in a.reasons


def test_photo_clears_photo_reason_only():
    a = assess_damage(delivery(qty=2880), [ClaimLine("MAGGI", 96)], now=NOW, photo_attached=True)
    assert "PHOTO_REQUIRED" not in a.reasons and "VALUE_ABOVE_AUTO_LIMIT" in a.reasons


def test_ratio_above_limit_escalates_even_when_small():
    a = assess_damage(delivery(qty=20), [ClaimLine("MAGGI", 5)], now=NOW)       # 25% of invoice
    assert a.reasons == ["RATIO_ABOVE_AUTO_LIMIT"]


def test_expired_window_escalates_not_rejects():
    a = assess_damage(delivery(age_h=100), [ClaimLine("MAGGI", 2)], now=NOW)
    assert a.decision == Decision.NEEDS_SUPERVISOR and a.reasons == ["WINDOW_EXPIRED"]


def test_frequent_claimant_escalates():
    a = assess_damage(delivery(), [ClaimLine("MAGGI", 2)], recent_claim_count=3, now=NOW)
    assert a.reasons == ["FREQUENT_CLAIMANT"]


def test_credit_note_tax_never_exceeds_invoice_tax_across_many_partial_claims():
    """Property test: any sequence of valid claims reverses <= tax charged."""
    rng = random.Random(7)
    for _ in range(300):
        qty = rng.randint(1, 500)
        price = D(rng.randint(100, 20000)) / 100
        d = delivery(qty=qty, price=price, intra=rng.random() < 0.5, rate=D(rng.choice([0, 5, 12, 18])))
        taken, tax_back = 0, D("0")
        prior_tax = {}
        while taken < qty:
            q = rng.randint(1, qty - taken)
            a = assess_damage(d, [ClaimLine("MAGGI", q, D(rng.randint(1, 100)))], prior_qty={"MAGGI": taken},
                              prior_tax=prior_tax, now=NOW, policy=__import__("khaataflow.damage", fromlist=["x"]).DamagePolicy(
                                  auto_value_limit=D("10")**9, auto_ratio_limit=D(10), photo_over=D("10")**9))
            assert a.decision == Decision.AUTO_APPROVE
            taken += q
            tax_back += a.tax.total
            from khaataflow.gst import add_tax, ZERO_TAX
            prior_tax["MAGGI"] = add_tax(prior_tax.get("MAGGI", ZERO_TAX), a.tax)
        assert tax_back <= d.tax.total
