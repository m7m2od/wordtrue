"""Contextual training: decide which term list the model sees with each training clip."""
import difflib
import re

from .metrics import find, words

RECIPES = {
    # Shares of clips that get: no list, only wrong terms, right + wrong terms.
    "contextual": {"none": .40, "distractors": .35, "oracle": .25},
    "standard": {"none": 1.0, "distractors": 0.0, "oracle": 0.0},
}


def sound_key(term):
    """Rough English sound form, so that 'Zyrtec' and 'Xartek' come out close."""
    s = "".join(words(term))
    for a, b in (("ph", "f"), ("ck", "k"), ("x", "z"), ("c", "k"), ("q", "k"), ("y", "i"), ("v", "f"), ("z", "s")):
        s = s.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", s)


def sound_alikes(term, catalogue, n=3):
    key = sound_key(term)
    others = [t for t in catalogue if words(t) != words(term)]
    return sorted(others, key=lambda t: -difflib.SequenceMatcher(None, key, sound_key(t)).ratio())[:n]


def said_terms(transcript, catalogue):
    ref = words(transcript)
    return [t for t in catalogue if find(words(t), ref)]


def sample(transcript, catalogue, mix, rng, size=(3, 10)):
    """Return (kind, terms) for one training clip."""
    said = said_terms(transcript, catalogue)
    kind = rng.choices(list(mix), weights=list(mix.values()))[0]
    if kind == "oracle" and not said:
        kind = "distractors"
    wrong = [t for t in catalogue if t not in said]
    if kind == "none" or not wrong:
        return "none", []
    count = rng.randint(*size)
    # Half of the wrong terms sound like a term that was said: these are the hard cases.
    hard = [a for t in said for a in sound_alikes(t, wrong)]
    rng.shuffle(hard)
    chosen = list(dict.fromkeys(hard[:count // 2]))
    rest = [t for t in wrong if t not in chosen]
    chosen += rng.sample(rest, min(count - len(chosen), len(rest)))
    if kind == "oracle":
        chosen += said
    rng.shuffle(chosen)
    return kind, chosen
