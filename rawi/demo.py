"""Demo data: an invented pharmacy phone line, spoken by the voices built into macOS.

Medicine names are made up. The test split uses other voices, other sentences and some
names that never appear in training, so a good score cannot come from memory alone.
"""
import random
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from . import db
from .audio import RATE, decode, degrade, peaks
from .contexts import said_terms, sound_alikes

def make_names(count, avoid, seed=11):
    """Invented names. Training needs many: with only 28, the model learned them by heart and stopped reading the list."""
    rng, names = random.Random(seed), set()
    while len(names) < count:
        name = "".join(rng.choice(p.split()) for p in (
            "Lor Nor Tam Zel Sel Cor Bri Pri Os As Mir Dex Vex Cal Fen Ven Rub Hal Al Quen Pul Ful Gar Jan Pel Dro Sty Mel Tor Bex",
            "va mi phi fra ba xa tre ra to li no ri bi vi zi mo do le ga su",
            "vex vax dol zol lin ril stat mar pra xin tide mab nol cet dine pam sone trix"))
        if name not in avoid:
            names.add(name)
    return sorted(names)


UNSEEN_TERMS = "Zorvane Sorbane Teviral Deviral Glycoren Lycorin Ambrelo Umbrello Nexamil Mexanil Orvexa Corvexa".split()
TRAIN_TERMS = make_names(240, UNSEEN_TERMS)
TRAIN_LINES = """I need a refill of {a} please|Can you tell me if {a} is in stock|My doctor changed me from {a} to {b}
I ran out of {a} yesterday|Is it safe to take {a} with {b}|The label on my {a} is wrong
Please cancel my order for {a}|How much does {a} cost without insurance|I would like to pick up {a} this evening
Do you deliver {a} to my street|I forgot to take my {a} this morning|My daughter was given {a} for her cough""".replace("\n", "|").split("|")
TEST_LINES = """Could you check whether my {a} is ready|I was told to stop {a} and start {b}|Does {a} make people sleepy
The hospital sent a prescription for {a}|I think I took too much {a} last night|My order had {a} but I asked for {b}""".replace("\n", "|").split("|")
PLAIN = """What time do you close tonight|Can I speak to the pharmacist please|I will call back tomorrow morning
Yes that is the right address|No thank you that is everything|My phone number has changed
I am still waiting for my order|Can you say that again more slowly""".replace("\n", "|").split("|")
TEST_PLAIN = """Are you open on the weekend|Please send it to my home instead|I do not remember the name of it
Hold on let me find the box|Yes I would like that|Is there parking near the shop""".replace("\n", "|").split("|")
TRAIN_VOICES = ["Samantha", "Daniel", "Karen", "Rishi", "Fred", "Kathy"]
TEST_VOICES = ["Moira", "Tessa", "Aman", "Ralph"]


def speak(text, voice, speed):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "a.wav"
        subprocess.run(["say", "-v", voice, "-r", str(speed), "-o", str(out), f"--data-format=LEI16@{RATE}", text],
                       check=True, timeout=60, capture_output=True)
        return decode(str(out))


def save_clip(dataset_id, x, **fields):
    clip_id = db.new_id("clip")
    sf.write(db.audio_path(clip_id), x, RATE, subtype="PCM_16")
    db.insert("clips", id=clip_id, dataset_id=dataset_id, seconds=len(x) / RATE, peaks=peaks(x), created=time.time(), **fields)
    return clip_id


def test_context(text, catalogue, rng):
    """A list as an app would send it: wrong terms on every clip, the right one on most."""
    said = said_terms(text, catalogue)
    wrong = [t for t in catalogue if t not in said]
    hard = [sound_alikes(t, wrong, 1)[0] for t in said]
    terms = list(dict.fromkeys(hard + rng.sample(wrong, 6))) + (said if rng.random() < .75 else [])
    rng.shuffle(terms)
    return terms


def build(train=240, test=96, inbox=24, on_step=lambda **_: None, cancelled=lambda: False, seed=7):
    rng, nrng = random.Random(seed), np.random.default_rng(seed)
    installed = subprocess.run(["say", "-v", "?"], check=True, capture_output=True, text=True).stdout
    have = lambda names: [v for v in names if any(line.startswith(v + " ") for line in installed.splitlines())]
    voices = {"train": have(TRAIN_VOICES), "test": have(TEST_VOICES)}
    if not all(voices.values()):
        raise RuntimeError("The macOS voices for the demo are missing. Add them in System Settings, Accessibility, Spoken Content.")
    everything = TRAIN_TERMS + UNSEEN_TERMS
    dataset_id = db.new_id("ds")
    db.insert("datasets", id=dataset_id, name=f"pharmacy-calls-{dataset_id[-4:]}", language="English",
              catalogue=TRAIN_TERMS, created=time.time())
    plan = ["train"] * train + ["test"] * test + ["inbox"] * inbox
    for i, part in enumerate(plan):
        if cancelled():
            return None
        held_out = part != "train"
        if rng.random() < .22:
            text = rng.choice(TEST_PLAIN if held_out else PLAIN)
        else:
            # Half of the test clips use names the training never saw.
            pool = rng.choice([TRAIN_TERMS, UNSEEN_TERMS]) if held_out else TRAIN_TERMS
            a, b = rng.sample(pool, 2)
            text = rng.choice(TEST_LINES if held_out else TRAIN_LINES).format(a=a, b=b)
        voice = rng.choice(voices["test" if held_out else "train"])
        condition = rng.choice(["clean", "noisy", "phone"])
        x = degrade(speak(text, voice, rng.randint(150, 205)), condition, nrng)
        known = part != "inbox"
        save_clip(dataset_id, x, split="test" if part == "test" else "train", condition=condition,
                  source="demo", speaker=voice, transcript=text if known else None, reviewed=int(known),
                  context=test_context(text, everything, rng) if part == "test" else [])
        on_step(step=i + 1, total=len(plan))
    return dataset_id
