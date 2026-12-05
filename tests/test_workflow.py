"""End-to-end tool flows through KhaataFlowService (no LLM, no network)."""
from decimal import Decimal as D

import pytest


def deliver(svc, retailer="sharma", items=("2 peti maggi",)):
    p = svc.propose_delivery(retailer, list(items))
    assert p["status"] == "AWAITING_CONFIRMATION", p
    c = svc.confirm_action(p["proposal_id"])
    assert c["status"] == "COMMITTED", c          # helper must not hide a credit-limit escalation
    return p, c


def test_delivery_readback_then_commit_and_ledger_balance(svc):
    p = svc.propose_delivery("sharma ji", ["do peti maggi", "ek bori chini"])
    assert "192 packet" in p["speak"] and "Sab sahi hai" in p["speak"]
    # nothing written before confirmation
    assert svc.store.balance("R001") == D("38000.00")
    c = svc.confirm_action(p["proposal_id"])
    assert c["status"] == "COMMITTED" and c["invoice_no"] == "INV-00001"
    # 192*12.5=2400 @12% -> 2688 ; 50kg*43=2150 @5% -> 2257.50 ; total 4945.50
    assert D(c["total"]) == D("4945.50") and svc.store.balance("R001") == D("42945.50")


def test_confirm_is_idempotent(svc):
    p, c1 = deliver(svc)
    c2 = svc.confirm_action(p["proposal_id"])
    assert c2["idempotent_replay"] and c2["invoice_no"] == c1["invoice_no"]
    assert len(svc.store.q("SELECT * FROM ledger WHERE kind='INVOICE'")) == 1


def test_inter_state_retailer_gets_igst(svc):
    p = svc.propose_delivery("raj traders", ["ek peti maggi"])
    assert "IGST" in p["speak"]


def test_cancel_writes_nothing(svc):
    p = svc.propose_delivery("sharma", ["do peti maggi"])
    assert svc.cancel_action(p["proposal_id"])["status"] == "CANCELLED"
    assert svc.confirm_action(p["proposal_id"])["status"] == "ERROR"
    assert svc.store.balance("R001") == D("38000.00")


def test_credit_breach_goes_to_supervisor_and_does_not_write(svc):
    p = svc.propose_delivery("gupta", ["do peti parle"])          # 288*4.24*1.18 = 1440.9 ; 5000+... ok
    assert not p["credit_breach"]
    p = svc.propose_delivery("gupta", ["das peti parle"])         # 1440*4.24*1.18 = 7204 -> 12204 < 20000
    p = svc.propose_delivery("gupta", ["das peti tel"])           # 120 pouch*128*1.05 = 16128 -> 21128 > 20000
    assert p["credit_breach"] and "supervisor approval" in p["speak"]
    c = svc.confirm_action(p["proposal_id"])
    assert c["status"] == "PENDING_SUPERVISOR"
    assert svc.store.balance("R002") == D("5000.00")              # unchanged
    appr = svc.pending_approvals()
    assert appr and appr[0]["reasons"] == ["CREDIT_LIMIT_BREACH"]
    done = svc.decide_approval(appr[0]["approval_id"], "approve", "supervisor1")
    assert done["status"] == "COMMITTED" and svc.store.balance("R002") == D("5000") + D("16128.00")


def test_supervisor_reject_leaves_ledger_untouched(svc):
    p = svc.propose_delivery("gupta", ["das peti tel"])
    svc.confirm_action(p["proposal_id"])
    aid = svc.pending_approvals()[0]["approval_id"]
    assert svc.decide_approval(aid, "reject", "s1")["status"] == "REJECTED"
    assert svc.store.balance("R002") == D("5000.00")
    assert svc.decide_approval(aid, "approve", "s1")["status"] == "ERROR"      # cannot flip later


def test_credit_rechecked_at_commit_time(svc):
    """Verma has Rs 1000 headroom. Two 560 proposals each fit alone; the second must escalate."""
    a = svc.propose_delivery("verma", ["40 packet maggi"])     # 40*12.5*1.12 = 560.00
    b = svc.propose_delivery("verma", ["40 packet maggi"])
    assert not a["credit_breach"] and not b["credit_breach"]
    assert svc.confirm_action(a["proposal_id"])["status"] == "COMMITTED"
    assert svc.confirm_action(b["proposal_id"])["status"] == "PENDING_SUPERVISOR"   # 29560+560 > 30000


def test_undo_reverses_with_compensating_entry(svc):
    p, c = deliver(svc)
    u = svc.undo_last()
    assert u["status"] == "UNDONE" and svc.store.balance("R001") == D("38000.00")
    kinds = [r["kind"] for r in svc.store.q("SELECT kind FROM ledger WHERE retailer_id='R001' ORDER BY entry_id")]
    assert kinds == ["OPENING", "INVOICE", "REVERSAL"]            # history kept, nothing deleted
    assert svc.undo_last()["status"] == "ERROR"                  # nothing left to undo


def test_undo_window_expires(svc, clock):
    deliver(svc)
    clock.advance(minutes=11)
    assert svc.undo_last()["status"] == "ERROR"


