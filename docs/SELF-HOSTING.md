# Run Wordtrue for a team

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
