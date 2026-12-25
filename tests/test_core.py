import random

import numpy as np
import pytest

from wordtrue.audio import RATE, BadAudio, TurnDetector, decode
from wordtrue.contexts import RECIPES, sample, sound_alikes
from wordtrue.metrics import paired_bootstrap, score, summary

REF, CTX = "Please refill the Lorvex today", ["Lorvex", "Norvax", "Tamidol"]


def test_perfect_and_missed_term():
    s = score(REF, "please refill the lorvex, today!", CTX)
    assert (s["errors"], s["invented"], s["intact"]) == (0, 0, 1)
    s = score(REF, "please refill the lower back today", CTX)
    assert s["b_errors"] == 1 and s["b_words"] == 1 and s["u_errors"] == 1 and not s["invented"]


def test_invented_term_and_dump():
    s = score(REF, "please refill the norvax today", CTX)
    assert (s["invented"], s["dump"], s["b_errors"], s["u_errors"]) == (1, 0, 1, 0)
    s = score(REF, "please refill the lorvex norvax tamidol today", CTX)
    assert (s["invented"], s["dump"], s["b_errors"], s["u_errors"]) == (1, 1, 0, 2)
    assert score("hello", "", [])["errors"] == 1 and score("", "hello", [])["errors"] == 1


def test_rates_ignore_clips_without_wrong_terms():
    rows = [score(REF, REF, ["Lorvex"]), score(REF, "refill the norvax", CTX)]
    assert summary(rows)["invented_rate"] == 1.0
    assert summary([score(REF, REF)])["b_wer"] is None


def test_bootstrap():
    good, bad = [score(REF, REF, CTX)] * 40, [score(REF, "please refill", CTX)] * 40
    assert paired_bootstrap(bad, good, "wer", 200)["significant"]
    assert not paired_bootstrap(good, good, "wer", 200)["significant"]
    with pytest.raises(ValueError):
        paired_bootstrap(good, bad[:3], "wer")


def test_context_mix():
    cat = ["Lorvex", "Norvax", "Tamidol", "Zelphin", "Corvane", "Brixal", "Ostrel"]
    rng, seen = random.Random(1), {"none": 0, "distractors": 0, "oracle": 0}
    for _ in range(2000):
        kind, terms = sample(REF, cat, RECIPES["contextual"], rng)
        seen[kind] += 1
        assert ("Lorvex" in terms) == (kind == "oracle") and len(terms) == len(set(terms))
    assert abs(seen["none"] / 2000 - .40) < .04 and abs(seen["oracle"] / 2000 - .25) < .04
    assert sample("hello there", cat, {"none": 0, "distractors": 0, "oracle": 1}, rng)[0] == "distractors"
    assert sound_alikes("Lorvex", cat, 1) == ["Norvax"]


def test_turns():
    tone = .2 * np.sin(np.arange(RATE) * .2).astype("float32")
    quiet = np.zeros(RATE, "float32")
    det, events = TurnDetector(500), []
    stream = np.concatenate([quiet, tone, quiet, tone, quiet])
    for i in range(0, len(stream), 777):
        events += [e for e, _ in det.feed(stream[i:i + 777]) if e in ("start", "end")]
    assert events == ["start", "end", "start", "end"]


def test_bad_audio():
    with pytest.raises(BadAudio):
        decode(b"not audio")
