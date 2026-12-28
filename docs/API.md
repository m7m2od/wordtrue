# API

Make a deployment in the dashboard. It gives you an address and a key.

## One file

    curl http://127.0.0.1:8420/v1/<deployment>/transcribe \
      -H "Authorization: Bearer <key>" \
      -F audio=@call.wav \
      -F 'terms=["Fulnodine", "Lorvizol"]'

`terms` is optional. The answer is JSON with `text`, `confidence`, `seconds` and `took_ms`.

## Live audio

Connect to `ws://127.0.0.1:8420/v1/<deployment>/stream` with `Authorization: Bearer <key>`.

| You send | Meaning |
|---|---|
| `{"type":"session.start","turns":"auto","terms":[],"keep_audio":false}` | First message. `turns` is `auto` or `manual`. |
| binary frames | 16 kHz mono int16 audio |
| `{"type":"turn.start","terms":[]}`, `{"type":"turn.end"}` | Manual turns. `turn.end` also works in auto. |
| `{"type":"keepalive"}` | Send at least one message every 60 seconds |

You get `session.ready`, `turn.started`, `turn.partial`, `turn.final` and `error`. In `turn.final`, `reason` is `complete`, `silence`, `client` or `too_long`.
