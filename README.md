# MIRROR OS

A terminal-style smart mirror dashboard: fullscreen clock, weather, Google Calendar agenda, smart-ranked Gmail inbox, and OANDA market candlesticks — served by a small Flask backend and launched as a native fullscreen app via Electron.

## What's inside

- **`static/`** — the dashboard UI (clock, Open-Meteo weather, calendar agenda with next-event highlight, importance-scored inbox, market charts)
- **`gcal_events.py`** — Flask backend: `/calendar`, `/mail` (importance-scored, thread-deduped), `/markets` (60s cache)
- **`mirror_app.js`** — Electron launcher that opens the dashboard fullscreen and retries until Flask is up

## Setup

1. Clone the repo and install dependencies:

   ```sh
   git clone https://github.com/Tosin-A/magic-mirror.git
   cd magic-mirror
   pip3 install flask requests google-api-python-client google-auth-oauthlib
   npm install
   ```

2. Add Google OAuth credentials as `credentials.json` (Calendar + Gmail read-only scopes). The first run opens a browser to authorize and saves `token.json`.

3. Create a `.env` with your OANDA keys (git-ignored):

   ```sh
   cat > .env <<'EOF'
   OANDA_API_TOKEN=your-token
   OANDA_ACCOUNT_ID=your-account-id
   EOF
   ```

## Run

```sh
python3 gcal_events.py   # start the backend
npm run mirror           # launch the fullscreen app (Esc or Cmd+Q to quit)
```

Or open `http://127.0.0.1:5000/static/index.html` in a browser.

---

Vendored [MagicMirror²](https://github.com/MagicMirrorOrg/MagicMirror) scaffolding (`css/`, `js/`, `defaultmodules/`, `serveronly/`, `translations/`) is included under its [MIT license](LICENSE.md).
