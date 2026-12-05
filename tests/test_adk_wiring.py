"""Run the REAL ADK Runner + tool dispatch with a scripted model in place of Gemini.

Proves: tool schemas are valid, ADK injects ToolContext, tools mutate the ledger only
via the confirm step, and a clarification short-circuits writes. Does NOT prove Gemini
chooses these calls from audio; that is evaluation/run_audio_eval.py (needs a key).
"""
import asyncio
from decimal import Decimal as D

import pytest
from google.adk.agents import Agent
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from khaataflow import tools
from khaataflow.service import KhaataFlowService


class ScriptedLlm(BaseLlm):
    """Replays a fixed list of model turns; each turn is a function call or text."""
    model: str = "scripted"
    turns: list = []
    cursor: dict = {"i": 0}

    async def generate_content_async(self, llm_request, stream=False):
        turn = self.turns[self.cursor["i"]]
        self.cursor["i"] += 1
        if isinstance(turn, str):
            part = types.Part(text=turn)
        else:
            name, args_fn = turn
            part = types.Part(function_call=types.FunctionCall(name=name, args=args_fn(llm_request)))
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


def last_response(llm_request, key):
    for c in reversed(llm_request.contents):
        for p in c.parts or []:
            if p.function_response:
                return p.function_response.response[key]
    raise AssertionError("no function_response yet")


async def drive(turns, user_text, svc):
    tools.set_service(svc)
    llm = ScriptedLlm(turns=turns, cursor={"i": 0})
    agent = Agent(name="t", model=llm, instruction="x", tools=tools.ALL_TOOLS)
    ss = InMemorySessionService()
    runner = Runner(agent=agent, app_name="t", session_service=ss)
    await ss.create_session(app_name="t", user_id="u1", session_id="s1")
    msg = types.Content(role="user", parts=[types.Part(text=user_text)])
    events = [e async for e in runner.run_async(user_id="u1", session_id="s1", new_message=msg)]
    return events


def calls(events):
    return [(p.function_call.name, dict(p.function_call.args))
            for e in events for p in (e.content.parts if e.content else []) if p.function_call]


def test_propose_then_confirm_through_adk(svc):
    turns = [
        ("record_delivery", lambda r: {"retailer_name": "sharma ji", "items": ["do peti maggi", "ek bori chini"]}),
        ("confirm_pending_action", lambda r: {"proposal_id": last_response(r, "proposal_id")}),
        "Ho gaya.",
    ]
    ev = asyncio.run(drive(turns, "sharma ji ko do peti maggi aur ek bori chini", svc))
    assert [c[0] for c in calls(ev)] == ["record_delivery", "confirm_pending_action"]
    assert svc.store.balance("R001") == D("38000") + D("4945.50")
    assert [t["tool"] for t in svc.trace()][:2] == ["confirm_action", "propose_delivery"]


def test_without_confirm_nothing_is_written(svc):
    turns = [("record_delivery", lambda r: {"retailer_name": "sharma", "items": ["do peti maggi"]}), "Confirm karun?"]
    asyncio.run(drive(turns, "sharma ko do peti maggi", svc))
    assert svc.store.balance("R001") == D("38000.00")


def test_clarification_flows_back_as_tool_result(svc):
    turns = [("record_delivery", lambda r: {"retailer_name": "sharma", "items": ["do bori maggi"]}),
             ("lookup_retailer", lambda r: {"retailer_name": "sharma"}), "ok"]
    ev = asyncio.run(drive(turns, "x", svc))
    first = next(p.function_response.response for e in ev for p in (e.content.parts if e.content else []) if p.function_response)
    assert first["status"] == "NEEDS_CLARIFICATION" and first["code"] == "UNIT_NOT_VALID_FOR_SKU"
    assert svc.store.balance("R001") == D("38000.00")


def test_agent_has_no_supervisor_approval_tool():
    names = {t.__name__ for t in tools.ALL_TOOLS}
    assert not any("approve" in n or "override" in n for n in names)
