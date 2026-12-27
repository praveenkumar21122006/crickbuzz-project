# Krikbuzz Live

A real-time cricket match centre (mobile-first) with live ball-by-ball updates, predictions, fan chat, and AI commentary/Q&A.

## Features (mapped to requirements)

- **M1 Auth and roles**: Email/password signup & login, PBKDF2 password hashing, HMAC-signed bearer tokens. Roles: `fan` and `admin` enforced server-side (admin-only simulate endpoint).
- **M2 Live feed**: Every delivery stored with a per-match monotonic `seq`. Scoreboard shows runs, wickets, overs (legal balls only) and run rate, computed from ball data.
- **M3 Realtime**: WebSocket hub at `/ws?matchId=<id>&since=<seq>` fans out every ball to every connected fan. On reconnect, the server replays every missed ball (`seq > since`) in order before streaming live ones.
- **M4 Predictions**: Fans predict runs bucket (`0-5`, `6-10`, `11+`) for the next over before it starts. Locked when the over starts, one prediction per fan per over (DB unique constraint). Scored after the over: 10 exact, 3 for adjacent bucket. Live leaderboard.
- **M5 Fan chat**: Realtime chat per match over WebSocket, server-side rate limit (5 messages per 10 seconds), AI moderation blocks abuse (HTTP 422).
- **M6 AI**:
  - (a) One line of AI commentary per ball, generated from ball data only. Generated asynchronously so it never blocks the live feed/WS fan-out. Uses an LLM when an API key is configured; otherwise a grounded rule-based commentator.
  - (b) "Ask the match" answers questions from stored match/ball data only, refuses when data can't answer, and never invents numbers. Uses LLM for phrasing when configured, with a strict data-only prompt; falls back to deterministic grounded answers.
- **M7 Product quality**: Responsive mobile-first UI, loading/empty/error states, labelled controls, keyboard-focusable actions, live regions for updates.

## Tech stack

- **Backend**: Python 3 standard library (asyncio HTTP + minimal RFC6455 WebSocket implementation). No external Python packages required to run locally (`python3 server.py`). The optional Vercel entrypoint (`app.py`) wraps the same engine in FastAPI (`requirements.txt`).
- **Storage**: SQLite (`krikbuzz.db`) for users, balls, predictions, chat and contact messages.
- **Frontend**: Vanilla HTML/CSS/JS (mobile-first), served by the backend.
- **AI**: Optional LLM via `GEMINI_API_KEY`, `GROQ_API_KEY`, or `OPENROUTER_API_KEY`. Grounded deterministic fallback works with no keys.

## Run

```bash
python3 server.py
```

Server starts on `http://localhost:8000` (override with `PORT=3000`).

On first run it creates `krikbuzz.db`, seeds:
- admin user: `admin@krikbuzz.com` / `admin123`
- demo match: `demo` (always live, 1 ball every 3 seconds; switches innings after 20 overs / 10 wickets and starts a fresh cycle after the second innings, so it loops forever and clears demo predictions each cycle)

Open `http://127.0.0.1:8000/`.

## Deploy on Vercel

This repo is ready to import as a Vercel project (Git integration or `vercel --prod`):

- **`app.py`** is the ASGI entrypoint (`app = FastAPI(...)`). Vercel detects FastAPI from `requirements.txt` (`fastapi` plus `uvicorn[standard]` for WebSockets) on Python 3.12. `app.py` keeps the stdlib engine in `server.py` untouched: HTTP requests are bridged into `server.handle_http` (same routes, auth, validation, CORS and errors), and `/ws` is served through FastAPI's native WebSocket support backed by the same `server.hub` (replay of missed balls, `hello` snapshot, live fan-out, chat/over-complete broadcasts).
- **Static site**: `public/` is served from Vercel's CDN at the root URL. `vercel.json` rewrites the clean URLs (`/stats`, `/insights`, `/how-it-works`, `/about`, `/profile`, `/match`, `/leaderboard`) to their `.html` pages, and `app.py` redirects them if they ever reach the function. All `.html` links and the PWA precache list keep working as-is.
- **Serverless-friendly simulator**: every request (and a lightweight ticker while an instance is warm or a WebSocket is connected) generates any demo balls whose 3-second slot has passed, capped at 12 catch-up balls per tick. Admin `simulate` start/stop/one actions still work.
- **Storage caveat**: Vercel Functions have an ephemeral filesystem, so `DB_PATH` defaults to `/tmp/krikbuzz.db` there (`app.py` sets it before importing `server`); the local run keeps `krikbuzz.db`. The seeded admin, demo match, signups, predictions and chat live per warm instance and reset on a cold start or if a different instance serves the request. That is fine for a public demo; for durable production data, point storage at a hosted database (Postgres/LibSQL) and use Redis pub/sub to fan out across instances. WebSocket connections follow the plan's function duration limit, and the frontend already reconnects with `since` to replay missed balls.

