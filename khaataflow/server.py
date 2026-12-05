"""FastAPI server: Gemini Live audio websocket + supervisor/ledger REST API.

Run:  uvicorn khaataflow.server:app --port 8080
Env:  GOOGLE_API_KEY (AI Studio)  or  GOOGLE_GENAI_USE_VERTEXAI=TRUE + GOOGLE_CLOUD_PROJECT/LOCATION
      SUPERVISOR_TOKEN  shared secret for /api/approvals/* (prototype; use IAP / Firebase Auth in prod)
"""
from __future__ import annotations

import asyncio
import json
import os
from decimal import Decimal
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from google.adk.agents import LiveRequestQueue
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from .agent import make_run_config, root_agent
from .service import KhaataFlowService
from .tools import set_service

APP_NAME = "khaataflow"
STATIC = Path(__file__).parent / "static"


def create_app(service: KhaataFlowService | None = None) -> FastAPI:
    service = service or KhaataFlowService(store=None)
    set_service(service)
    app = FastAPI(title="KhaataFlow")
    sessions = InMemorySessionService()
    runner = Runner(app_name=APP_NAME, agent=root_agent, session_service=sessions)
    token = os.getenv("SUPERVISOR_TOKEN", "dev-supervisor")

    def supervisor(x_supervisor_token: str = Header(default="")):
        if x_supervisor_token != token:
            raise HTTPException(401, "supervisor token required")
        return "supervisor"

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/")
    def console():
        return FileResponse(STATIC / "console.html")

    # ---------- read-only views used by the live console ----------
    @app.get("/api/trace")
    def trace(limit: int = 50):
        return service.trace(limit)

    @app.get("/api/ledger/{retailer_id}")
    def ledger(retailer_id: str):
        return service.ledger_view(retailer_id)

    @app.get("/api/eod")
    def eod():
        return service.eod_digest()

    @app.get("/api/approvals")
    def approvals():
        return service.pending_approvals()

    # ---------- supervisor actions (NOT agent tools) ----------
    @app.post("/api/approvals/{approval_id}/{decision}")
    def decide(approval_id: str, decision: str, who: str = Depends(supervisor), note: str = ""):
        res = service.decide_approval(approval_id, decision, who, note)
        if res.get("status") == "ERROR":
            raise HTTPException(409, res["speak"])
        return res

    # ---------- PSP webhook (simulated; verify signature in prod) ----------
    @app.post("/api/upi/webhook")
    def upi_webhook(body: dict):
        return service.record_payment(body["retailer_id"], Decimal(str(body["amount"])), body["txn_ref"])

    # ---------- live voice ----------
    @app.websocket("/ws/{user_id}/{session_id}")
    async def live(ws: WebSocket, user_id: str, session_id: str):
        await ws.accept()
        if not await sessions.get_session(app_name=APP_NAME, user_id=user_id, session_id=session_id):
            await sessions.create_session(app_name=APP_NAME, user_id=user_id, session_id=session_id)
        queue = LiveRequestQueue()

        async def upstream():
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    return
                if msg.get("bytes") is not None:      # raw PCM16 mono 16 kHz from the browser
                    queue.send_realtime(types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
                elif msg.get("text"):
                    data = json.loads(msg["text"])
                    if data.get("type") == "text":    # typed fallback for loud environments
                        queue.send_content(types.Content(role="user", parts=[types.Part(text=data["text"])]))

        async def downstream():
            async for event in runner.run_live(user_id=user_id, session_id=session_id,
                                               live_request_queue=queue, run_config=make_run_config()):
                await ws.send_text(event.model_dump_json(exclude_none=True, by_alias=True))

        tasks = [asyncio.create_task(upstream()), asyncio.create_task(downstream())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        except WebSocketDisconnect:
            pass
        finally:
            queue.close()
            for t in tasks:
                t.cancel()

    return app


app = create_app()
