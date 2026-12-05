"""ADK function tools. Thin wrappers: every rule lives in KhaataFlowService.

Design notes
 * The model passes RAW SPOKEN PHRASES ("ek peti mein se paanch packet phate"),
   not numbers. Units, fractions, partial packs and SKU matching are resolved in
   code, so the model cannot mis-convert "peti" or "katta".
 * Every tool returns a `speak` string; the agent reads it back verbatim.
 * Supervisor approval is intentionally NOT a tool: the agent cannot approve its
   own escalation. It is an authenticated HTTP action (see server.py).
"""
from __future__ import annotations

from google.adk.tools import ToolContext

from .service import KhaataFlowService

_service: KhaataFlowService | None = None


def set_service(s: KhaataFlowService) -> None:
    global _service
    _service = s


def svc() -> KhaataFlowService:
    global _service
    if _service is None:
        _service = KhaataFlowService()
    return _service


def _actor(ctx: ToolContext | None) -> str:
    try:
        return f"{ctx.user_id}"
    except Exception:
        return "agent"


def lookup_retailer(retailer_name: str, tool_context: ToolContext) -> dict:
    """Look up a retailer by the name as spoken (e.g. "sharma ji", "gupta kirana") and return
    outstanding balance, credit limit and available credit. Read the `speak` field aloud."""
    return svc().lookup_retailer(retailer_name, _actor(tool_context))


def record_delivery(retailer_name: str, items: list[str], tool_context: ToolContext) -> dict:
    """Propose a delivery to a retailer. `items` is a list of RAW spoken item phrases exactly as
    heard, one per product, e.g. ["teen peti maggi", "ek bori chini", "do tin tel"]. Do NOT convert
    units or numbers yourself. Returns a spoken read-back and a proposal_id. NOTHING is written
    until confirm_pending_action is called after the user says yes. If status is
    NEEDS_CLARIFICATION, ask the user the question in `speak`."""
    return svc().propose_delivery(retailer_name, items, _actor(tool_context))


def report_damage(retailer_name: str, damaged_items: list[str], invoice_no: str,
                  photo_attached: bool, tool_context: ToolContext) -> dict:
    """Propose a damage deduction (credit note) against a retailer's delivery. `damaged_items` are
    RAW spoken phrases, e.g. ["ek peti mein se paanch packet phate hue maggi"] or
    ["do peti maggi leak"] or ["teen packet maggi 40 percent kharab"]. Pass invoice_no as an empty
    string to use the retailer's latest delivery. Policy validation runs in code: over-claims are
    rejected, large claims are routed to a supervisor. Nothing is written until the user confirms."""
    return svc().propose_damage(retailer_name, damaged_items, invoice_no or None, photo_attached, _actor(tool_context))


def confirm_pending_action(proposal_id: str, tool_context: ToolContext) -> dict:
    """Commit a proposal ONLY after the user has clearly said yes (haan / theek hai / confirm) to the
    spoken read-back of that exact proposal. Never call this on your own initiative."""
    return svc().confirm_action(proposal_id, _actor(tool_context))


def cancel_pending_action(proposal_id: str, tool_context: ToolContext) -> dict:
    """Cancel a proposal the user rejected (nahi / cancel / rehne do). Nothing is written."""
    return svc().cancel_action(proposal_id, _actor(tool_context))


def undo_last_action(tool_context: ToolContext) -> dict:
    """Undo the user's most recent committed action (wapas / undo / galti ho gayi) within the undo
    window. Adds a reversing ledger entry; history is kept."""
    return svc().undo_last(_actor(tool_context))


def send_payment_link(retailer_name: str, amount: float, tool_context: ToolContext) -> dict:
    """Generate a UPI payment link for a retailer's dues. amount=0 means the full outstanding."""
    return svc().payment_link(retailer_name, amount or None, _actor(tool_context))


def end_of_day_summary(tool_context: ToolContext) -> dict:
    """Today's deliveries, damage credits, payments, pending approvals and top dues, for the EOD digest."""
    return svc().eod_digest()


ALL_TOOLS = [lookup_retailer, record_delivery, report_damage, confirm_pending_action, cancel_pending_action,
             undo_last_action, send_payment_link, end_of_day_summary]