Local check of the Vercel entrypoint (optional; `python3 server.py` needs no packages):

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --port 8000
```

## Website pages

The frontend is an eight-page site sharing one header with a five-link primary nav (Home, Match centre, Stats, Leaderboard, Insights), a match-aware multi-column footer, one sign-in/sign-up modal and one API helper (`public/common.js`, `window.KB`). Pages load both as `.html` files and as clean URLs (`/stats`, `/insights`, `/how-it-works`, `/about`, `/profile`).

| Page | URL | What it does |
| --- | --- | --- |
| Home | `/` (or `/index.html`) | Hero with a live-updating featured match card (ball-by-ball score, run rate, last ball, WS-driven), stat strip, feature overview, live matches grid, top fans board, an "Explore Krikbuzz" grid and a sign-up CTA. `/?match=<id>` redirects to the match centre. |
| Match centre | `/match.html?match=demo` | Scoreboard, live ball-by-ball feed (WS + reconnect catch-up, latest 60 balls kept in the DOM), over predictions, fan chat and Ask-the-match. Deep links: `#feed`, `#predictions`, `#chat`, `#ask`. |
| Match stats | `/stats.html?match=demo` (clean: `/stats`) | Live scorecard computed from stored ball data: innings summary tiles, full batting table (R/B/4s/6s/SR, out/not out) and bowling table (O/R/W/Econ), plus an over-by-over momentum bar chart with wicket overs highlighted. Auto-refreshes every 10 s. |
| Leaderboard | `/leaderboard.html?match=demo` | Scoring rules, live standings with your row highlighted, auto-refresh every 10 s, manual refresh, loading/empty/error states and a CTA back into the match. |
| Insights | `/insights.html?match=demo` (clean: `/insights`) | Grounded "newsroom" stories built only from stored data: match snapshot, top scorer, bowling watch, momentum over, prediction desk and fan chat, with a grounded-by-design note and an Ask-the-match CTA. Auto-refreshes every 10 s. |
| How it works | `/how-it-works.html` (clean: `/how-it-works`) | Four-step playbook, scoring rules with a worked example, deep-dive cards (reconnect replay, prediction locks, chat moderation, grounded AI, stats, PWA) and an expandable FAQ (`<details>`). |
| About & contact | `/about.html` (clean: `/about`) | Mission, at-a-glance facts, four product values, stack under the hood and a contact form (`#contact`) posting to `POST /api/contact`, prefilled for signed-in fans. |
| Profile | `/profile.html` (clean: `/profile`) | Signed-out fans get a sign-in gate; signed-in fans see career totals (points, exact calls, accuracy, picks scored/pending), per-match rank and recent predictions with scored/one-away/missed/locked chips. |

Every page signs in/out through the same modal and stores the session in `localStorage` (`krikbuzz_token`, `krikbuzz_user`), so auth carries across pages. Match-aware links carry `?match=<id>` (nav, footer and CTAs are rewritten to the current match — including deep-link hashes). The match centre is still fully usable on its own.

### PWA / offline bonus

- `public/manifest.webmanifest` + `public/icons/icon.svg` make the site installable and add shortcuts to the match centre, stats, leaderboard, insights and profile.
- `public/sw.js` (cache `krikbuzz-v2`) is a network-first service worker that precaches the shell, all eight pages and their scripts, and caches successful `GET /api/*` responses, so pages and the last scorecard/insights/leaderboard snapshot still open when the network drops. It is registered inline on every page. Non-GET requests, `/api/auth/*` and `/ws` bypass the worker.

