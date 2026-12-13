# SR KING Instagram Comment-to-DM Engine (v10)

Self-hosted Instagram Reel Comment-to-DM and Follow-to-Unlock automation engine built on 100% Python 3.11 standard library and SQLite (WAL mode). Zero external `pip` dependencies.

## Architecture

- `server.py` - HTTP server, bounded `ThreadPoolExecutor` webhook queue, proxy-aware PIN rate limiter, security headers, graceful `SIGTERM`/`SIGINT` shutdown.
- `config.py` - Environment defaults, allowlists (`graph.facebook.com` / `graph.instagram.com`), URL validation, and log secret redaction.
- `db.py` - Thread-safe WAL-mode SQLite layer, automatic v1-v10 schema migrations, settings cache, per-rule analytics, and 30-day stale record pruning.
- `meta_api.py` - Meta Graph API client with Bearer authentication, exponential backoff retries on `429`/`5xx`, Unified Login OAuth, Trial + Public Reel pair grouping, HMAC-SHA256 verification, and live diagnostics.
- `engine.py` - Keyword matching (word-boundary, Hindi/Unicode, wildcard `*`), `{username}` templating, pipe-separated randomized public replies, Follow-Gate verification state machine.
- `ui.py` - Responsive Operate-mode admin dashboard, Meta compliance pages (`/privacy`, `/terms`, `/data-deletion`), OAuth callback, and SVG icon/manifest.

## Meta App Dashboard URLs

Configure these URLs for `https://ig.srkings.in`:

- Valid OAuth Redirect URI: `https://ig.srkings.in/auth/callback`
- Webhook Callback URL: `https://ig.srkings.in/webhook` (fields: `comments`, `messages`, `messaging_postbacks`)
- Privacy Policy URL: `https://ig.srkings.in/privacy`
- Terms of Service URL: `https://ig.srkings.in/terms`
- Data Deletion URL: `https://ig.srkings.in/data-deletion`
- Deauthorize Callback URL: `https://ig.srkings.in/auth/deauthorize`

## Run Locally / Docker

```bash
# Local (Python 3.11+)
python3 server.py

# Run test suite
python3 -m unittest discover -s tests -v

# Docker
docker build -t srking-igdm:v10 .
docker run -p 8080:8080 -v igdm_data:/data --env-file igdm_env.txt srking-igdm:v10
```
