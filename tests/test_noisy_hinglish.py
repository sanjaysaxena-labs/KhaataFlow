"""Noisy warehouse Hinglish, text level.

Part 1: hand-written corpus of the failure modes we expect from a noisy channel.
Part 2: ASR-noise simulator; measures how often a perturbed transcript produces a
        WRONG quantity that is NOT flagged for explicit confirmation ("silent error").

Honest scope: this tests the transcript -> ledger-quantity layer. Acoustic noise
robustness of Gemini Live itself is measured by evaluation/run_audio_eval.py.
"""
import json
import random
from collections import Counter
from pathlib import Path
from decimal import Decimal as D

import pytest

from evaluation.noise_text import perturb
from khaataflow.parser import Clarify
from khaataflow.resolve import resolve_damage_phrase, resolve_item
from khaataflow.service import CONFIRM_FLAGS

CASES = json.loads((Path(__file__).parent / "data" / "noisy_hinglish.json").read_text())


@pytest.mark.parametrize("c", CASES, ids=[c["text"][:40] for c in CASES])
def test_corpus(c):
    run = resolve_damage_phrase if c["mode"] == "damage" else (lambda t: type("W", (), {"item": resolve_item(t), "container_base": None})())
    if "clarify" in c:
        with pytest.raises(Clarify) as e:
            run(c["text"])
        assert e.value.code == c["clarify"] and e.value.speak
        return
    r = run(c["text"])
    it = r.item
    assert (it.sku.sku_id, it.qty_base) == (c["sku"], c["qty"])
    for f in c["flags"]:
        assert f in it.flags, f"expected flag {f}, got {sorted(it.flags)}"
    if "container" in c:
        assert r.container_base == c["container"]
    if "kind" in c:
        assert it.damage_kind == c["kind"]
    if "pct" in c:
        assert it.pct == c["pct"]


def _clean_item_cases():
    return [c for c in CASES if c["mode"] == "item" and "clarify" not in c and not c["flags"]
            and not any(ord(ch) > 127 for ch in c["text"])]


def simulate(seeds=60):
    out = Counter()
    silent = []
    rng = random.Random(2026)
    for c in _clean_item_cases():
        for _ in range(seeds):
            noisy, ops = perturb(c["text"], rng)
            try:
                it = resolve_item(noisy)
            except Clarify:
                out["clarify"] += 1
                continue
            right = (it.sku.sku_id, it.qty_base) == (c["sku"], c["qty"])
            flagged = bool(it.flags & CONFIRM_FLAGS)
            if right and not flagged:
                out["correct_clean"] += 1
            elif right:
                out["correct_flagged"] += 1
            elif flagged:
                out["wrong_but_flagged"] += 1
            else:
                out["SILENT_ERROR"] += 1
                silent.append((c["text"], noisy, ops, it.sku.sku_id, it.qty_base))
    return out, silent


def test_noise_simulation_silent_error_rate():
    out, silent = simulate()
    total = sum(out.values())
    rate = out["SILENT_ERROR"] / total
    print("\n", dict(out), f"silent-error rate = {rate:.2%} of {total}")
    for s in silent[:12]:
        print("  SILENT:", s)
    assert out["SILENT_ERROR"] == 0, f"silent errors: {silent[:5]}"


def test_readback_always_states_resolved_quantity_and_base_units(svc):
    """Whatever the noise did, the user hears the *resolved* number and packet count before any write."""
    p = svc.propose_delivery("sharma", ["paanc peti maggi"])
    assert "5 peti" in p["speak"] and "480 packet" in p["speak"] and "shak" in p["speak"]