## API contract

- `GET /api/health` → `{ "status": "ok" }`
- `POST /api/auth/signup` `{email,password,name}` → `{ "token": "...", "user": {...} }`
- `POST /api/auth/login` `{email,password}` → `{ "token": "...", "user": {...} }` (Bearer token auth)
- `GET /api/matches`
- `GET /api/matches/:id/balls?since=<seq>` → `{ "balls": [...] }`
- `WebSocket /ws?matchId=<id>&since=<seq>` — every ball is a JSON message with `"type":"ball"` and increasing integer `"seq"`
- `POST /api/matches/:id/predictions` `{innings, over, bucket}` bucket `0-5|6-10|11+`
- `GET /api/matches/:id/leaderboard`
- `POST /api/matches/:id/chat` `{text}`
- `POST /api/matches/:id/ask` `{question}` → `{ "answer": "..." }`
- `POST /api/matches/:id/simulate` (admin only)
- `GET /api/matches/:id/scorecard` → `{matchId,title,status,teamA,teamB,state,lastSeq,generatedAt,innings:[{innings,battingTeam,bowlingTeam,runs,wickets,legalBalls,overs,runRate,extras,fours,sixes,dotBalls,batting:[{name,runs,balls,fours,sixes,out,dismissal,strikeRate,notOut}],bowling:[{name,balls,runs,wickets,wides,noballs,overs,economy}],overByOver:[{over,runs,wickets,fours,sixes,balls}]}]}`
- `GET /api/matches/:id/insights` → `{matchId,title,status,lastSeq,generatedAt,stories:[{tag,icon,title,body,stat}]}` (deterministic, grounded only in stored data)
- `POST /api/contact` `{name,email,message}` → `201 { "ok": true, "id": ..., "message": "..." }` (validated: name 1–80 chars, valid email ≤160, message 5–2000 chars)
- `GET /api/me/stats` (Bearer auth) → `{user, totals:{predictions,scored,pending,exact,near,missed,points,accuracy}, matches:[{matchId,title,status,points,predictions,exact,rank,totalFans}], recent:[...]}`

### Static routes

- `GET /api/health`, `/api/*` above, plus the WebSocket `/ws`.
- Static files are served from `public/`; extension-less paths resolve to `<name>.html` (`/stats` → `stats.html`) before falling back to `index.html`. Missing files with an extension return `404` JSON.

## Notes on key design decisions

### Reconnect / missed balls
The client stores the last seen `seq` per match. On (re)connect it opens `/ws?matchId=<id>&since=<seq>`. The server queries `balls WHERE match_id=? AND seq > since ORDER BY seq ASC` and sends them in order, then subscribes the connection to live broadcasts. A per-connection send queue preserves ordering. This means a fan who drops off network catches up without missing a ball.

### How the AI avoids inventing stats
- **Commentary** is generated from a structured ball payload (batsman, bowler, runs, wicket, totals, over). The prompt instructs the model to use only those fields; the fallback is fully deterministic from the same fields.
- **Ask the match** builds a facts block from the database (scorecard, top scorers, recent balls, wickets, prediction/leaderboard stats). The LLM (if used) receives only this facts block and is instructed to answer from it and refuse if unknown. The deterministic fallback parses common questions and answers directly from computed stats, returning an explicit refusal when it can't answer from data.

### What breaks first at 100,000 fans
This single-process asyncio server holds one in-memory connection per fan and broadcasts each ball to all of them. At 100k concurrent WebSocket connections you hit: (1) file descriptor/process memory limits, (2) single-process CPU for JSON serialization + writes, (3) SQLite write contention (single writer). To scale: run multiple stateless WS hub instances behind a load balancer, use Redis pub/sub to fan out balls across instances (G1), move storage to Postgres, and run the simulator as a separate producer publishing to the bus.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Tests cover the required contract, auth/roles, prediction locking/scoring, chat rate limit/moderation, reconnect replay ordering, the scorecard and insights endpoints, contact validation/storage, `/api/me/stats` auth + shape, and all eight pages plus clean URLs and 404 handling.
