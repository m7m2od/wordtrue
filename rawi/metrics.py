"""Scores for speech recognition with a list of expected terms.

B-WER / U-WER follow Le et al. 2021 (arXiv 2104.02194), with one change: a term counts as
expected only if it was really said in the clip. Inserted words always count in U-WER.
"""
import random
import re
import unicodedata

STOP = set("a an the is are am was be to of for in on at and or i we you he she it my your our me us "
           "do does did can could would will please um uh so just that this with have has had there".split())


def words(text):
    text = unicodedata.normalize("NFKC", text or "").lower().replace("’", "'")
    return re.findall(r"[^\W_]+(?:'[^\W_]+)*", text)


def align(ref, hyp):
    """Levenshtein alignment: list of (ref index or None, hyp index or None)."""
    n, m = len(ref), len(hyp)
    d = [[i + j if not i or not j else 0 for j in range(m + 1)] for i in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            d[i][j] = min(d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]), d[i - 1][j] + 1, d[i][j - 1] + 1)
    out, i, j = [], n, m
    while i or j:
        if i and j and d[i][j] == d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            i, j = i - 1, j - 1
            out.append((i, j))
        elif i and d[i][j] == d[i - 1][j] + 1:
            i -= 1
            out.append((i, None))
        else:
            j -= 1
            out.append((None, j))
    return out[::-1]


def find(phrase, text):
    """Start positions of the word list `phrase` in the word list `text`."""
    n = len(phrase)
    return [i for i in range(len(text) - n + 1) if text[i:i + n] == phrase] if n else []


def score(reference, hypothesis, context=()):
    """Error counts for one clip. Counts are summed later, so long clips weigh more."""
    ref, hyp = words(reference), words(hypothesis)
    terms = [t for t in map(words, context) if t]
    said = [t for t in terms if find(t, ref)]
    distractors = [t for t in terms if t not in said]
    expected = {i + k for t in said for i in find(t, ref) for k in range(len(t))}

    pairs = align(ref, hyp)
    wrong = [(r, h) for r, h in pairs if r is None or h is None or ref[r] != hyp[h]]
    b_err = sum(r in expected for r, _ in wrong)
    # A distractor counts as invented when all of it, or one distinctive word of it, was written but not said.
    invented = [t for t in distractors
                if find(t, hyp) or any(len(w) > 3 and w in hyp and w not in ref for w in t)]
    first = [hyp.index(next(w for w in t if w in hyp)) for t in invented]
    content = lambda ws: [w for w in ws if w not in STOP]
    return {
        "ref_words": len(ref), "errors": len(wrong),
        "b_words": len(expected), "b_errors": b_err,
        "u_words": len(ref) - len(expected), "u_errors": len(wrong) - b_err,
        "has_distractor": int(bool(distractors)), "invented": int(bool(invented)),
        "invented_terms": [" ".join(t) for t in invented],
        "dump": int(len(invented) > 1 and first == sorted(first)),
        "intact": int(content(ref) == content(hyp)),
        # For the dashboard: each step is [status, reference word, written word].
        "diff": [["ok" if r is not None and h is not None and ref[r] == hyp[h] else
                  "ins" if r is None else "del" if h is None else "sub",
                  ref[r] if r is not None else None, hyp[h] if h is not None else None,
                  int(r in expected)] for r, h in pairs],
    }


RATES = {"wer": ("errors", "ref_words"), "b_wer": ("b_errors", "b_words"), "u_wer": ("u_errors", "u_words"),
         "invented_rate": ("invented", "has_distractor")}


def rate(rows, name):
    if name == "intact":
        return sum(r["intact"] for r in rows) / len(rows) if rows else None
    top, bottom = RATES[name]
    if name == "invented_rate":
        rows = [r for r in rows if r["has_distractor"]]
    total = sum(r[bottom] for r in rows)
    return sum(r[top] for r in rows) / total if total else None


def summary(rows):
    return {**{k: rate(rows, k) for k in (*RATES, "intact")}, "dumps": sum(r["dump"] for r in rows), "clips": len(rows)}


def paired_bootstrap(a, b, name, rounds=2000, seed=0):
    """95% interval of rate(b) - rate(a), resampling the same clips on both sides."""
    if len(a) != len(b):
        raise ValueError("both sides need the same clips")
    rng, n, diffs = random.Random(seed), len(a), []
    for _ in range(rounds if n else 0):
        pick = [rng.randrange(n) for _ in range(n)]
        x, y = rate([a[i] for i in pick], name), rate([b[i] for i in pick], name)
        if x is not None and y is not None:
            diffs.append(y - x)
    if not diffs:
        return None
    diffs.sort()
    low, high = diffs[int(.025 * len(diffs))], diffs[min(len(diffs) - 1, int(.975 * len(diffs)))]
    return {"low": low, "high": high, "significant": low > 0 or high < 0}