def test_proposal_expires(svc, clock):
    p = svc.propose_delivery("sharma", ["do peti maggi"])
    clock.advance(minutes=16)
    assert svc.confirm_action(p["proposal_id"])["status"] == "ERROR"


# ---------------------------------------------------------------- damage workflow
def test_partial_damage_flow_auto_credit_note(svc):
    deliver(svc, items=("do peti maggi",))                         # 192 packets
    p = svc.propose_damage("sharma", ["ek peti mein se paanch packet phate hue maggi"])
    assert p["decision"] == "AUTO_APPROVE" and "70.00" in p["speak"]
    c = svc.confirm_action(p["proposal_id"])
    assert c["status"] == "COMMITTED" and c["credit_note_no"] == "CN-00001"
    assert svc.store.balance("R001") == D("38000") + D("2688.00") - D("70.00")


def test_damage_over_claim_is_rejected_with_reason(svc):
    deliver(svc, items=("ek peti maggi",))                         # 96 packets
    p = svc.propose_damage("sharma", ["ek peti mein se sau packet toot gaye maggi"])
    assert p["status"] == "REJECTED_BY_POLICY" and "PARTITIVE_EXCEEDS_PACK" in p["reasons"]


def test_second_claim_sees_first_approved_claim(svc):
    deliver(svc, items=("ek peti maggi",))                         # 96 packets
    p1 = svc.propose_damage("sharma", ["60 packet maggi phate"])   # 62% of invoice -> supervisor
    assert p1["decision"] == "NEEDS_SUPERVISOR"
    svc.confirm_action(p1["proposal_id"])
    svc.decide_approval(svc.pending_approvals()[0]["approval_id"], "approve", "s1")
    p2 = svc.propose_damage("sharma", ["50 packet maggi toot gaye"])
    assert p2["status"] == "REJECTED_BY_POLICY" and "OVER_CLAIM" in p2["reasons"]
    assert "36" in p2["speak"]                                    # 96 delivered - 60 already claimed


def test_big_damage_escalates_then_supervisor_approves(svc):
    deliver(svc, items=("paanch peti maggi",))                     # 480 packets; one peti = 20% of invoice
    p = svc.propose_damage("sharma", ["ek peti maggi leak"])
    assert p["decision"] == "NEEDS_SUPERVISOR" and "RATIO_ABOVE_AUTO_LIMIT" in p["reasons"]
    before = svc.store.balance("R001")
    assert svc.confirm_action(p["proposal_id"])["status"] == "PENDING_SUPERVISOR"
    assert svc.store.balance("R001") == before                      # not written yet
    appr = svc.pending_approvals()[0]
    out = svc.decide_approval(appr["approval_id"], "approve", "s1")
    assert out["status"] == "COMMITTED" and svc.store.balance("R001") == before - D("1344.00")


def test_pending_claim_blocks_double_submission(svc):
    deliver(svc, items=("ek peti maggi",))
    p = svc.propose_damage("sharma", ["ek peti maggi leak"])        # 100% -> escalates
    svc.confirm_action(p["proposal_id"])
    again = svc.propose_damage("sharma", ["ek packet maggi leak"])
    assert again["status"] == "REJECTED_BY_POLICY" and "OVER_CLAIM" in again["reasons"]


def test_cannot_undo_delivery_that_has_a_claim(svc):
    deliver(svc, items=("do peti maggi",))
    p = svc.propose_damage("sharma", ["paanch packet maggi phate"])
    svc.confirm_action(p["proposal_id"])
    assert svc.undo_last()["status"] == "UNDONE"                   # undoes the claim (most recent)
    assert svc.undo_last()["status"] == "UNDONE"                   # now the delivery is free to undo


def test_damage_on_sku_not_delivered(svc):
    deliver(svc, items=("do peti maggi",))
    p = svc.propose_damage("sharma", ["do packet parle toot gaye"])
    assert p["status"] == "REJECTED_BY_POLICY" and p["reasons"] == ["SKU_NOT_ON_INVOICE"]


def test_unit_validation_surfaces_as_spoken_question(svc):
    p = svc.propose_delivery("sharma", ["do bori maggi"])
    assert p["status"] == "NEEDS_CLARIFICATION" and p["code"] == "UNIT_NOT_VALID_FOR_SKU"
    assert "peti" in p["speak"]


def test_ambiguous_oil_asks_which_pack(svc):
    p = svc.propose_delivery("sharma", ["tel"])
    assert p["code"] == "AMBIGUOUS_SKU"


def test_payment_link_and_idempotent_webhook(svc):
    l = svc.payment_link("sharma", 1000)
    assert l["upi_link"].startswith("upi://pay?") and "am=1000.00" in l["upi_link"]
    assert svc.record_payment("R001", D("1000"), "TXN1")["status"] == "RECORDED"
    assert svc.record_payment("R001", D("1000"), "TXN1")["status"] == "DUPLICATE"
    assert svc.store.balance("R001") == D("37000.00")


def test_eod_digest_counts(svc):
    deliver(svc)
    d = svc.eod_digest()
    assert d["deliveries"] == 1 and "summary" in d["speak"]
