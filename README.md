<div align="center">

# Wordtrue

**Speech recognition trained on the names your callers say.**
Collect calls, train an open model, test it, and serve it from your own computer.

[![Tests](https://github.com/m7m2od/wordtrue/actions/workflows/test.yml/badge.svg)](https://github.com/m7m2od/wordtrue/actions/workflows/test.yml)
[![Apache 2.0 license](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![Python 3.12 or newer](https://img.shields.io/badge/python-%3E%3D3.12-brightgreen.svg)](pyproject.toml)

</div>

![One recording read by two models. The open model writes Lorvizol, the trained model writes Fulnodine.](wordtrue/static/shots/compare.jpg)

A list of expected names helps a speech model. But when the model is unsure, it can write a name from the list that nobody said. The name is real, so nobody notices.

| One test call | What was written |
|---|---|
| **The caller said** | I think I took too much **Fulnodine** last night |
| Open model | I think I took too much **Lorvizol** last night |
| Standard training | I think I took too much **Fulnatin** last night |
| Contextual training | I think I took too much **Fulnodine** last night |

*All three models got the same list of names. We chose this call because the open model got it wrong. [All results](#measured-results) are below. The voice is computer-made and the medicines are invented.*

## Quick start

You need [uv](https://docs.astral.sh/uv/) and about 4 GB of free space. Tested on a Mac with Apple silicon.

```sh
git clone https://github.com/m7m2od/wordtrue && cd wordtrue
uv sync
uv run hf download Qwen/Qwen3-ASR-0.6B-hf --local-dir models/base
uv run hf download pipecat-ai/smart-turn-v3 smart-turn-v3.2-cpu.onnx --local-dir models/turn
uv run python -m wordtrue.server
```

Open http://127.0.0.1:8420/app/. Press **Record demo calls** (macOS only), or import your own audio.

## Why Wordtrue

- **It learns when not to trust the list.** Contextual training mixes three kinds of example: no list, a list with only wrong names, and a list with the right name in it. The right answer is always what was really said.
- **You see if a change is real.** Each benchmark compares models on the same calls and shows a 95% range, so you can tell a better model from luck.
- **Training is quick.** 480 short clips took about one minute on an M5 Max. The result is a small file that you can download, move or delete.
- **It is yours.** The model, the calls and the server stay on your hardware.

## What is inside

![Benchmark screen: a table with three models, and a chart with the range of each change](wordtrue/static/shots/benchmark.jpg)

- **Data:** import audio, get draft transcripts, and correct the least certain ones first.
- **Benchmarks:** wrong words, wrong names and invented names for each model, down to each clip. You can add an outside service that has an OpenAI-style address.
- **Training:** standard or contextual, with a live chart.
- **Deployments:** an address for each model, for files and live audio. You can change the model and keep the address.
- **Operation:** usage, alerts, app keys with limits, roles, company sign-in, an activity log and backup.

<details>
<summary>More screens</summary>

![Data screen: a list of clips and a panel to correct one transcript](wordtrue/static/shots/review.jpg)
![Training screen: a list of runs and the training error going down](wordtrue/static/shots/training.jpg)
![Deployment screen: calls, failures and answer times](wordtrue/static/shots/usage.jpg)

</details>

## Connect your app

| From | How |
|---|---|
| **Any language** | `POST /v1/<deployment>/transcribe` for a file, or a WebSocket for live audio. See [docs/API.md](docs/API.md) |
| **Python** | The client in [`wordtrue/sdk.py`](wordtrue/sdk.py) |
| **Claude Code** | `claude mcp add wordtrue -- uv --directory /path/to/wordtrue run python -m wordtrue.mcp_server` |
| **Other MCP clients** | Start `uv --directory /path/to/wordtrue run python -m wordtrue.mcp_server` |

```python
from wordtrue.sdk import Wordtrue

w = Wordtrue()
job = w.train("front-desk-v1", dataset_id="ds_...")
model = w.wait(job)["model_id"]
line = w.deploy("front desk", model)
print(w.transcribe(line["id"], line["key"], "call.wav", terms=["Fulnodine"])["text"])
```

## Measured results

Two runs, each with 160 test calls. The voices and sentences were not used in training. All models got the same lists. Lower is better.

| Model | Invented a listed name | Listed names wrong | Words wrong |
|---|---|---|---|
| Open model (Qwen3-ASR 0.6B) | 15.6% / 11.2% | 23.2% / 21.3% | 9.1% / 8.5% |
| Standard training | **5.0%** / **3.1%** | 24.8% / 43.5% (worse) | 9.8% / 9.7% |
| Contextual training | **4.4%** / 6.9% | 19.2% / 23.1% | 8.0% / **6.4%** |

*Each cell is run 1 / run 2. Bold: better than the open model by more than chance. "Worse": worse by more than chance.*

Both ways of training gave fewer invented names in both runs, but for contextual training the drop in run 2 can be luck. Standard training made listed names much worse in run 2. The speech is computer-made and the test is small, so measure on your own calls before you decide.

**Speed:** one M5 Max answered 16 callers at once, 19 of 20 calls within 0.84 seconds.

Method, limits, a script to repeat it, and every model answer: [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

## Privacy and security

| Subject | What Wordtrue does |
|---|---|
| **Audio you import** | Stays in `data/` on your computer |
| **Calls from your apps** | Not saved, unless the app asks for it with `keep_audio` and the deployment has a dataset |
| **Usage history** | Times, counts and error messages. No audio and no transcripts |
| **Outside connections** | Only the ones you set up: an outside service in a benchmark, alerts, or company sign-in |
| **Access** | Answers only on your computer until you turn on sign-in |

No outside security firm has checked Wordtrue. To open it to other people, read [docs/SELF-HOSTING.md](docs/SELF-HOSTING.md).

## Limits

- One computer, and one training or benchmark at a time.
- A clip is at most 60 seconds, and an upload at most 25 MB.
- Training is tested in English only.
- The demo uses the voices in macOS. Read Apple's terms before you use that audio, or a model trained on it, in a product.

## Contributing and license

Bug reports and pull requests are welcome. Run `uv run pytest` first. If you change training or scoring, add a results file from `benchmarks/run.py`.

Wordtrue is under [Apache 2.0](LICENSE). It is built on [Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR) (Apache 2.0) and [Smart Turn](https://github.com/pipecat-ai/smart-turn) (BSD-2), which you download separately, and includes the fonts Hanken Grotesk and Readex Pro (OFL 1.1).
