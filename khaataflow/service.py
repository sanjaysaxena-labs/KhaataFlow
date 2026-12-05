"""KhaataFlow workflow service: the deterministic core behind every voice tool.

No LLM runs in here. The model's only jobs are (1) hearing Hinglish and handing
raw spoken phrases to these methods and (2) reading the returned `speak` text
back to the user. Every ledger write follows
    propose  ->  spoken read-back  ->  explicit confirm  ->  policy check  ->  commit
and every policy breach turns into a supervisor approval instead of a write.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable
from urllib.parse import quote

from . import lexicon as L
from .catalog import HOME_STATE, RETAILER_BY_ID, SKU_BY_ID, Retailer
from .damage import (Assessment, ClaimLine, DamagePolicy, Decision, Delivery, InvoiceLine, assess_damage)
from .gst import Tax, ZERO_TAX, add_tax, compute_tax, q2
from .parser import Clarify
from .resolve import ResolvedItem, find_retailer, resolve_damage_phrase, resolve_item
from .store import Store, inr, paise, rupees

CONFIRM_FLAGS = {"FUZZY_NUM", "FUZZY_WORD", "FUZZY_SKU", "ASSUMED_UNIT", "ASSUMED_COUNT_1", "SELF_CORRECTED",
                 "AMBIGUOUS_TIN", "TRAILING_DO_DROPPED", "LARGE_QTY", "PARTITIVE", "STUTTER", "HOMOPHONE_RISK", "UNMATCHED_WORD"}
PROPOSAL_TTL = timedelta(minutes=15)
D = Decimal


def _tax_d(t: Tax) -> dict:
    return {"cgst": str(t.cgst), "sgst": str(t.sgst), "igst": str(t.igst)}


def _tax_from(d: dict) -> Tax:
    return Tax(D(d["cgst"]), D(d["sgst"]), D(d["igst"]))


def _line_d(l: InvoiceLine) -> dict:
    return {"sku_id": l.sku_id, "sku_name": l.sku_name, "qty_base": l.qty_base, "price": str(l.price),
            "rate": str(l.rate), "taxable": str(l.taxable), "tax": _tax_d(l.tax)}


def _line_from(d: dict) -> InvoiceLine:
    return InvoiceLine(d["sku_id"], d["sku_name"], d["qty_base"], D(d["price"]), D(d["rate"]),
                       D(d["taxable"]), _tax_from(d["tax"]))


class KhaataFlowService:
    def __init__(self, store: Store | None = None, now: Callable[[], datetime] = datetime.now,
                 policy: DamagePolicy = DamagePolicy(), undo_window: timedelta = timedelta(minutes=10),
                 opening_balances: dict[str, Decimal] | None = None):
        self.store = store or Store()
        self.now = now
        self.policy = policy
        self.undo_window = undo_window
        if opening_balances is None:
            opening_balances = {"R001": D("38000"), "R002": D("5000"), "R003": D("0"), "R004": D("29000")}
        for rid, amt in opening_balances.items():
            if amt and not self.store.one("SELECT 1 FROM ledger WHERE retailer_id=? AND kind='OPENING'", rid):
                self.store.add_entry(rid, "OPENING", amt, "opening", self.now(), "system")

    # ------------------------------------------------------------------ helpers
    def log(self, actor: str, tool: str, args: dict, status: str) -> None:
        self.store.run("INSERT INTO events(ts,actor,tool,args_json,status) VALUES(?,?,?,?,?)",
                       self.now().isoformat(), actor, tool, json.dumps(args, default=str), status)

    def _clarify(self, actor: str, tool: str, args: dict, e: Clarify) -> dict:
        self.log(actor, tool, args, f"CLARIFY:{e.code}")
        return {"status": "NEEDS_CLARIFICATION", "code": e.code, "speak": e.speak}

    def _new_id(self, prefix: str) -> str:
        return f"{prefix}-{uuid.uuid4().hex[:8]}"

    def _next_no(self, prefix: str, table: str) -> str:
        n = self.store.one(f"SELECT COUNT(*) c FROM {table}")["c"] + 1
        return f"{prefix}-{n:05d}"

    def _save_proposal(self, kind: str, actor: str, payload: dict) -> str:
        pid = self._new_id("P")
        self.store.run("INSERT INTO proposals VALUES(?,?,?,?,?,?,?)", pid, kind, actor, json.dumps(payload),
                       "AWAITING_CONFIRMATION", self.now().isoformat(), None)
        return pid

    def _set_proposal(self, pid: str, status: str, result: dict | None = None) -> None:
        self.store.run("UPDATE proposals SET status=?, result_json=COALESCE(?,result_json) WHERE proposal_id=?",
                       status, json.dumps(result, default=str) if result is not None else None, pid)

    def _confirm_prefix(self, flags: set[str]) -> str:
        hot = sorted(flags & CONFIRM_FLAGS)
        if not hot:
            return ""
        if "LARGE_QTY" in hot:
            return "Dhyan do, quantity bahut zyada hai, number ek baar dhyan se check karo. "
        return "Mujhe thoda shak hai ki maine sahi suna, isliye number dhyan se check karo. "

    # ------------------------------------------------------------------ lookup
    def lookup_retailer(self, query: str, actor: str = "agent") -> dict:
        try:
            r = find_retailer(query)
        except Clarify as e:
            return self._clarify(actor, "lookup_retailer", {"query": query}, e)
        bal = self.store.balance(r.retailer_id)
        avail = r.credit_limit - bal
        self.log(actor, "lookup_retailer", {"query": query}, "OK")
        return {"status": "OK", "retailer_id": r.retailer_id, "name": r.name, "outstanding": str(bal),
                "credit_limit": str(r.credit_limit), "available_credit": str(avail),
                "speak": f"{r.name}: abhi baki {inr(bal)}, credit limit {inr(r.credit_limit)}, "
                         f"available {inr(max(avail, D(0)))}."}

    # ------------------------------------------------------------------ delivery
    def propose_delivery(self, retailer_query: str, items: list[str], actor: str = "agent") -> dict:
        args = {"retailer": retailer_query, "items": items}
        try:
            if not items:
                raise Clarify("NO_ITEMS", "Kaun se items deliver hue? Bolo.")
            r = find_retailer(retailer_query)
            merged: dict[str, ResolvedItem] = {}
            for text in items:
                it = resolve_item(text)
                if it.sku.sku_id in merged:
                    m = merged[it.sku.sku_id]
                    m.qty_base += it.qty_base
                    m.parts += it.parts
                    m.flags |= it.flags
                else:
                    merged[it.sku.sku_id] = it
        except Clarify as e:
            return self._clarify(actor, "propose_delivery", args, e)

        intra = r.state_code == HOME_STATE
        lines, tax_total = [], ZERO_TAX
        for it in merged.values():
            taxable = q2(D(it.qty_base) * it.sku.price)
            tax = compute_tax(taxable, it.sku.gst_rate, intra)
            lines.append(InvoiceLine(it.sku.sku_id, it.sku.name, it.qty_base, it.sku.price, it.sku.gst_rate, taxable, tax))
            tax_total = add_tax(tax_total, tax)
        taxable_total = sum((l.taxable for l in lines), D("0.00"))
        total = taxable_total + tax_total.total
        outstanding = self.store.balance(r.retailer_id)
        breach = outstanding + total > r.credit_limit
        flags = set().union(*(it.flags for it in merged.values()))
        payload = {"retailer_id": r.retailer_id, "intra": intra, "lines": [_line_d(l) for l in lines],
                   "total": str(total), "flags": sorted(flags), "credit_breach": breach,
                   "spoken": [it.spoken() for it in merged.values()]}
        pid = self._save_proposal("delivery", actor, payload)

        gst_word = "CGST+SGST" if intra else "IGST"
        speak = (self._confirm_prefix(flags) + f"{r.name} ko: " + ", ".join(payload["spoken"]) +
                 f". Taxable {inr(taxable_total)}, {gst_word} {inr(tax_total.total)}, total {inr(total)}.")
        if breach:
            speak += (f" Dhyan do: ye credit limit {inr(r.credit_limit)} se upar jayega "
                      f"(abhi baki {inr(outstanding)}), supervisor approval lagega.")
        speak += " Sab sahi hai? Haan ya nahi bolo."
        self.log(actor, "propose_delivery", args, "AWAITING_CONFIRMATION")
        return {"status": "AWAITING_CONFIRMATION", "proposal_id": pid, "total": str(total), "flags": sorted(flags),
                "credit_breach": breach, "speak": speak}

    def _commit_delivery(self, pid: str, payload: dict, actor: str, override: bool, approval_id: str | None = None) -> dict:
        r = RETAILER_BY_ID[payload["retailer_id"]]
        total = D(payload["total"])
        bal = self.store.balance(r.retailer_id)
        if not override and bal + total > r.credit_limit:
            return self._escalate(pid, ["CREDIT_LIMIT_BREACH"],
                                  f"{r.name}: invoice {inr(total)}, baki {inr(bal)}, limit {inr(r.credit_limit)}")
        now = self.now()
        invoice_no = self._next_no("INV", "deliveries")
        did = self._new_id("D")
        self.store.run("INSERT INTO deliveries VALUES(?,?,?,?,?,?,?,?)", did, invoice_no, r.retailer_id,
                       now.isoformat(), int(payload["intra"]), json.dumps(payload["lines"]), paise(total), "ACTIVE")
        eid = self.store.add_entry(r.retailer_id, "INVOICE", total, invoice_no, now, actor,
                                   meta={"override": override, "approval_id": approval_id})
        new_bal = self.store.balance(r.retailer_id)
        res = {"status": "COMMITTED", "kind": "delivery", "invoice_no": invoice_no, "delivery_id": did,
               "entry_id": eid, "committed_at": now.isoformat(), "total": str(total), "balance": str(new_bal),
               "speak": f"Ho gaya. Invoice {invoice_no}, {inr(total)}. {r.name} ka naya baki {inr(new_bal)}."}
        self._set_proposal(pid, "COMMITTED", res)
        return res

    # ------------------------------------------------------------------ damage
    def _delivery(self, row) -> Delivery:
        return Delivery(row["delivery_id"], row["invoice_no"], row["retailer_id"], datetime.fromisoformat(row["created_at"]),
                        bool(row["intra"]), [_line_from(d) for d in json.loads(row["lines_json"])])

    def propose_damage(self, retailer_query: str, damaged_items: list[str], invoice_no: str | None = None,
                       photo_attached: bool = False, actor: str = "agent") -> dict:
        args = {"retailer": retailer_query, "items": damaged_items, "invoice_no": invoice_no}
        try:
            if not damaged_items:
                raise Clarify("NO_ITEMS", "Kya kharab hua? Item aur quantity bolo.")
            r = find_retailer(retailer_query)
            if invoice_no:
                row = self.store.one("SELECT * FROM deliveries WHERE invoice_no=? AND retailer_id=? AND status='ACTIVE'",
                                     invoice_no.upper(), r.retailer_id)
            else:
                row = self.store.one("SELECT * FROM deliveries WHERE retailer_id=? AND status='ACTIVE' "
                                     "ORDER BY created_at DESC, rowid DESC LIMIT 1", r.retailer_id)
            if row is None:
                raise Clarify("NO_DELIVERY", f"{r.name} ki koi active delivery nahi mili. Invoice number bolo.")
            claims, flags = [], set()
            for text in damaged_items:
                pc = resolve_damage_phrase(text)
                it = pc.item
                flags |= it.flags
                claims.append(ClaimLine(it.sku.sku_id, it.qty_base, it.pct if it.pct is not None else D("100"),
                                        it.damage_kind or "OTHER", pc.container_base))
        except Clarify as e:
            return self._clarify(actor, "propose_damage", args, e)

        delivery = self._delivery(row)
        prior_q, prior_t = self._prior_claims(delivery.delivery_id)
        recent = self.store.one(
            "SELECT COUNT(*) c FROM claims WHERE retailer_id=? AND status IN ('COMMITTED','PENDING') AND created_at>=?",
            r.retailer_id, (self.now() - timedelta(days=7)).isoformat())["c"]
        a = assess_damage(delivery, claims, prior_qty=prior_q, prior_tax=prior_t, recent_claim_count=recent,
                          now=self.now(), policy=self.policy, photo_attached=photo_attached)
        if a.decision == Decision.REJECT:
            self.log(actor, "propose_damage", args, "REJECTED:" + ",".join(a.reasons))
            return {"status": "REJECTED_BY_POLICY", "reasons": a.reasons,
                    "speak": f"Invoice {delivery.invoice_no} par ye claim nahi ho sakta. " + " ".join(a.messages)}
        payload = {"delivery_id": delivery.delivery_id, "invoice_no": delivery.invoice_no, "retailer_id": r.retailer_id,
                   "decision": a.decision.value, "reasons": a.reasons, "flags": sorted(flags),
                   "lines": [{"sku_id": l.sku_id, "sku_name": l.sku_name, "qty_base": l.qty_base, "pct": str(l.pct),
                              "kind": l.kind, "taxable": str(l.taxable), "tax": _tax_d(l.tax)} for l in a.lines],
                   "taxable": str(a.taxable), "tax": _tax_d(a.tax), "total": str(a.total)}
        pid = self._save_proposal("damage", actor, payload)
        parts = []
        for l in a.lines:
            sku = SKU_BY_ID[l.sku_id]
            pct = "" if l.pct == 100 else f" ({l.pct}% value damage)"
            parts.append(f"{l.qty_base} {L.UNIT_SPOKEN.get(sku.base_unit, sku.base_unit)} {l.sku_name}{pct}")
        speak = (self._confirm_prefix(flags) + f"Invoice {delivery.invoice_no} par damage: " + ", ".join(parts) +
                 f". Credit note: taxable {inr(a.taxable)}, GST {inr(a.tax.total)}, total {inr(a.total)}.")
        if a.decision == Decision.NEEDS_SUPERVISOR:
            speak += " Supervisor approval lagega: " + " ".join(a.messages)
        speak += " Confirm karun? Haan ya nahi bolo."
        self.log(actor, "propose_damage", args, "AWAITING_CONFIRMATION:" + a.decision.value)
        return {"status": "AWAITING_CONFIRMATION", "proposal_id": pid, "decision": a.decision.value,
                "reasons": a.reasons, "credit_total": str(a.total), "flags": sorted(flags), "speak": speak}

    def _prior_claims(self, delivery_id: str) -> tuple[dict[str, int], dict[str, Tax]]:
        pq: dict[str, int] = {}
        pt: dict[str, Tax] = {}
        for row in self.store.q("SELECT lines_json FROM claims WHERE delivery_id=? AND status IN ('COMMITTED','PENDING')", delivery_id):
            for l in json.loads(row["lines_json"]):
                pq[l["sku_id"]] = pq.get(l["sku_id"], 0) + l["qty_base"]
                pt[l["sku_id"]] = add_tax(pt.get(l["sku_id"], ZERO_TAX), _tax_from(l["tax"]))
        return pq, pt

    def _commit_damage(self, pid: str, payload: dict, actor: str, override: bool, approval_id: str | None = None) -> dict:
        if payload["decision"] == Decision.NEEDS_SUPERVISOR.value and not override:
            r = RETAILER_BY_ID[payload["retailer_id"]]
            cid = self._new_id("C")
            self.store.run("INSERT INTO claims VALUES(?,?,?,?,?,?,?,?)", cid, payload["delivery_id"], payload["retailer_id"],
                           self.now().isoformat(), json.dumps(payload["lines"]), paise(D(payload["total"])), "PENDING", None)
            payload["claim_id"] = cid
            self.store.run("UPDATE proposals SET payload_json=? WHERE proposal_id=?", json.dumps(payload), pid)
            return self._escalate(pid, payload["reasons"],
                                  f"{r.name}: damage claim {inr(D(payload['total']))} on {payload['invoice_no']}")
        now = self.now()
        total = D(payload["total"])
        cn_no = self._next_no("CN", "claims")
        eid = self.store.add_entry(payload["retailer_id"], "CREDIT_NOTE", -total, cn_no, now, actor,
                                   meta={"invoice_no": payload["invoice_no"], "override": override, "approval_id": approval_id})
        cid = payload.get("claim_id")
        if cid:
            self.store.run("UPDATE claims SET status='COMMITTED', entry_id=? WHERE claim_id=?", eid, cid)
        else:
            cid = self._new_id("C")
            self.store.run("INSERT INTO claims VALUES(?,?,?,?,?,?,?,?)", cid, payload["delivery_id"], payload["retailer_id"],
                           now.isoformat(), json.dumps(payload["lines"]), paise(total), "COMMITTED", eid)
        bal = self.store.balance(payload["retailer_id"])
        res = {"status": "COMMITTED", "kind": "damage", "credit_note_no": cn_no, "claim_id": cid, "entry_id": eid,
               "committed_at": now.isoformat(), "total": str(total), "balance": str(bal),
               "speak": f"Ho gaya. Credit note {cn_no}, {inr(total)}. Naya baki {inr(bal)}."}
        self._set_proposal(pid, "COMMITTED", res)
        return res

    # ------------------------------------------------------------------ confirm / cancel / approvals
    def _escalate(self, pid: str, reasons: list[str], summary: str) -> dict:
        aid = self._new_id("A")
        self.store.run("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,?)", aid, pid, json.dumps(reasons), summary,
                       "PENDING", self.now().isoformat(), None, None, None)
        res = {"status": "PENDING_SUPERVISOR", "approval_id": aid, "reasons": reasons,
               "speak": "Ye supervisor approval ke liye bhej diya hai. Approve hote hi ledger update ho jayega, "
                        "abhi kuch nahi likha gaya."}
        self._set_proposal(pid, "PENDING_APPROVAL", res)
        return res

    def confirm_action(self, proposal_id: str, actor: str = "agent") -> dict:
        row = self.store.one("SELECT * FROM proposals WHERE proposal_id=?", proposal_id)
        if row is None:
            return {"status": "ERROR", "speak": "Ye request mujhe mili nahi, dobara bolo."}
        st = row["status"]
        if st in ("COMMITTED", "PENDING_APPROVAL"):
            return {**json.loads(row["result_json"]), "idempotent_replay": True}
        if st != "AWAITING_CONFIRMATION":
            return {"status": "ERROR", "speak": f"Ye request ab {st.lower()} hai, dobara shuru karo."}
        if self.now() - datetime.fromisoformat(row["created_at"]) > PROPOSAL_TTL:
            self._set_proposal(row["proposal_id"], "EXPIRED")
            return {"status": "ERROR", "speak": "Ye request purani ho gayi, dobara bolo."}
        payload = json.loads(row["payload_json"])
        fn = self._commit_delivery if row["kind"] == "delivery" else self._commit_damage
        res = fn(proposal_id, payload, row["actor"], False)
        self.log(actor, "confirm_action", {"proposal_id": proposal_id}, res["status"])
        return res

    def cancel_action(self, proposal_id: str, actor: str = "agent") -> dict:
        row = self.store.one("SELECT status FROM proposals WHERE proposal_id=?", proposal_id)
        if row and row["status"] == "AWAITING_CONFIRMATION":
            self._set_proposal(proposal_id, "CANCELLED")
            self.log(actor, "cancel_action", {"proposal_id": proposal_id}, "CANCELLED")
            return {"status": "CANCELLED", "speak": "Theek hai, cancel kar diya. Kuch nahi likha gaya."}
        return {"status": "ERROR", "speak": "Cancel karne ke liye koi pending request nahi hai."}

    def pending_approvals(self) -> list[dict]:
        return [{"approval_id": r["approval_id"], "proposal_id": r["proposal_id"], "reasons": json.loads(r["reasons_json"]),
                 "summary": r["summary"], "created_at": r["created_at"]}
                for r in self.store.q("SELECT * FROM approvals WHERE status='PENDING' ORDER BY created_at")]

    def decide_approval(self, approval_id: str, decision: str, supervisor: str, note: str = "") -> dict:
        """Supervisor-only path (HTTP / console). Deliberately NOT an agent tool."""
        a = self.store.one("SELECT * FROM approvals WHERE approval_id=?", approval_id)
        if a is None or a["status"] != "PENDING":
            return {"status": "ERROR", "speak": "Ye approval pending nahi hai."}
        decision = decision.upper()
        if decision not in ("APPROVE", "REJECT"):
            return {"status": "ERROR", "speak": "Decision APPROVE ya REJECT hona chahiye."}
        p = self.store.one("SELECT * FROM proposals WHERE proposal_id=?", a["proposal_id"])
        payload = json.loads(p["payload_json"])
        new = "APPROVED" if decision == "APPROVE" else "REJECTED"
        self.store.run("UPDATE approvals SET status=?, decided_by=?, decided_at=?, note=? WHERE approval_id=?",
                       new, supervisor, self.now().isoformat(), note, approval_id)
        if decision == "REJECT":
            self._set_proposal(p["proposal_id"], "REJECTED", {"status": "REJECTED", "speak": "Supervisor ne reject kar diya."})
            if payload.get("claim_id"):
                self.store.run("UPDATE claims SET status='REJECTED' WHERE claim_id=?", payload["claim_id"])
            self.log(supervisor, "decide_approval", {"approval_id": approval_id}, "REJECTED")
            return {"status": "REJECTED", "approval_id": approval_id}
        fn = self._commit_delivery if p["kind"] == "delivery" else self._commit_damage
        res = fn(p["proposal_id"], payload, p["actor"], True, approval_id)
        self.log(supervisor, "decide_approval", {"approval_id": approval_id}, "APPROVED")
        return {**res, "approval_id": approval_id}

    # ------------------------------------------------------------------ undo
    def undo_last(self, actor: str = "agent") -> dict:
        rows = self.store.q("SELECT * FROM proposals WHERE actor=? AND status='COMMITTED' ORDER BY created_at DESC, rowid DESC", actor)
        for p in rows:
            res = json.loads(p["result_json"])
            entry = self.store.one("SELECT * FROM ledger WHERE entry_id=?", res["entry_id"])
            if self.store.one("SELECT 1 FROM ledger WHERE reverses=?", res["entry_id"]):
                continue  # already undone, look at the one before it
            now = self.now()
            if now - datetime.fromisoformat(res["committed_at"]) > self.undo_window:
                return {"status": "ERROR", "speak": "Undo window nikal gayi. Supervisor se correction karwao."}
            if p["kind"] == "delivery":
                if self.store.one("SELECT 1 FROM claims WHERE delivery_id=? AND status IN ('COMMITTED','PENDING')", res["delivery_id"]):
                    return {"status": "ERROR", "speak": "Is invoice par damage claim hai, pehle woh undo karo."}
                self.store.run("UPDATE deliveries SET status='REVERSED' WHERE delivery_id=?", res["delivery_id"])
            else:
                self.store.run("UPDATE claims SET status='REVERSED' WHERE claim_id=?", res["claim_id"])
            self.store.add_entry(entry["retailer_id"], "REVERSAL", -rupees(entry["amount_paise"]), f"undo:{res['entry_id']}",
                                 now, actor, reverses=res["entry_id"])
            self._set_proposal(p["proposal_id"], "UNDONE")
            bal = self.store.balance(entry["retailer_id"])
            self.log(actor, "undo_last", {}, "UNDONE")
            return {"status": "UNDONE", "balance": str(bal),
                    "speak": f"Undo ho gaya. {RETAILER_BY_ID[entry['retailer_id']].name} ka baki wapas {inr(bal)}."}
        return {"status": "ERROR", "speak": "Undo karne ke liye kuch nahi mila."}

    # ------------------------------------------------------------------ payments & reporting
    def payment_link(self, retailer_query: str, amount: float | None = None, actor: str = "agent") -> dict:
        try:
            r = find_retailer(retailer_query)
        except Clarify as e:
            return self._clarify(actor, "payment_link", {"retailer": retailer_query}, e)
        bal = self.store.balance(r.retailer_id)
        if bal <= 0:
            return {"status": "ERROR", "speak": f"{r.name} ka koi baki nahi hai."}
        amt = q2(D(str(amount))) if amount is not None else bal
        if amt <= 0 or amt > bal:
            return {"status": "ERROR", "speak": f"Amount {inr(bal)} se zyada ya zero nahi ho sakta."}
        note = f"KhaataFlow dues {r.retailer_id}"
        link = f"upi://pay?pa={quote('khaataflow@upi')}&pn={quote('KhaataFlow Distributors')}&am={amt}&cu=INR&tn={quote(note)}"
        self.log(actor, "payment_link", {"retailer": r.retailer_id, "amount": str(amt)}, "OK")
        return {"status": "OK", "upi_link": link, "amount": str(amt),
                "speak": f"{r.name} ko {inr(amt)} ka UPI link bhej diya hai."}

    def record_payment(self, retailer_id: str, amount: Decimal, txn_ref: str) -> dict:
        """Called by the UPI/PSP webhook, idempotent on txn_ref."""
        if self.store.one("SELECT 1 FROM ledger WHERE kind='PAYMENT' AND ref=?", txn_ref):
            return {"status": "DUPLICATE"}
        self.store.add_entry(retailer_id, "PAYMENT", -amount, txn_ref, self.now(), "upi-webhook")
        return {"status": "RECORDED", "balance": str(self.store.balance(retailer_id))}

    def eod_digest(self) -> dict:
        day = self.now().date().isoformat()
        inv = self.store.q("SELECT amount_paise FROM ledger WHERE kind='INVOICE' AND created_at LIKE ?", day + "%")
        cn = self.store.q("SELECT amount_paise FROM ledger WHERE kind='CREDIT_NOTE' AND created_at LIKE ?", day + "%")
        pay = self.store.q("SELECT amount_paise FROM ledger WHERE kind='PAYMENT' AND created_at LIKE ?", day + "%")
        pending = len(self.pending_approvals())
        s = lambda rows: rupees(sum(r["amount_paise"] for r in rows))
        top = sorted(((self.store.balance(r), RETAILER_BY_ID[r].name) for r in RETAILER_BY_ID), reverse=True)[:3]
        speak = (f"Aaj ka summary: {len(inv)} deliveries, {inr(s(inv))}. Damage credit {inr(-s(cn))}. "
                 f"Payment mili {inr(-s(pay))}. {pending} approval pending. Sabse zyada baki: " +
                 ", ".join(f"{n} {inr(b)}" for b, n in top) + ".")
        return {"date": day, "deliveries": len(inv), "invoiced": str(s(inv)), "damage_credit": str(-s(cn)),
                "payments": str(-s(pay)), "pending_approvals": pending, "speak": speak}

    def ledger_view(self, retailer_id: str) -> dict:
        rows = self.store.q("SELECT * FROM ledger WHERE retailer_id=? ORDER BY entry_id", retailer_id)
        return {"retailer_id": retailer_id, "balance": str(self.store.balance(retailer_id)),
                "entries": [{"id": r["entry_id"], "kind": r["kind"], "amount": str(rupees(r["amount_paise"])),
                             "ref": r["ref"], "at": r["created_at"], "reverses": r["reverses"]} for r in rows]}

    def trace(self, limit: int = 100) -> list[dict]:
        return [{"id": r["id"], "ts": r["ts"], "actor": r["actor"], "tool": r["tool"],
                 "args": json.loads(r["args_json"]), "status": r["status"]}
                for r in self.store.q("SELECT * FROM events ORDER BY id DESC LIMIT ?", limit)]
