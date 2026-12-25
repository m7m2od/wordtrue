# Rawi

Turn an open speech model into your own voice API: collect calls, benchmark, train, deploy, repeat.
Rawi is an original project. It was inspired by the workflow and published research of [Blynt](https://blynt.ai), and is not connected to them.

## Start

1. Get the two open models (1.6 GB and 9 MB):

       uv sync
       uv run hf download Qwen/Qwen3-ASR-0.6B-hf --local-dir models/base
       uv run hf download pipecat-ai/smart-turn-v3 smart-turn-v3.2-cpu.onnx --local-dir models/turn

2. Run `uv run python -m rawi.server` and open http://127.0.0.1:8420 (the dashboard is at `/app/`)
3. Press "Record demo calls" (macOS only), or import your own audio.

Tests: `uv run pytest`. All data is in `data/`.

## Let other people use it

By default Rawi answers only on this computer and needs no password. To open it, set these and put it behind a server that gives HTTPS (Caddy, nginx). Rawi does not start open without a password.

| Setting | Meaning |
|---|---|
| `RAWI_PASSWORD` | One shared dashboard password, 12 characters or more. A change signs everybody out. |
| `RAWI_HOSTS` | The names people use to reach it, with commas: `voice.example.com` |
| `RAWI_HOST`, `RAWI_PORT` | Where to listen. Default `127.0.0.1` and `8420` |
| `RAWI_MAX_LIVE` | Live connections at one time, and file requests at one time. Default 16 |
| `RAWI_DATA` | Data folder |
| `FORWARDED_ALLOW_IPS` | Address of your HTTPS server, if it is on another computer. Needed for secure cookies |

Your HTTPS server must pass on the `Host` header and WebSockets. Check `/healthz` to see if Rawi is up.

    docker build -t rawi .
    docker run -p 127.0.0.1:8420:8420 -e RAWI_PASSWORD -e RAWI_HOSTS=voice.example.com -v rawi-data:/app/data -v ./models:/app/models rawi

Docker on a Mac cannot use the Apple GPU, so run Rawi directly there.

Backup: `uv run python -m rawi.backup rawi-backup.zip`. To restore, stop Rawi and unzip the file into an empty `data/` folder.

## Limits

- One computer, one shared password, one training or benchmark at a time. Run one Rawi process per data folder.
- Clips are at most 60 seconds, and one upload is at most 25 MB.
- The demo uses the voices in macOS. Read Apple's terms before you use that audio, or a model trained on it, in a product.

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
