# Wordtrue

Turn an open speech model into your own voice API: collect calls, benchmark, train, deploy, repeat.
It was called Rawi before; old data and old keys still work.
Wordtrue is an original project. It was inspired by the workflow and published research of [Blynt](https://blynt.ai), and is not connected to them.

## Start

1. Get the two open models (1.6 GB and 9 MB):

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

Qwen3-ASR 0.6B (Apache 2.0), Smart Turn v3.2 (BSD-2), Transformers, PEFT, PyTorch, FastAPI. The papers are on the "How it works" page.
