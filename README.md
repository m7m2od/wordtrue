# Wordtrue

[![Tests](https://github.com/m7m2od/wordtrue/actions/workflows/test.yml/badge.svg)](https://github.com/m7m2od/wordtrue/actions/workflows/test.yml)

Turn an open speech model into your own voice API: collect calls, benchmark, train, deploy, repeat.
It runs on your own computer, and your audio stays there unless you add an outside service.

![Benchmark screen: three models compared, with the range of each change](wordtrue/static/shots/benchmark.jpg)

It was called Rawi before; old data and old keys still work.
Wordtrue is an original project. It was inspired by the workflow and published research of [Blynt](https://blynt.ai), and is not connected to them.

## Start

You need [uv](https://docs.astral.sh/uv/). Training and the numbers below were tested on a Mac with Apple silicon.

1. Get the code and the two open models (1.6 GB and 9 MB):

       git clone https://github.com/m7m2od/wordtrue && cd wordtrue
       uv sync
       uv run hf download Qwen/Qwen3-ASR-0.6B-hf --local-dir models/base
       uv run hf download pipecat-ai/smart-turn-v3 smart-turn-v3.2-cpu.onnx --local-dir models/turn

2. Run `uv run python -m wordtrue.server` and open http://127.0.0.1:8420 (the dashboard is at `/app/`)
3. Press "Record demo calls" (macOS only), or import your own audio.

Tests: `uv run pytest`. All data is in `data/`.

## Let other people use it

By default Wordtrue answers only on this computer and nobody signs in. Add the first admin on the Team page, or with the settings below, and sign-in starts. Then put Wordtrue behind a server that gives HTTPS (Caddy, nginx). Wordtrue does not start open to other computers while sign-in is off.

| Setting | Meaning |
|---|---|
| `WORDTRUE_EMAIL`, `WORDTRUE_PASSWORD` | Makes the first admin at the first start. The password needs 12 characters or more. Later changes happen in the dashboard. Without `WORDTRUE_EMAIL`, sign in as `admin`. |
| `WORDTRUE_ALERT_URL` | Where alerts go, as JSON `{"text": "..."}`. A Slack incoming webhook works. |
| `WORDTRUE_KEEP_DAYS` | Days to keep the usage history. Default 90. It holds no audio and no transcripts |
| `WORDTRUE_OIDC_ISSUER`, `WORDTRUE_OIDC_CLIENT_ID`, `WORDTRUE_OIDC_CLIENT_SECRET` | Company sign-in. Give your provider the return address `https://<your host>/api/sso/callback` |
| `WORDTRUE_OIDC_TRUST_EMAIL` | Set to `1` only if your company controls the provider and it does not send `email_verified` (Microsoft Entra often does not) |
| `WORDTRUE_HOSTS` | The names people use to reach it, with commas: `voice.example.com` |
| `WORDTRUE_HOST`, `WORDTRUE_PORT` | Where to listen. Default `127.0.0.1` and `8420` |
| `WORDTRUE_MAX_LIVE` | Live connections at one time, and file requests at one time. Default 16 |
| `WORDTRUE_TOGETHER` | Most live calls the model reads at once. Default 8. With 1, the same audio always gives the same text, but a busy server is slower |
| `WORDTRUE_DATA` | Data folder |
| `FORWARDED_ALLOW_IPS` | Address of your HTTPS server, if it is on another computer. Needed for secure cookies |

Your HTTPS server must pass on the `Host` header and WebSockets. Check `/healthz` to see if Wordtrue is up. If something is deployed, wait for `model_loaded` before you send calls.

    docker build -t wordtrue .
    docker run -p 127.0.0.1:8420:8420 -e WORDTRUE_EMAIL -e WORDTRUE_PASSWORD -e WORDTRUE_HOSTS=voice.example.com -v wordtrue-data:/app/data -v ./models:/app/models wordtrue

Docker on a Mac cannot use the Apple GPU, so run Wordtrue directly there.

Roles: a viewer reads, an editor changes data and trains, an admin also controls deployments, keys, people and deletion. An admin adds each person first, also with company sign-in, and gives them a link to choose a password.
Locked out? On the server, run `uv run python -m wordtrue.auth you@example.com` to get a new link.

Alerts: each minute Wordtrue looks at the last 10 minutes of each deployment, and needs at least 5 calls. You set the limits on the Settings tab.

The first start after an update from an older version changes the database. Wordtrue first saves a copy as `data/wordtrue-before-v2.db`.

Backup: `uv run python -m wordtrue.backup save wordtrue-backup.zip`. To restore, stop Wordtrue, move the old `data/` folder away, then run `uv run python -m wordtrue.backup restore wordtrue-backup.zip`. It checks that nothing is missing.

## Limits

- One computer, one training or benchmark at a time. Run one Wordtrue process per data folder.
- Clips are at most 60 seconds, and one upload is at most 25 MB.
- The demo uses the voices in macOS. Read Apple's terms before you use that audio, or a model trained on it, in a product.

## Benchmark

Each run has 480 training calls and 160 test calls. The test calls use other voices and sentences than training, and some names never used in training.
All models got the same term list. Lower is better. The two runs have different test sentences.

| Model | Words wrong | Listed terms wrong | Clips with an invented term |
|---|---|---|---|
| **Run 1**, 25 December 2026 | | | |
| Qwen3-ASR 0.6B | 9.1% | 23.2% | 15.6% |
| Standard training | 9.8% | 24.8% | 5.0% * |
| Contextual training | 8.0% | 19.2% | 4.4% * |
| **Run 2**, 28 December 2026 | | | |
| Qwen3-ASR 0.6B | 8.5% | 21.3% | 11.2% |
| Standard training | 9.7% | 43.5% * | 3.1% * |
| Contextual training | 6.4% * | 23.1% | 6.9% |

\* The change from Qwen3-ASR is larger than chance (paired bootstrap, 95%).

What this shows:

- Both ways of training gave fewer invented terms in both runs. For contextual training, the drop in run 2 can still be chance.
- Standard training made listed terms much worse in run 2. Contextual training did not.
- Results change from run to run. The two trained models were not tested against each other.
- The speech is computer-made and the test is small, so expect other numbers on real calls.
- An earlier round with only 28 training names made listed terms worse (17.9% to 38.5%): use a long, varied term list.

Every test sentence, term list and model answer is in [`benchmarks/results`](benchmarks/results). To run it yourself (macOS, about 7 minutes on an M5 Max):

    uv run python benchmarks/run.py my-results.json

Small differences are normal. The scores are defined in [`wordtrue/metrics.py`](wordtrue/metrics.py): "listed terms wrong" is B-WER from [Le et al. 2021](https://arxiv.org/abs/2104.02194), with one change that the file explains.

## Many calls at once

Measured on one Apple M5 Max with short calls (about 2.4 s each) sent as files: 48 in the first row, 144 in each other row:

| Callers at once | Calls a second | Half answered within | 19 of 20 within |
|---|---|---|---|
| 1 | 7.7 | 132 ms | 169 ms |
| 4 | 12.0 | 326 ms | 365 ms |
| 8 | 15.9 | 500 ms | 559 ms |
| 16 | 20.3 | 786 ms | 840 ms |

Calls that wait are read together. About 1 in 10 texts then differs a little from the text the same call gets alone, mostly on words the model is unsure about.
On 256 test calls the share of wrong words stayed the same: 7.8% alone, 7.7 to 8.1% together.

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

`wordtrue/sdk.py` has the Python client. For an agent: `claude mcp add wordtrue -- uv --directory <this folder> run python -m wordtrue.mcp_server`

## Open parts used

Qwen3-ASR 0.6B (Apache 2.0), Smart Turn v3.2 (BSD-2), Transformers, PEFT, PyTorch, FastAPI, and the fonts Hanken Grotesk and Readex Pro (OFL 1.1). The papers are on the "How it works" page.

## Help and licence

Bug reports and pull requests are welcome. Run `uv run pytest` first. For a change to training or scoring, add a results file from `benchmarks/run.py`.

[Apache 2.0](LICENSE). The two models are separate downloads with their own licences.
