"""ASR-style perturbations of Hinglish transcripts, for robustness measurement.

This simulates what a noisy-channel transcript tends to look like (dropped or
doubled letters, fillers, stutters, junk tokens, truncated endings). It does NOT
replace testing real audio; see evaluation/run_audio_eval.py for that.
"""
from __future__ import annotations

import random

FILLERS = ["umm", "haan", "bhaiya", "wo", "matlab", "acha", "uhh", "ji", "sir"]
JUNK = ["krr", "shh", "hmmm", "ssss", "tcch", "arre"]
TAIL = ["likh do", "kar do", "daal do", "bhej do", "do"]


def _drop_char(w: str, rng) -> str:
    if len(w) < 4:
        return w
    i = rng.randrange(1, len(w) - 1)
    return w[:i] + w[i + 1:]


def _dup_char(w: str, rng) -> str:
    i = rng.randrange(len(w))
    return w[:i] + w[i] + w[i:]


def _swap(w: str, rng) -> str:
    if len(w) < 4:
        return w
    i = rng.randrange(1, len(w) - 2)
    return w[:i] + w[i + 1] + w[i] + w[i + 2:]


def perturb(text: str, rng: random.Random, n_ops: int | None = None) -> tuple[str, list[str]]:
    words = text.split()
    ops = []
    for _ in range(n_ops or rng.randint(1, 3)):
        op = rng.choice(["drop", "dup", "swap", "filler", "stutter", "junk", "tail", "truncate"])
        i = rng.randrange(len(words))
        if op == "drop":
            words[i] = _drop_char(words[i], rng)
        elif op == "dup":
            words[i] = _dup_char(words[i], rng)
        elif op == "swap":
            words[i] = _swap(words[i], rng)
        elif op == "filler":
            words.insert(rng.randint(0, len(words)), rng.choice(FILLERS))
        elif op == "stutter":
            words.insert(i, words[i])
        elif op == "junk":
            words.insert(rng.randint(0, len(words)), rng.choice(JUNK))
        elif op == "tail":
            words.extend(rng.choice(TAIL).split())
        elif op == "truncate" and len(words) > 2:
            words[-1] = words[-1][: max(2, len(words[-1]) - 2)]
        ops.append(op)
    return " ".join(words), ops
