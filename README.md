# Rawi

Turn an open speech model into your own voice API: collect calls, benchmark, train, deploy, repeat.
Rawi is an original project. It was inspired by the workflow and published research of [Blynt](https://blynt.ai), and is not connected to them.

## Start

1. Get the two open models (1.6 GB and 9 MB):

       uv sync
       uv run hf download Qwen/Qwen3-ASR-0.6B-hf --local-dir models/base
       uv run hf download pipecat-ai/smart-turn-v3 smart-turn-v3.2-cpu.onnx --local-dir models/turn

2. Run `uv run python -m rawi.server` and open http://127.0.0.1:8420
3. Press "Record demo calls" (macOS only), or import your own audio.

Tests: `uv run pytest`. Data is in `data/`. Rawi listens on this computer only: the dashboard has no sign-in.

## What we measured

160 test calls with other voices and sentences than training, and some names never used in training. All models got the same term list.

| Model | Words wrong | Listed terms wrong | Clips with an invented term |
|---|---|---|---|
| Qwen3-ASR 0.6B | 9.1% | 23.2% | 15.6% |
| Standard training | 9.8% | 24.8% | 5.0% |
| Contextual training | 8.0% | 19.2% | 4.4% |

Only the drop in invented terms, for both trained models, is larger than chance (paired bootstrap, 95%).
The two trained models were not tested against each other. The speech is computer-made, so expect other numbers on real calls.
A first round with 28 training names made listed terms worse (17.9% to 38.5%): use a long, varied term list.

## Live audio

Connect to `ws://127.0.0.1:8420/v1/<deployment>/stream` with `Authorization: Bearer <key>`.

| You send | Meaning |
|---|---|
| `{"type":"session.start","turns":"auto","terms":[],"keep_audio":false}` | First message. `turns` is `auto` or `manual`. |
| binary frames | 16 kHz mono int16 audio |
| `{"type":"turn.start","terms":[]}`, `{"type":"turn.end"}` | Manual turns. `turn.end` also works in auto. |
| `{"type":"keepalive"}` | Send at least one message every 60 seconds |

You get `session.ready`, `turn.started`, `turn.partial`, `turn.final` and `error`. In `turn.final`, `reason` is `complete`, `silence`, `client` or `too_long`.

## Python and coding agents

`rawi/sdk.py` has the Python client. For an agent: `claude mcp add rawi -- uv --directory <this folder> run python -m rawi.mcp_server`

## Open parts used

Qwen3-ASR 0.6B (Apache 2.0), Smart Turn v3.2 (BSD-2), Transformers, PEFT, PyTorch, FastAPI. The papers are on the "How it works" page.
