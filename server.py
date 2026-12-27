#!/usr/bin/env python3
"""Krikbuzz Live - stdlib-only realtime cricket match centre.

Run: python3 server.py
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import sqlite3
import struct
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http import HTTPStatus
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8000"))
DB_PATH = os.environ.get("DB_PATH", os.path.join(os.path.dirname(__file__), "krikbuzz.db"))
SECRET = os.environ.get("SECRET_KEY", "krikbuzz-dev-secret-change-me")
TOKEN_TTL = 7 * 24 * 3600
BALL_INTERVAL = float(os.environ.get("BALL_INTERVAL", "3"))
PUBLIC_DIR = os.path.join(os.path.dirname(__file__), "public")

# ------------------------- utilities -------------------------

def now_ts() -> float:
    return time.time()


def utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def json_dumps(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def b64url_encode(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64url_decode(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
    return "pbkdf2$200000$" + b64url_encode(salt) + "$" + b64url_encode(dk)


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iters, salt_s, hash_s = stored.split("$", 3)
        salt = b64url_decode(salt_s)
        expected = b64url_decode(hash_s)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(iters))
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


def sign_token(payload: Dict[str, Any]) -> str:
    body = b64url_encode(json_dumps(payload).encode())
    sig = hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).digest()
    return body + "." + b64url_encode(sig)


def verify_token(token: str) -> Optional[Dict[str, Any]]:
    try:
        body, sig_s = token.split(".", 1)
        expected = hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, b64url_decode(sig_s)):
            return None
        payload = json.loads(b64url_decode(body))
        if payload.get("exp", 0) < now_ts():
            return None
        return payload
    except Exception:
        return None


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    conn = db()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'fan',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS matches (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            team_a TEXT NOT NULL,
            team_b TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'live',
            current_innings INTEGER NOT NULL DEFAULT 1,
            batting_team TEXT NOT NULL,
            bowling_team TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS balls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            innings INTEGER NOT NULL,
            over INTEGER NOT NULL,
            ball_in_over INTEGER NOT NULL,
            batsman TEXT NOT NULL,
            bowler TEXT NOT NULL,
            runs_off_bat INTEGER NOT NULL DEFAULT 0,
            extras INTEGER NOT NULL DEFAULT 0,
            extra_type TEXT,
            wicket INTEGER NOT NULL DEFAULT 0,
            wicket_type TEXT,
            total_runs INTEGER NOT NULL,
            total_wickets INTEGER NOT NULL,
            over_number TEXT NOT NULL,
            commentary TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(match_id, seq),
            FOREIGN KEY(match_id) REFERENCES matches(id)
        );
        CREATE INDEX IF NOT EXISTS idx_balls_match_seq ON balls(match_id, seq);
        CREATE TABLE IF NOT EXISTS predictions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            innings INTEGER NOT NULL,
            over INTEGER NOT NULL,
            bucket TEXT NOT NULL,
            runs_actual INTEGER,
            points INTEGER,
            status TEXT NOT NULL DEFAULT 'locked', -- locked|scored
            created_at TEXT NOT NULL,
            UNIQUE(match_id, user_id, innings, over),
            FOREIGN KEY(match_id) REFERENCES matches(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        CREATE INDEX IF NOT EXISTS idx_pred_match ON predictions(match_id, innings, over);
        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            user_name TEXT NOT NULL,
            text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(match_id) REFERENCES matches(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        CREATE INDEX IF NOT EXISTS idx_chat_match ON chat_messages(match_id, id);
        CREATE TABLE IF NOT EXISTS contact_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    # seed admin
    row = conn.execute("SELECT id FROM users WHERE email=?", ("admin@krikbuzz.com",)).fetchone()
    if not row:
        conn.execute(
            "INSERT INTO users(email,password_hash,name,role,created_at) VALUES(?,?,?,?,?)",
            ("admin@krikbuzz.com", hash_password("admin123"), "Admin", "admin", utc_iso()),
        )
    # seed demo match
    m = conn.execute("SELECT id FROM matches WHERE id=?", ("demo",)).fetchone()
    if not m:
        conn.execute(
            """INSERT INTO matches(id,title,team_a,team_b,status,current_innings,batting_team,bowling_team,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            ("demo", "IND vs AUS - Live T20", "India", "Australia", "live", 1, "India", "Australia", utc_iso()),
        )
    conn.close()


def get_user_by_email(email: str) -> Optional[sqlite3.Row]:
    conn = db()
    row = conn.execute("SELECT * FROM users WHERE email=?", (email.lower().strip(),)).fetchone()
    conn.close()
    return row


def get_user_by_id(user_id: int) -> Optional[sqlite3.Row]:
    conn = db()
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    return row


def public_user(row: sqlite3.Row) -> Dict[str, Any]:
    return {"id": row["id"], "email": row["email"], "name": row["name"], "role": row["role"]}


def make_token(user: sqlite3.Row) -> str:
    return sign_token({"uid": user["id"], "role": user["role"], "exp": int(now_ts()) + TOKEN_TTL})


def get_match(match_id: str) -> Optional[sqlite3.Row]:
    conn = db()
    row = conn.execute("SELECT * FROM matches WHERE id=?", (match_id,)).fetchone()
    conn.close()
    return row

# ------------------------- match / ball helpers -------------------------

def list_matches() -> List[Dict[str, Any]]:
    conn = db()
    rows = conn.execute("SELECT * FROM matches ORDER BY created_at DESC").fetchall()
    out = []
    for r in rows:
        state = compute_score_state(r["id"])
        out.append({
            "id": r["id"],
            "title": r["title"],
            "teamA": r["team_a"],
            "teamB": r["team_b"],
            "status": r["status"],
            "currentInnings": state["innings"],
            "battingTeam": state["battingTeam"],
            "bowlingTeam": state["bowlingTeam"],
            "score": state["scoreLine"],
        })
    conn.close()
    return out


def ball_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "matchId": row["match_id"],
        "seq": row["seq"],
        "innings": row["innings"],
        "over": row["over"],
        "ballInOver": row["ball_in_over"],
        "batsman": row["batsman"],
        "bowler": row["bowler"],
        "runsOffBat": row["runs_off_bat"],
        "extras": row["extras"],
        "extraType": row["extra_type"],
        "wicket": bool(row["wicket"]),
        "wicketType": row["wicket_type"],
        "totalRuns": row["total_runs"],
        "totalWickets": row["total_wickets"],
        "overNumber": row["over_number"],
        "commentary": row["commentary"],
        "createdAt": row["created_at"],
    }


def get_balls_since(match_id: str, since: int) -> List[Dict[str, Any]]:
    conn = db()
    rows = conn.execute(
        "SELECT * FROM balls WHERE match_id=? AND seq > ? ORDER BY seq ASC", (match_id, since)
    ).fetchall()
    conn.close()
    return [ball_to_dict(r) for r in rows]


def get_all_balls(match_id: str) -> List[Dict[str, Any]]:
    return get_balls_since(match_id, -1)


def last_ball_row(match_id: str, upto_seq: Optional[int] = None) -> Optional[sqlite3.Row]:
    conn = db()
    if upto_seq is None:
        row = conn.execute(
            "SELECT * FROM balls WHERE match_id=? ORDER BY seq DESC LIMIT 1", (match_id,)
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM balls WHERE match_id=? AND seq <= ? ORDER BY seq DESC LIMIT 1", (match_id, upto_seq)
        ).fetchone()
    conn.close()
    return row


def compute_score_state(match_id: str, upto_seq: Optional[int] = None) -> Dict[str, Any]:
    """Scoreboard state computed from stored balls.

    When upto_seq is given, the state is computed as of that ball (used for
    reconnect replay so every replayed ball carries its own correct state).
    """
    match = get_match(match_id)
    if not match:
        return {"innings": 1, "battingTeam": "", "bowlingTeam": "", "scoreLine": "0/0 (0.0)", "totalRuns": 0, "totalWickets": 0, "legalBalls": 0, "overs": "0.0", "runRate": 0.0, "currentOver": 0, "ballInOver": 0}
    last = last_ball_row(match_id, upto_seq)
    innings = last["innings"] if last else match["current_innings"]
    if innings % 2 == 1:
        batting = match["team_a"]
        bowling = match["team_b"]
    else:
        batting = match["team_b"]
        bowling = match["team_a"]
    if not last:
        return {"innings": innings, "battingTeam": batting, "bowlingTeam": bowling, "scoreLine": "0/0 (0.0)", "totalRuns": 0, "totalWickets": 0, "legalBalls": 0, "overs": "0.0", "runRate": 0.0, "currentOver": 0, "ballInOver": 0}
    total_runs = last["total_runs"]
    total_wickets = last["total_wickets"]
    conn = db()
    if upto_seq is None:
        lb = conn.execute(
            "SELECT COUNT(*) as c FROM balls WHERE match_id=? AND innings=? AND extra_type IS NULL",
            (match_id, innings),
        ).fetchone()["c"]
    else:
        lb = conn.execute(
            "SELECT COUNT(*) as c FROM balls WHERE match_id=? AND innings=? AND extra_type IS NULL AND seq <= ?",
            (match_id, innings, upto_seq),
        ).fetchone()["c"]
    conn.close()
    # Only legal deliveries (not wides / no-balls) count towards overs.
    overs_whole = lb // 6
    overs_balls = lb % 6
    overs_str = f"{overs_whole}.{overs_balls}"
    overs_float = overs_whole + overs_balls / 6.0
    rr = (total_runs / overs_float) if overs_float > 0 else 0.0
    return {
        "innings": innings,
        "battingTeam": batting,
        "bowlingTeam": bowling,
        "totalRuns": total_runs,
        "totalWickets": total_wickets,
        "legalBalls": lb,
        "overs": overs_str,
        "runRate": round(rr, 2),
        "scoreLine": f"{total_runs}/{total_wickets} ({overs_str})",
        "currentOver": last["over"],
        "ballInOver": last["ball_in_over"],
    }


def scorecard_summary(match_id: str) -> Dict[str, Any]:
    match = get_match(match_id)
    if not match:
        return {}
    conn = db()
    balls = conn.execute("SELECT * FROM balls WHERE match_id=? ORDER BY seq ASC", (match_id,)).fetchall()
    conn.close()
    innings_map: Dict[int, Dict[str, Any]] = {}
    for b in balls:
        inn = b["innings"]
        if inn not in innings_map:
            batting = match["team_a"] if inn % 2 == 1 else match["team_b"]
            bowling = match["team_b"] if inn % 2 == 1 else match["team_a"]
            innings_map[inn] = {"innings": inn, "battingTeam": batting, "bowlingTeam": bowling, "runs": 0, "wickets": 0, "legalBalls": 0, "batsmen": {}, "bowlers": {}, "overs": {}}
        s = innings_map[inn]
        s["runs"] = b["total_runs"]
        s["wickets"] = b["total_wickets"]
        if b["extra_type"] is None:
            s["legalBalls"] += 1
        bat = s["batsmen"].setdefault(b["batsman"], {"name": b["batsman"], "runs": 0, "balls": 0, "fours": 0, "sixes": 0, "out": False})
        if b["extra_type"] != "wide":
            bat["balls"] += 1
        bat["runs"] += b["runs_off_bat"]
        if b["runs_off_bat"] == 4:
            bat["fours"] += 1
        if b["runs_off_bat"] == 6:
            bat["sixes"] += 1
        if b["wicket"]:
            bat["out"] = True
            bat["wicketType"] = b["wicket_type"]
        bowl = s["bowlers"].setdefault(b["bowler"], {"name": b["bowler"], "balls": 0, "runs": 0, "wickets": 0})
        bowl["balls"] += 1 if b["extra_type"] is None else 0
        bowl["runs"] += b["runs_off_bat"] + b["extras"]
        if b["wicket"] and b["wicket_type"] not in ("run out",):
            bowl["wickets"] += 1
        over_key = b["over"]
        s["overs"].setdefault(over_key, 0)
        s["overs"][over_key] += b["runs_off_bat"] + b["extras"]
    result = []
    for inn in sorted(innings_map.keys()):
        s = innings_map[inn]
        lb = s["legalBalls"]
        overs_str = f"{lb // 6}.{lb % 6}"
        ovf = lb / 6.0
        result.append({
            "innings": inn,
            "battingTeam": s["battingTeam"],
            "bowlingTeam": s["bowlingTeam"],
            "runs": s["runs"],
            "wickets": s["wickets"],
            "overs": overs_str,
            "runRate": round((s["runs"] / ovf) if ovf > 0 else 0.0, 2),
            "batsmen": sorted(s["batsmen"].values(), key=lambda x: (-x["runs"], x["name"])),
            "bowlers": sorted(s["bowlers"].values(), key=lambda x: (-x["wickets"], x["runs"], x["name"])),
            "overRuns": [{"over": k, "runs": v} for k, v in sorted(s["overs"].items())],
        })
    state = compute_score_state(match_id)
    return {"matchId": match_id, "title": match["title"], "status": match["status"], "state": state, "innings": result}


# ------------------------- scorecard / insights / contact -------------------------

def compute_scorecard(match_id: str) -> Optional[Dict[str, Any]]:
    """Full scorecard + over-by-over breakdown derived from stored ball data."""
    match = get_match(match_id)
    if not match:
        return None
    conn = db()
    balls = conn.execute("SELECT * FROM balls WHERE match_id=? ORDER BY seq ASC", (match_id,)).fetchall()
    conn.close()
    innings_map: Dict[int, Dict[str, Any]] = {}
    for b in balls:
        inn = b["innings"]
        if inn not in innings_map:
            batting = match["team_a"] if inn % 2 == 1 else match["team_b"]
            bowling = match["team_b"] if inn % 2 == 1 else match["team_a"]
            innings_map[inn] = {
                "innings": inn, "battingTeam": batting, "bowlingTeam": bowling,
                "runs": 0, "wickets": 0, "legalBalls": 0, "extras": 0,
                "fours": 0, "sixes": 0, "dotBalls": 0,
                "batting": {}, "bowling": {}, "overs": {},
            }
        s = innings_map[inn]
        runs = b["runs_off_bat"] + (b["extras"] or 0)
        s["runs"] = b["total_runs"]
        s["wickets"] = b["total_wickets"]
        s["extras"] += b["extras"] or 0
        if b["extra_type"] is None:
            s["legalBalls"] += 1
            if runs == 0:
                s["dotBalls"] += 1
        if b["runs_off_bat"] == 4:
            s["fours"] += 1
        if b["runs_off_bat"] == 6:
            s["sixes"] += 1
        bat = s["batting"].setdefault(
            b["batsman"],
            {"name": b["batsman"], "runs": 0, "balls": 0, "fours": 0, "sixes": 0, "out": False, "dismissal": None},
        )
        if b["extra_type"] != "wide":
            bat["balls"] += 1
        bat["runs"] += b["runs_off_bat"]
        if b["runs_off_bat"] == 4:
            bat["fours"] += 1
        if b["runs_off_bat"] == 6:
            bat["sixes"] += 1
        if b["wicket"]:
            bat["out"] = True
            bat["dismissal"] = b["wicket_type"] or "out"
        bowl = s["bowling"].setdefault(
            b["bowler"],
            {"name": b["bowler"], "balls": 0, "runs": 0, "wickets": 0, "wides": 0, "noballs": 0},
        )
        if b["extra_type"] is None:
            bowl["balls"] += 1
        elif b["extra_type"] == "wide":
            bowl["wides"] += 1
        elif b["extra_type"] == "noball":
            bowl["noballs"] += 1
        bowl["runs"] += runs
        if b["wicket"] and b["wicket_type"] != "run out":
            bowl["wickets"] += 1
        ov = s["overs"].setdefault(
            b["over"],
            {"over": b["over"], "runs": 0, "wickets": 0, "fours": 0, "sixes": 0, "balls": 0},
        )
        ov["runs"] += runs
        if b["wicket"]:
            ov["wickets"] += 1
        if b["runs_off_bat"] == 4:
            ov["fours"] += 1
        if b["runs_off_bat"] == 6:
            ov["sixes"] += 1
        if b["extra_type"] is None:
            ov["balls"] += 1

    innings_out: List[Dict[str, Any]] = []
    for inn in sorted(innings_map.keys()):
        s = innings_map[inn]
        lb = s["legalBalls"]
        ovf = lb / 6.0
        batting = []
        for x in sorted(s["batting"].values(), key=lambda r: (-r["runs"], -r["balls"], r["name"])):
            sr = round((x["runs"] / x["balls"] * 100.0), 1) if x["balls"] else 0.0
            batting.append({**x, "strikeRate": sr, "notOut": not x["out"]})
        bowling = []
        for x in sorted(s["bowling"].values(), key=lambda r: (-r["wickets"], r["runs"], r["name"])):
            econ = round(x["runs"] / (x["balls"] / 6.0), 2) if x["balls"] else 0.0
            bowling.append({**x, "overs": f"{x['balls'] // 6}.{x['balls'] % 6}", "economy": econ})
        innings_out.append({
            "innings": inn,
            "battingTeam": s["battingTeam"],
            "bowlingTeam": s["bowlingTeam"],
            "runs": s["runs"],
            "wickets": s["wickets"],
            "legalBalls": lb,
            "overs": f"{lb // 6}.{lb % 6}",
            "runRate": round((s["runs"] / ovf) if ovf else 0.0, 2),
            "extras": s["extras"],
            "fours": s["fours"],
            "sixes": s["sixes"],
            "dotBalls": s["dotBalls"],
            "batting": batting,
            "bowling": bowling,
            "overByOver": [s["overs"][k] for k in sorted(s["overs"].keys())],
        })

    state = compute_score_state(match_id)
    last = last_ball_row(match_id)
    return {
        "matchId": match_id,
        "title": match["title"],
        "status": match["status"],
        "teamA": match["team_a"],
        "teamB": match["team_b"],
        "state": state,
        "lastSeq": last["seq"] if last else 0,
        "generatedAt": utc_iso(),
        "innings": innings_out,
    }


def compute_insights(match_id: str) -> Optional[Dict[str, Any]]:
    """Deterministic, grounded 'newsroom' stories built only from stored match data."""
    match = get_match(match_id)
    if not match:
        return None
    sc = compute_scorecard(match_id)
    state = sc["state"]
    innings = sc["innings"]
    latest = innings[-1] if innings else None
    stories: List[Dict[str, Any]] = []

    # 1. Snapshot
    if latest:
        snap_body = (
            f"{latest['battingTeam']} are {latest['runs']}/{latest['wickets']} after {latest['overs']} overs "
            f"at a run rate of {latest['runRate']}. They have hit {latest['fours']} fours and {latest['sixes']} sixes, "
            f"with {latest['dotBalls']} dot balls and {latest['extras']} extras in the innings."
        )
        snap_title = f"{state['battingTeam']} {state['totalRuns']}/{state['totalWickets']} after {state['overs']} overs"
    else:
        snap_body = "No deliveries have been recorded yet. The scorecard will fill in as soon as the first ball is bowled."
        snap_title = "Waiting for the first ball"
    stories.append({
        "tag": "Match snapshot", "icon": "📊", "title": snap_title,
        "body": snap_body, "stat": f"RR {state['runRate']}",
    })

    # 2. Top scorer
    if latest:
        batters = [b for b in latest["batting"] if b["balls"] > 0 or b["runs"] > 0]
        if batters:
            b = batters[0]
            status_txt = f"out ({b['dismissal']})" if b["out"] else "not out"
            stories.append({
                "tag": "Top scorer", "icon": "🏏",
                "title": f"{b['name']} leads {latest['battingTeam']} with {b['runs']} runs",
                "body": (
                    f"{b['name']} has {b['runs']} runs from {b['balls']} balls at a strike rate of {b['strikeRate']}, "
                    f"including {b['fours']} fours and {b['sixes']} sixes. He is {status_txt}."
                ),
                "stat": f"{b['runs']} ({b['balls']}b)",
            })

    # 3. Bowling watch
    if latest and latest["bowling"]:
        w = latest["bowling"][0]
        stories.append({
            "tag": "Bowling watch", "icon": "🎯",
            "title": f"{w['name']} leads the {latest['bowlingTeam']} attack",
            "body": (
                f"{w['name']} has {w['wickets']} wicket{'s' if w['wickets'] != 1 else ''} for {w['runs']} runs "
                f"from {w['overs']} overs at an economy of {w['economy']}."
                + (f" He has also bowled {w['wides']} wide{'s' if w['wides'] != 1 else ''}." if w["wides"] else "")
                + (f" {w['noballs']} no-ball{'s' if w['noballs'] != 1 else ''} conceded." if w["noballs"] else "")
            ),
            "stat": f"{w['wickets']}/{w['runs']}",
        })

    # 4. Momentum over
    if latest and latest["overByOver"]:
        overs = latest["overByOver"]
        big = max(overs, key=lambda o: (o["runs"], -o["over"]))
        wkt_txt = f" It also brought {big['wickets']} wicket{'s' if big['wickets'] != 1 else ''}." if big["wickets"] else ""
        stories.append({
            "tag": "Momentum over", "icon": "⚡",
            "title": f"Over {big['over']} was the most productive of the innings",
            "body": (
                f"Over {big['over']} went for {big['runs']} runs with {big['fours']} four{'s' if big['fours'] != 1 else ''} "
                f"and {big['sixes']} six{'es' if big['sixes'] != 1 else ''}.{wkt_txt} "
                f"That is the highest-scoring over so far in {latest['battingTeam']}'s innings."
            ),
            "stat": f"{big['runs']} runs",
        })

    # 5. Prediction league
    lb = get_leaderboard(match_id)
    if lb:
        leader = lb[0]
        pred_body = (
            f"{leader['name']} tops the prediction league with {leader['points']} points from "
            f"{leader['predictions']} pick{'s' if leader['predictions'] != 1 else ''} "
            f"({leader['exact']} exact). {len(lb)} fan{'s are' if len(lb) != 1 else ' is'} on the board."
        )
        pred_title = f"{leader['name']} leads the prediction league"
        pred_stat = f"{leader['points']} pts"
    else:
        pred_body = (
            "Nobody has locked a prediction yet. Pick 0–5, 6–10 or 11+ runs for the next over before it starts: "
            "an exact bucket is worth 10 points, one bucket away is worth 3."
        )
        pred_title = "The prediction board is wide open"
        pred_stat = "0 picks"
    stories.append({"tag": "Prediction desk", "icon": "🏆", "title": pred_title, "body": pred_body, "stat": pred_stat})

    # 6. Fan chatter
    msgs = list_chat(match_id, limit=50)
    if msgs:
        last_msg = msgs[-1]
        stories.append({
            "tag": "Fan chat", "icon": "💬",
            "title": f"{len(msgs)} message{'s' if len(msgs) != 1 else ''} in the fan chat",
            "body": f"Latest from {last_msg.get('userName', 'a fan')}: “{last_msg.get('text', '')}”",
            "stat": f"{len(msgs)} msg{'' if len(msgs) == 1 else 's'}",
        })

    return {
        "matchId": match_id,
        "title": match["title"],
        "status": match["status"],
        "lastSeq": sc["lastSeq"],
        "generatedAt": sc["generatedAt"],
        "stories": stories,
    }


def save_contact_message(name: str, email: str, message: str) -> int:
    conn = db()
    cur = conn.execute(
        "INSERT INTO contact_messages(name,email,message,created_at) VALUES(?,?,?,?)",
        (name, email, message, utc_iso()),
    )
    row_id = cur.lastrowid
    conn.close()
    return row_id


# ------------------------- predictions -------------------------
BUCKETS = ["0-5", "6-10", "11+"]


def bucket_for_runs(runs: int) -> str:
    if runs <= 5:
        return "0-5"
    if runs <= 10:
        return "6-10"
    return "11+"


def adjacent_bucket(a: str, b: str) -> bool:
    order = {"0-5": 0, "6-10": 1, "11+": 2}
    return abs(order[a] - order[b]) == 1


def over_is_locked(match_id: str, innings: int, over: int) -> bool:
    """Locked when the over has started (any ball bowled for that innings+over)."""
    conn = db()
    row = conn.execute(
        "SELECT 1 FROM balls WHERE match_id=? AND innings=? AND over=? LIMIT 1",
        (match_id, innings, over),
    ).fetchone()
    conn.close()
    return row is not None


def over_is_complete(match_id: str, innings: int, over: int) -> bool:
    conn = db()
    legal = conn.execute(
        "SELECT COUNT(*) as c FROM balls WHERE match_id=? AND innings=? AND over=? AND extra_type IS NULL",
        (match_id, innings, over),
    ).fetchone()["c"]
    conn.close()
    return legal >= 6


def runs_in_over(match_id: str, innings: int, over: int) -> int:
    conn = db()
    row = conn.execute(
        "SELECT COALESCE(SUM(runs_off_bat + extras),0) as r FROM balls WHERE match_id=? AND innings=? AND over=?",
        (match_id, innings, over),
    ).fetchone()
    conn.close()
    return int(row["r"])


def score_predictions_for_over(match_id: str, innings: int, over: int, force: bool = False) -> None:
    if not force and not over_is_complete(match_id, innings, over):
        return
    actual = runs_in_over(match_id, innings, over)
    actual_bucket = bucket_for_runs(actual)
    conn = db()
    rows = conn.execute(
        "SELECT * FROM predictions WHERE match_id=? AND innings=? AND over=? AND status='locked'",
        (match_id, innings, over),
    ).fetchall()
    for p in rows:
        if p["bucket"] == actual_bucket:
            points = 10
        elif adjacent_bucket(p["bucket"], actual_bucket):
            points = 3
        else:
            points = 0
        conn.execute(
            "UPDATE predictions SET runs_actual=?, points=?, status='scored' WHERE id=?",
            (actual, points, p["id"]),
        )
    conn.close()


def get_leaderboard(match_id: str) -> List[Dict[str, Any]]:
    conn = db()
    rows = conn.execute(
        """
        SELECT u.id as user_id, u.name,
               COALESCE(SUM(CASE WHEN p.status='scored' THEN p.points ELSE 0 END),0) as points,
               COUNT(p.id) as predictions,
               COALESCE(SUM(CASE WHEN p.status='scored' AND p.points=10 THEN 1 ELSE 0 END),0) as exact
        FROM predictions p JOIN users u ON u.id=p.user_id
        WHERE p.match_id=?
        GROUP BY u.id, u.name
        ORDER BY points DESC, exact DESC, predictions DESC, u.name ASC
        """,
        (match_id,),
    ).fetchall()
    conn.close()
    return [
        {"rank": i + 1, "userId": r["user_id"], "name": r["name"], "points": r["points"], "predictions": r["predictions"], "exact": r["exact"]}
        for i, r in enumerate(rows)
    ]


def get_user_predictions(match_id: str, user_id: int) -> List[Dict[str, Any]]:
    conn = db()
    rows = conn.execute(
        "SELECT * FROM predictions WHERE match_id=? AND user_id=? ORDER BY innings ASC, over ASC",
        (match_id, user_id),
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        out.append({
            "innings": r["innings"], "over": r["over"], "bucket": r["bucket"],
            "status": r["status"], "runsActual": r["runs_actual"], "points": r["points"],
        })
    return out


def get_user_stats(user_id: int) -> Optional[Dict[str, Any]]:
    """Fan profile: prediction aggregates, per-match rank and recent picks."""
    user = get_user_by_id(user_id)
    if not user:
        return None
    conn = db()
    preds = conn.execute(
        """SELECT p.*, m.title AS match_title, m.status AS match_status
           FROM predictions p JOIN matches m ON m.id = p.match_id
           WHERE p.user_id=? ORDER BY p.created_at DESC, p.id DESC""",
        (user_id,),
    ).fetchall()
    match_rows = conn.execute("SELECT * FROM matches ORDER BY created_at DESC").fetchall()
    conn.close()

    scored = [p for p in preds if p["status"] == "scored"]
    pending = [p for p in preds if p["status"] != "scored"]
    exact = sum(1 for p in scored if p["points"] == 10)
    near = sum(1 for p in scored if p["points"] == 3)
    missed = sum(1 for p in scored if p["points"] == 0)
    points = sum((p["points"] or 0) for p in scored)
    accuracy = round((exact / len(scored) * 100.0), 1) if scored else 0.0

    matches = []
    for m in match_rows:
        lb = get_leaderboard(m["id"])
        mine = next((r for r in lb if r["userId"] == user_id), None)
        if mine:
            matches.append({
                "matchId": m["id"], "title": m["title"], "status": m["status"],
                "points": mine["points"], "predictions": mine["predictions"],
                "exact": mine["exact"], "rank": mine["rank"], "totalFans": len(lb),
            })
    recent = [{
        "id": p["id"], "matchId": p["match_id"], "matchTitle": p["match_title"],
        "innings": p["innings"], "over": p["over"], "bucket": p["bucket"],
        "status": p["status"], "runsActual": p["runs_actual"], "points": p["points"],
        "createdAt": p["created_at"],
    } for p in preds[:10]]

    return {
        "user": {**public_user(user), "createdAt": user["created_at"]},
        "totals": {
            "predictions": len(preds), "scored": len(scored), "pending": len(pending),
            "exact": exact, "near": near, "missed": missed,
            "points": points, "accuracy": accuracy,
        },
        "matches": matches,
        "recent": recent,
    }

# ------------------------- chat + moderation -------------------------
RATE_LIMIT_MAX = 5
RATE_LIMIT_WINDOW = 10.0
_chat_rate: Dict[Tuple[str, int], List[float]] = {}

ABUSE_PATTERNS = [
    r"\b(?:fuck|shit|bitch|asshole|bastard|cunt|dick|motherfucker|fucker)\b",
    r"\b(?:chutiya|madarchod|bhenchod|gaand|randi|harami)\b",
    r"\b(?:kill\s+yourself|kys)\b",
    r"\b(?:idiot|moron|stfu|shut\s+up)\b",
    r"(?:^|\s)(?:nigg|fag|retard)\w*",
]
_ABUSE_RE = re.compile("|".join(ABUSE_PATTERNS), re.IGNORECASE)


def moderate_text(text: str) -> Tuple[bool, str]:
    t = text.strip()
    if not t:
        return False, "Message cannot be empty."
    if len(t) > 300:
        return False, "Message too long (max 300 chars)."
    if _ABUSE_RE.search(t):
        return False, "Message blocked by moderation: abusive or hateful content is not allowed."
    # simple spam/abuse heuristics
    if len(re.findall(r"[A-Z]", t)) > 40 and len(t) > 40:
        return False, "Message blocked by moderation: excessive caps/spam."
    if re.search(r"(.)\1{7,}", t):
        return False, "Message blocked by moderation: spam."
    return True, "ok"


def check_rate_limit(match_id: str, user_id: int) -> Tuple[bool, int]:
    key = (match_id, user_id)
    now = now_ts()
    arr = [t for t in _chat_rate.get(key, []) if now - t < RATE_LIMIT_WINDOW]
    if len(arr) >= RATE_LIMIT_MAX:
        retry = int(max(1, RATE_LIMIT_WINDOW - (now - arr[0]) + 0.5))
        _chat_rate[key] = arr
        return False, retry
    arr.append(now)
    _chat_rate[key] = arr
    return True, 0


def save_chat(match_id: str, user_id: int, user_name: str, text: str) -> Dict[str, Any]:
    conn = db()
    cur = conn.execute(
        "INSERT INTO chat_messages(match_id,user_id,user_name,text,created_at) VALUES(?,?,?,?,?)",
        (match_id, user_id, user_name, text, utc_iso()),
    )
    row = conn.execute("SELECT * FROM chat_messages WHERE id=?", (cur.lastrowid,)).fetchone()
    conn.close()
    return {"id": row["id"], "matchId": row["match_id"], "userId": row["user_id"], "userName": row["user_name"], "text": row["text"], "createdAt": row["created_at"]}


def list_chat(match_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    conn = db()
    rows = conn.execute(
        "SELECT * FROM chat_messages WHERE match_id=? ORDER BY id DESC LIMIT ?",
        (match_id, limit),
    ).fetchall()
    conn.close()
    rows = list(reversed(rows))
    return [{"id": r["id"], "userId": r["user_id"], "userName": r["user_name"], "text": r["text"], "createdAt": r["created_at"]} for r in rows]

# ------------------------- AI: commentary & Q&A -------------------------

def _llm_config() -> Optional[Dict[str, str]]:
    # prefer explicit provider envs; keep simple
    if os.environ.get("GROQ_API_KEY"):
        return {"provider": "groq", "key": os.environ["GROQ_API_KEY"], "model": os.environ.get("GROQ_MODEL", "llama-3.1-8b-instant"), "url": "https://api.groq.com/openai/v1/chat/completions"}
    if os.environ.get("OPENROUTER_API_KEY"):
        return {"provider": "openrouter", "key": os.environ["OPENROUTER_API_KEY"], "model": os.environ.get("OPENROUTER_MODEL", "google/gemma-3-12b-it:free"), "url": "https://openrouter.ai/api/v1/chat/completions"}
    if os.environ.get("GEMINI_API_KEY"):
        return {"provider": "gemini", "key": os.environ["GEMINI_API_KEY"], "model": os.environ.get("GEMINI_MODEL", "gemini-1.5-flash")}
    return None


def _call_llm(system: str, user: str, max_tokens: int = 120) -> Optional[str]:
    cfg = _llm_config()
    if not cfg:
        return None
    try:
        if cfg["provider"] == "gemini":
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{cfg['model']}:generateContent?key={cfg['key']}"
            payload = {
                "contents": [{"role": "user", "parts": [{"text": system + "\n\n" + user}]}],
                "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2},
            }
            req = Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST")
            with urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode())
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()
        else:
            payload = {
                "model": cfg["model"],
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "max_tokens": max_tokens,
                "temperature": 0.2,
            }
            headers = {"Content-Type": "application/json", "Authorization": f"Bearer {cfg['key']}"}
            req = Request(cfg["url"], data=json.dumps(payload).encode(), headers=headers, method="POST")
            with urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode())
            return data["choices"][0]["message"]["content"].strip()
    except Exception:
        return None


def generate_commentary(ball: Dict[str, Any], state: Dict[str, Any]) -> str:
    """Generate one-line commentary from ball data only. Deterministic and grounded (no LLM, never blocks)."""
    batsman = ball["batsman"]
    bowler = ball["bowler"]
    runs = ball["runsOffBat"]
    extras = ball["extras"]
    total = ball["totalRuns"]
    wkts = ball["totalWickets"]
    over_no = ball["overNumber"]
    parts = []
    if ball["wicket"]:
        parts.append(f"WICKET! {batsman} is out ({ball.get('wicketType') or 'out'}) off {bowler}.")
    elif ball.get("extraType") == "wide":
        parts.append(f"Wide from {bowler}. Extra run added.")
    elif ball.get("extraType") == "noball":
        parts.append(f"No ball from {bowler}. {batsman} takes {runs} run{'s' if runs!=1 else ''}.")
    elif runs == 6:
        parts.append(f"SIX! {batsman} launches {bowler} over the boundary.")
    elif runs == 4:
        parts.append(f"FOUR! {batsman} finds the gap off {bowler}.")
    elif runs == 0:
        parts.append(f"Dot ball. {bowler} keeps {batsman} quiet.")
    else:
        parts.append(f"{batsman} takes {runs} run{'s' if runs!=1 else ''} off {bowler}.")
    parts.append(f"Score {total}/{wkts} ({over_no}).")
    return " ".join(parts)


def build_match_facts(match_id: str) -> str:
    summary = scorecard_summary(match_id)
    if not summary:
        return "No match data found."
    state = summary["state"]
    lines = []
    lines.append(f"Match: {summary['title']} (id={match_id}, status={summary['status']})")
    lines.append(f"Current innings: {state['innings']}, batting team: {state['battingTeam']}, bowling team: {state['bowlingTeam']}")
    lines.append(f"Current score: {state['totalRuns']}/{state['totalWickets']} in {state['overs']} overs, run rate {state['runRate']}")
    for inn in summary["innings"]:
        lines.append(f"Innings {inn['innings']} ({inn['battingTeam']}): {inn['runs']}/{inn['wickets']} in {inn['overs']} overs, RR {inn['runRate']}")
        if inn["batsmen"]:
            top = inn["batsmen"][:5]
            bats = "; ".join([f"{b['name']} {b['runs']} ({b['balls']} balls){' OUT' if b.get('out') else '*'}" for b in top])
            lines.append(f"  Top batsmen: {bats}")
        if inn["bowlers"]:
            bowls = "; ".join([f"{b['name']} {b['wickets']}/{b['runs']} ({b['balls']//6}.{b['balls']%6} ov)" for b in inn["bowlers"][:5]])
            lines.append(f"  Bowlers: {bowls}")
        if inn["overRuns"]:
            ors = ", ".join([f"over {o['over']}: {o['runs']} runs" for o in inn["overRuns"][-6:]])
            lines.append(f"  Recent overs: {ors}")
    # recent balls
    conn = db()
    rows = conn.execute("SELECT * FROM balls WHERE match_id=? ORDER BY seq DESC LIMIT 6", (match_id,)).fetchall()
    conn.close()
    if rows:
        recent = []
        for r in reversed(rows):
            desc = f"seq {r['seq']} over {r['over_number']}: {r['batsman']} vs {r['bowler']} {r['runs_off_bat']} run(s)"
            if r['extras']:
                desc += f" +{r['extras']} extras({r['extra_type']})"
            if r['wicket']:
                desc += f" WICKET({r['wicket_type']})"
            desc += f" score {r['total_runs']}/{r['total_wickets']}"
            recent.append(desc)
        lines.append("Recent balls: " + " | ".join(recent))
    # prediction stats
    conn = db()
    pcount = conn.execute("SELECT COUNT(*) c FROM predictions WHERE match_id=?", (match_id,)).fetchone()["c"]
    conn.close()
    lines.append(f"Predictions placed: {pcount}")
    return "\n".join(lines)


def answer_question(match_id: str, question: str) -> str:
    q = (question or "").strip()
    if not q:
        return "Please ask a question about this match."
    summary = scorecard_summary(match_id)
    if not summary or not summary.get("innings"):
        return "I don't have match data to answer that yet."

    facts = build_match_facts(match_id)
    # deterministic answers for common questions (grounded, no invention)
    ql = q.lower()
    state = summary["state"]

    def top_scorer_answer():
        # across current/latest innings
        inn = summary["innings"][-1]
        bats = [b for b in inn["batsmen"] if b["balls"] > 0 or b["runs"] > 0]
        if not bats:
            return "I can't answer that from the data: no batting data recorded yet."
        b = bats[0]
        return f"Top scorer so far ({inn['battingTeam']}, innings {inn['innings']}): {b['name']} with {b['runs']} runs off {b['balls']} balls."

    def score_answer():
        return f"Current score: {state['battingTeam']} {state['totalRuns']}/{state['totalWickets']} in {state['overs']} overs (RR {state['runRate']})."

    def wickets_answer():
        inn = summary["innings"][-1]
        fallen = [b for b in inn["batsmen"] if b.get("out")]
        if not fallen:
            return f"No wickets have fallen in innings {inn['innings']} yet. Score is {inn['runs']}/{inn['wickets']}."
        names = ", ".join([f"{b['name']} ({b.get('wicketType','out')})" for b in fallen])
        return f"Wickets in innings {inn['innings']} ({inn['wickets']}): {names}."

    def run_rate_answer():
        return f"Current run rate for {state['battingTeam']} is {state['runRate']} ({state['totalRuns']} runs in {state['overs']} overs)."

    def last_ball_answer():
        conn = db()
        r = conn.execute("SELECT * FROM balls WHERE match_id=? ORDER BY seq DESC LIMIT 1", (match_id,)).fetchone()
        conn.close()
        if not r:
            return "No balls have been bowled yet."
        msg = f"Last ball (seq {r['seq']}, over {r['over_number']}): {r['batsman']} vs {r['bowler']}, {r['runs_off_bat']} run(s)"
        if r['extras']:
            msg += f" + {r['extras']} {r['extra_type']}"
        if r['wicket']:
            msg += f", WICKET ({r['wicket_type']})"
        msg += f". Score {r['total_runs']}/{r['total_wickets']}."
        return msg

    deterministic = None
    if "top scorer" in ql or ("highest" in ql and ("run" in ql or "score" in ql)):
        deterministic = top_scorer_answer()
    elif "score" in ql and ("what" in ql or "current" in ql or "?" == ql.strip()[-1:] or "score" == ql.strip()):
        deterministic = score_answer()
    elif "run rate" in ql or "rr" == ql.strip() or "runrate" in ql:
        deterministic = run_rate_answer()
    elif "wicket" in ql and ("who" in ql or "how many" in ql or "fallen" in ql or "list" in ql):
        deterministic = wickets_answer()
    elif "last ball" in ql or "previous ball" in ql:
        deterministic = last_ball_answer()

    # If deterministic matched, return it (fully grounded). Also allow LLM to phrase ONLY when we have facts and for other questions.
    cfg = _llm_config()
    if deterministic and not cfg:
        return deterministic
    # Use LLM with strict grounding when available; else use deterministic or refusal.
    if cfg:
        system = (
            "You answer questions about a live cricket match using ONLY the match facts provided. "
            "Rules: (1) Use only facts from the data. (2) Never invent numbers, player names, or events. "
            "(3) If the data does not contain the answer, say clearly: 'I can't answer that from the available match data.' "
            "(4) Keep the answer short and factual."
        )
        user = f"MATCH FACTS:\n{facts}\n\nQUESTION: {q}\n\nAnswer from facts only:"
        llm = _call_llm(system, user, max_tokens=180)
        if llm:
            return llm.strip()
    if deterministic:
        return deterministic
    # safe fallback: try to answer score-like questions, else refuse
    if "score" in ql:
        return score_answer()
    return "I can't answer that from the available match data. Try asking about the score, top scorer, run rate, wickets, or the last ball."

# ------------------------- simulator -------------------------
BATSMEN_A = ["Rohit Sharma", "Shubman Gill", "Virat Kohli", "Suryakumar Yadav", "Rishabh Pant", "Hardik Pandya", "Ravindra Jadeja", "Axar Patel"]
BATSMEN_B = ["Travis Head", "David Warner", "Mitchell Marsh", "Glenn Maxwell", "Marcus Stoinis", "Tim David", "Matthew Wade", "Pat Cummins"]
BOWLERS_A = ["Jasprit Bumrah", "Mohammed Siraj", "Arshdeep Singh", "Kuldeep Yadav", "Hardik Pandya"]
BOWLERS_B = ["Pat Cummins", "Mitchell Starc", "Josh Hazlewood", "Adam Zampa", "Marcus Stoinis"]

_sim_tasks: Dict[str, asyncio.Task] = {}
_sim_lock = asyncio.Lock()


def _pick_outcome(rng: random.Random) -> Dict[str, Any]:
    # weighted realistic-ish T20 outcomes
    roll = rng.random()
    if roll < 0.30:
        return {"runs": 0, "extras": 0, "extra_type": None, "wicket": False}
    if roll < 0.50:
        return {"runs": 1, "extras": 0, "extra_type": None, "wicket": False}
    if roll < 0.62:
        return {"runs": 2, "extras": 0, "extra_type": None, "wicket": False}
    if roll < 0.72:
        return {"runs": 4, "extras": 0, "extra_type": None, "wicket": False}
    if roll < 0.78:
        return {"runs": 6, "extras": 0, "extra_type": None, "wicket": False}
    if roll < 0.84:
        return {"runs": 3, "extras": 0, "extra_type": None, "wicket": False}
    if roll < 0.90:
        return {"runs": 0, "extras": 1, "extra_type": "wide", "wicket": False}
    if roll < 0.94:
        return {"runs": 1, "extras": 1, "extra_type": "noball", "wicket": False}
    # wicket
    wtype = rng.choice(["caught", "bowled", "lbw", "caught"])
    return {"runs": 0, "extras": 0, "extra_type": None, "wicket": True, "wicket_type": wtype}


def ensure_match_sim_state(match_id: str) -> None:
    # ensure match exists
    pass


async def simulator_loop(match_id: str) -> None:
    rng = random.Random()
    while True:
        try:
            await simulate_one_ball(match_id, rng)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[sim] error: {e}")
        await asyncio.sleep(BALL_INTERVAL)


async def start_simulator(match_id: str) -> bool:
    async with _sim_lock:
        t = _sim_tasks.get(match_id)
        if t and not t.done():
            return False
        _sim_tasks[match_id] = asyncio.create_task(simulator_loop(match_id), name=f"sim-{match_id}")
        return True


MAX_LEGAL_BALLS_PER_INNINGS = 120  # 20 overs


async def simulate_one_ball(match_id: str, rng: Optional[random.Random] = None) -> Optional[Dict[str, Any]]:
    rng = rng or random.Random()
    conn = db()
    conn.execute("BEGIN IMMEDIATE")
    try:
        match = conn.execute("SELECT * FROM matches WHERE id=?", (match_id,)).fetchone()
        if not match:
            conn.execute("ROLLBACK")
            conn.close()
            return None
        last = conn.execute(
            "SELECT * FROM balls WHERE match_id=? ORDER BY seq DESC LIMIT 1", (match_id,)
        ).fetchone()
        seq = (last["seq"] + 1) if last else 1

        if last is None:
            innings = 1
            total_runs = 0
            total_wickets = 0
            over = 0
            ball_in_over = 1
        else:
            innings = last["innings"]
            total_runs = last["total_runs"]
            total_wickets = last["total_wickets"]
            legal_innings = conn.execute(
                "SELECT COUNT(*) c FROM balls WHERE match_id=? AND innings=? AND extra_type IS NULL",
                (match_id, innings),
            ).fetchone()["c"]
            legal_over = conn.execute(
                "SELECT COUNT(*) c FROM balls WHERE match_id=? AND innings=? AND over=? AND extra_type IS NULL",
                (match_id, innings, last["over"]),
            ).fetchone()["c"]
            if legal_innings >= MAX_LEGAL_BALLS_PER_INNINGS or total_wickets >= 10:
                # Innings finished -> move to the 2nd innings, or for the endless
                # demo start a fresh cycle while keeping seq monotonic.
                if innings == 1:
                    innings = 2
                else:
                    conn.execute("DELETE FROM balls WHERE match_id=?", (match_id,))
                    conn.execute("DELETE FROM predictions WHERE match_id=?", (match_id,))
                    innings = 1
                total_runs = 0
                total_wickets = 0
                over = 0
                ball_in_over = 1
            elif legal_over >= 6:
                over = last["over"] + 1
                ball_in_over = 1
            else:
                over = last["over"]
                ball_in_over = legal_over + 1

        batting = match["team_a"] if innings % 2 == 1 else match["team_b"]
        batsmen = BATSMEN_A if batting == "India" else BATSMEN_B
        bowlers = BOWLERS_B if batting == "India" else BOWLERS_A

        outcome = _pick_outcome(rng)
        if outcome.get("wicket") and total_wickets >= 10:
            outcome = {"runs": 0, "extras": 0, "extra_type": None, "wicket": False}

        batsman = batsmen[(total_wickets + (seq % 2)) % len(batsmen)]
        bowler = bowlers[over % len(bowlers)]
        runs_off_bat = outcome["runs"]
        extras = outcome.get("extras", 0)
        extra_type = outcome.get("extra_type")
        wicket = 1 if outcome.get("wicket") else 0
        wicket_type = outcome.get("wicket_type") if wicket else None
        total_runs += runs_off_bat + extras
        total_wickets += wicket
        over_number = f"{over}.{ball_in_over}"

        conn.execute(
            """INSERT INTO balls(match_id,seq,innings,over,ball_in_over,batsman,bowler,runs_off_bat,extras,extra_type,wicket,wicket_type,total_runs,total_wickets,over_number,commentary,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (match_id, seq, innings, over, ball_in_over, batsman, bowler, runs_off_bat, extras, extra_type, wicket, wicket_type, total_runs, total_wickets, over_number, None, utc_iso()),
        )
        row = conn.execute("SELECT * FROM balls WHERE match_id=? AND seq=?", (match_id, seq)).fetchone()
        conn.execute("UPDATE matches SET current_innings=? WHERE id=?", (innings, match_id))
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        conn.close()
        raise
    conn.close()

    ball = ball_to_dict(row)
    state = compute_score_state(match_id)
    ball["type"] = "ball"
    ball["state"] = state

    # Immediate grounded commentary (deterministic, never blocks the broadcast).
    commentary = generate_commentary(ball, state)
    conn = db()
    conn.execute("UPDATE balls SET commentary=? WHERE match_id=? AND seq=?", (commentary, match_id, seq))
    conn.close()
    ball["commentary"] = commentary

    # Score predictions when the over ends (also score a partial final over if
    # the innings ends early, e.g. all out).
    over_done = over_is_complete(match_id, innings, over)
    innings_ended = total_wickets >= 10 or (over_done and over >= 19)
    if over_done or innings_ended:
        score_predictions_for_over(match_id, innings, over, force=True)
        over_runs = runs_in_over(match_id, innings, over)
        await hub.broadcast(match_id, {
            "type": "over_complete", "matchId": match_id,
            "innings": innings, "over": over,
            "runs": over_runs, "bucket": bucket_for_runs(over_runs),
        })

    await hub.broadcast(match_id, ball)

    # Optional LLM commentary upgrade runs off the hot path (feed already got
    # the deterministic line above).
    asyncio.create_task(_upgrade_commentary(match_id, seq, dict(ball), dict(state)))
    return ball


async def _upgrade_commentary(match_id: str, seq: int, ball: Dict[str, Any], state: Dict[str, Any]) -> None:
    try:
        cfg = _llm_config()
        if not cfg:
            return
        # run blocking LLM call in thread
        text = await asyncio.to_thread(generate_commentary_llm_only, ball, state)
        if text:
            conn = db()
            conn.execute("UPDATE balls SET commentary=? WHERE match_id=? AND seq=?", (text, match_id, seq))
            conn.close()
            await hub.broadcast(match_id, {"type": "commentary", "matchId": match_id, "seq": seq, "commentary": text})
    except Exception:
        return


def generate_commentary_llm_only(ball: Dict[str, Any], state: Dict[str, Any]) -> Optional[str]:
    cfg = _llm_config()
    if not cfg:
        return None
    system = (
        "You are a cricket commentator. Write exactly ONE short line of commentary. "
        "Use ONLY the facts provided. Do NOT invent any numbers, names, or events not in the facts. "
        "Do NOT mention players not named. Keep it under 25 words."
    )
    facts = (
        f"batsman={ball['batsman']}, bowler={ball['bowler']}, runs_off_bat={ball['runsOffBat']}, extras={ball['extras']}, extra_type={ball.get('extraType')}, "
        f"wicket={ball['wicket']}, wicket_type={ball.get('wicketType')}, total_runs={ball['totalRuns']}, total_wickets={ball['totalWickets']}, "
        f"over={ball['overNumber']}, innings={ball['innings']}, batting_team={state.get('battingTeam')}, bowling_team={state.get('bowlingTeam')}"
    )
    return _call_llm(system, "Facts: " + facts + "\nCommentary:", max_tokens=60)

# ------------------------- WebSocket hub -------------------------

@dataclass
class WSClient:
    writer: asyncio.StreamWriter
    match_id: str
    send_q: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=500))
    closed: bool = False


class Hub:
    def __init__(self) -> None:
        self.clients: Dict[str, List[WSClient]] = {}
        self._lock = asyncio.Lock()

    async def add(self, match_id: str, client: WSClient) -> None:
        async with self._lock:
            self.clients.setdefault(match_id, []).append(client)

    async def remove(self, match_id: str, client: WSClient) -> None:
        async with self._lock:
            arr = self.clients.get(match_id, [])
            if client in arr:
                arr.remove(client)

    async def broadcast(self, match_id: str, message: Dict[str, Any]) -> None:
        data = json_dumps(message)
        async with self._lock:
            targets = list(self.clients.get(match_id, []))
        for c in targets:
            if c.closed:
                continue
            try:
                if c.send_q.full():
                    # drop oldest to keep up (shouldn't happen in normal use)
                    try:
                        c.send_q.get_nowait()
                    except Exception:
                        pass
                c.send_q.put_nowait(data)
            except Exception:
                c.closed = True


hub = Hub()


async def ws_send_text(writer: asyncio.StreamWriter, text: str) -> None:
    data = text.encode()
    header = bytearray()
    header.append(0x81)  # FIN + text
    length = len(data)
    if length < 126:
        header.append(length)
    elif length < (1 << 16):
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    writer.write(bytes(header) + data)
    await writer.drain()


async def ws_send_pong(writer: asyncio.StreamWriter, payload: bytes = b"") -> None:
    header = bytearray([0x8A])
    length = len(payload)
    if length < 126:
        header.append(length)
    else:
        header.append(126)
        header.extend(struct.pack("!H", length))
    writer.write(bytes(header) + payload)
    await writer.drain()


async def ws_recv(reader: asyncio.StreamReader) -> Optional[Tuple[int, bytes]]:
    # returns (opcode, payload) or None if closed
    head = await reader.readexactly(2)
    b1, b2 = head[0], head[1]
    opcode = b1 & 0x0F
    masked = (b2 & 0x80) != 0
    length = b2 & 0x7F
    if length == 126:
        (length,) = struct.unpack("!H", await reader.readexactly(2))
    elif length == 127:
        (length,) = struct.unpack("!Q", await reader.readexactly(8))
    mask_key = await reader.readexactly(4) if masked else b""
    payload = await reader.readexactly(length) if length else b""
    if masked:
        payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return opcode, payload


async def ws_client_sender(client: WSClient) -> None:
    try:
        while not client.closed:
            msg = await client.send_q.get()
            await ws_send_text(client.writer, msg)
    except Exception:
        client.closed = True


async def handle_ws(match_id: str, since: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    client = WSClient(writer=writer, match_id=match_id)
    await hub.add(match_id, client)
    sender: Optional[asyncio.Task] = None
    try:
        # Replay missed balls in order BEFORE starting the live sender task, so
        # live broadcasts queued during the replay are delivered only after it.
        missed = get_balls_since(match_id, since)
        for ball in missed:
            msg = dict(ball)
            msg["type"] = "ball"
            msg["replay"] = True
            msg["state"] = compute_score_state(match_id, ball["seq"])
            await ws_send_text(writer, json_dumps(msg))
        # hello/state snapshot (latestSeq lets clients detect a wiped/reset demo)
        latest = last_ball_row(match_id)
        await ws_send_text(writer, json_dumps({
            "type": "hello", "matchId": match_id, "since": since,
            "latestSeq": latest["seq"] if latest else 0,
            "state": compute_score_state(match_id),
        }))
        sender = asyncio.create_task(ws_client_sender(client))
        # read loop (handle ping/close)
        while not client.closed:
            try:
                op_payload = await ws_recv(reader)
            except asyncio.IncompleteReadError:
                break
            if op_payload is None:
                break
            opcode, payload = op_payload
            if opcode == 0x8:  # close
                break
            elif opcode == 0x9:  # ping
                await ws_send_pong(writer, payload)
            elif opcode == 0xA:  # pong
                continue
            else:
                # ignore client messages (chat goes via REST for contract simplicity)
                continue
    finally:
        client.closed = True
        if sender is not None:
            sender.cancel()
        await hub.remove(match_id, client)
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass

# ------------------------- HTTP server -------------------------

def cors_headers() -> Dict[str, str]:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type,Authorization",
    }


def http_response(status: int, body: bytes, content_type: str = "application/json", extra: Optional[Dict[str, str]] = None) -> bytes:
    reason = HTTPStatus(status).phrase
    headers = {
        "Content-Type": content_type,
        "Content-Length": str(len(body)),
        "Connection": "close",
        **cors_headers(),
    }
    if extra:
        headers.update(extra)
    lines = [f"HTTP/1.1 {status} {reason}\r\n"]
    for k, v in headers.items():
        lines.append(f"{k}: {v}\r\n")
    lines.append("\r\n")
    return "".join(lines).encode() + body


def json_response(status: int, obj: Any, extra: Optional[Dict[str, str]] = None) -> bytes:
    return http_response(status, json_dumps(obj).encode(), "application/json", extra)


async def read_http_request(reader: asyncio.StreamReader) -> Optional[Dict[str, Any]]:
    try:
        header_data = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=30)
    except Exception:
        return None
    header_text = header_data.decode("iso-8859-1")
    lines = header_text.split("\r\n")
    request_line = lines[0]
    parts = request_line.split(" ")
    if len(parts) < 3:
        return None
    method, target, version = parts[0], parts[1], parts[2]
    headers: Dict[str, str] = {}
    for line in lines[1:]:
        if not line:
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    content_length = int(headers.get("content-length", "0") or "0")
    body = b""
    if content_length > 0:
        body = await asyncio.wait_for(reader.readexactly(content_length), timeout=30)
    return {"method": method.upper(), "target": target, "version": version, "headers": headers, "body": body}


def get_bearer(headers: Dict[str, str]) -> Optional[Dict[str, Any]]:
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return verify_token(auth[7:].strip())
    return None


def require_auth(headers: Dict[str, str]) -> Tuple[Optional[Dict[str, Any]], Optional[bytes]]:
    payload = get_bearer(headers)
    if not payload:
        return None, json_response(401, {"error": "Unauthorized"})
    user = get_user_by_id(int(payload["uid"]))
    if not user:
        return None, json_response(401, {"error": "Unauthorized"})
    return {"id": user["id"], "email": user["email"], "name": user["name"], "role": user["role"]}, None


def parse_json_body(body: bytes) -> Tuple[Optional[Dict[str, Any]], Optional[bytes]]:
    if not body:
        return {}, None
    try:
        obj = json.loads(body.decode())
        if not isinstance(obj, dict):
            return None, json_response(400, {"error": "JSON body must be an object"})
        return obj, None
    except Exception:
        return None, json_response(400, {"error": "Invalid JSON"})


def route_match(path: str, pattern: str) -> Optional[Dict[str, str]]:
    # pattern like /api/matches/:id/balls
    pa = path.strip("/").split("/")
    pr = pattern.strip("/").split("/")
    if len(pa) != len(pr):
        return None
    out = {}
    for a, b in zip(pa, pr):
        if b.startswith(":"):
            out[b[1:]] = a
        elif a != b:
            return None
    return out


async def handle_http(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    peer = writer.get_extra_info("peername")
    try:
        req = await read_http_request(reader)
        if not req:
            writer.close()
            await writer.wait_closed()
            return
        method = req["method"]
        target = req["target"]
        parsed = urlparse(target)
        path = parsed.path
        qs = parse_qs(parsed.query)
        headers = req["headers"]
        body = req["body"]

        # CORS preflight
        if method == "OPTIONS":
            resp = http_response(204, b"", "text/plain")
            writer.write(resp)
            await writer.drain()
            writer.close()
            await writer.wait_closed()
            return

        # WebSocket upgrade
        if path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
            await handle_ws_upgrade(req, reader, writer, qs)
            return

        # health
        if method == "GET" and path == "/api/health":
            await send(writer, json_response(200, {"status": "ok"}))
            return

        # auth
        if method == "POST" and path == "/api/auth/signup":
            data, err = parse_json_body(body)
            if err: await send(writer, err); return
            email = (data.get("email") or "").strip().lower()
            password = data.get("password") or ""
            name = (data.get("name") or "").strip()
            if not email or "@" not in email:
                await send(writer, json_response(400, {"error": "Valid email required"})); return
            if len(password) < 6:
                await send(writer, json_response(400, {"error": "Password must be at least 6 characters"})); return
            if not name:
                await send(writer, json_response(400, {"error": "Name required"})); return
            if get_user_by_email(email):
                await send(writer, json_response(409, {"error": "Email already registered"})); return
            conn = db()
            cur = conn.execute(
                "INSERT INTO users(email,password_hash,name,role,created_at) VALUES(?,?,?,?,?)",
                (email, hash_password(password), name, "fan", utc_iso()),
            )
            user = conn.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
            conn.close()
            token = make_token(user)
            await send(writer, json_response(201, {"token": token, "user": public_user(user)}))
            return

        if method == "POST" and path == "/api/auth/login":
            data, err = parse_json_body(body)
            if err: await send(writer, err); return
            email = (data.get("email") or "").strip().lower()
            password = data.get("password") or ""
            user = get_user_by_email(email)
            if not user or not verify_password(password, user["password_hash"]):
                await send(writer, json_response(401, {"error": "Invalid email or password"})); return
            token = make_token(user)
            await send(writer, json_response(200, {"token": token, "user": public_user(user)}))
            return

        if method == "GET" and path == "/api/auth/me":
            auth, err = require_auth(headers)
            if err: await send(writer, err); return
            await send(writer, json_response(200, {"user": auth}))
            return

        if method == "GET" and path == "/api/me/stats":
            auth, err = require_auth(headers)
            if err: await send(writer, err); return
            stats = get_user_stats(auth["id"])
            if not stats:
                await send(writer, json_response(404, {"error": "User not found"})); return
            await send(writer, json_response(200, stats))
            return

        if method == "POST" and path == "/api/contact":
            data, err = parse_json_body(body)
            if err: await send(writer, err); return
            name = str(data.get("name") or "").strip()
            email = str(data.get("email") or "").strip().lower()
            message = str(data.get("message") or "").strip()
            if not name or len(name) > 80:
                await send(writer, json_response(400, {"error": "Name is required (max 80 characters)"})); return
            if "@" not in email or "." not in email.split("@")[-1] or len(email) > 160:
                await send(writer, json_response(400, {"error": "A valid email address is required"})); return
            if len(message) < 5:
                await send(writer, json_response(400, {"error": "Message must be at least 5 characters"})); return
            if len(message) > 2000:
                await send(writer, json_response(400, {"error": "Message must be 2000 characters or fewer"})); return
            msg_id = save_contact_message(name, email, message)
            await send(writer, json_response(201, {"ok": True, "id": msg_id, "message": "Thanks — your message has been received."}))
            return

        # matches
        if method == "GET" and path == "/api/matches":
            await send(writer, json_response(200, {"matches": list_matches()}))
            return

        m = route_match(path, "/api/matches/:id")
        if method == "GET" and m:
            match = get_match(m["id"])
            if not match:
                await send(writer, json_response(404, {"error": "Match not found"})); return
            summary = scorecard_summary(m["id"])
            await send(writer, json_response(200, {"match": summary}))
            return

        m = route_match(path, "/api/matches/:id/balls")
        if method == "GET" and m:
            match = get_match(m["id"])
            if not match:
                await send(writer, json_response(404, {"error": "Match not found"})); return
            since_raw = (qs.get("since") or ["-1"])[0]
            try:
                since = int(since_raw)
            except Exception:
                since = -1
            balls = get_balls_since(m["id"], since)
            await send(writer, json_response(200, {"balls": balls}))
            return

        m = route_match(path, "/api/matches/:id/predictions")
        if method == "POST" and m:
            auth, err = require_auth(headers)
            if err: await send(writer, err); return
            match = get_match(m["id"])
            if not match:
                await send(writer, json_response(404, {"error": "Match not found"})); return
            data, err = parse_json_body(body)
            if err: await send(writer, err); return
            bucket = (data.get("bucket") or "").strip()
            try:
                innings = int(data.get("innings"))
                over = int(data.get("over"))
            except Exception:
                await send(writer, json_response(400, {"error": "innings and over must be integers"})); return
            if bucket not in BUCKETS:
                await send(writer, json_response(400, {"error": "bucket must be one of 0-5, 6-10, 11+"})); return
            if innings < 1 or over < 0:
                await send(writer, json_response(400, {"error": "Invalid innings/over"})); return
            # must be for current or future over only; lock when over starts
            if over_is_locked(m["id"], innings, over):
                await send(writer, json_response(409, {"error": "Predictions are locked: over has already started"})); return
            # optional: don't allow predicting far-future overs beyond next over
            state = compute_score_state(m["id"])
            # determine next over number for current innings
            if innings != state["innings"]:
                # allow next innings over 0 only in simple case
                pass
            conn = db()
            try:
                conn.execute(
                    "INSERT INTO predictions(match_id,user_id,innings,over,bucket,status,created_at) VALUES(?,?,?,?,?,?,?)",
                    (m["id"], auth["id"], innings, over, bucket, "locked", utc_iso()),
                )
                conn.close()
            except sqlite3.IntegrityError:
                conn.close()
                await send(writer, json_response(409, {"error": "You already have a prediction for this over"})); return
            await hub.broadcast(m["id"], {"type": "prediction", "matchId": m["id"], "userId": auth["id"], "userName": auth["name"], "innings": innings, "over": over})
            await send(writer, json_response(201, {"ok": True, "prediction": {"innings": innings, "over": over, "bucket": bucket, "status": "locked"}}))
            return

        if method == "GET" and m:
            # already handled above
            pass

        m = route_match(path, "/api/matches/:id/predictions/me")
        if method == "GET" and m:
            auth, err = require_auth(headers)
            if err: await send(writer, err); return
            await send(writer, json_response(200, {"predictions": get_user_predictions(m["id"], auth["id"])}))
            return

        m = route_match(path, "/api/matches/:id/leaderboard")
        if method == "GET" and m:
            match = get_match(m["id"])
            if not match:
                await send(writer, json_response(404, {"error": "Match not found"})); return
            await send(writer, json_response(200, {"leaderboard": get_leaderboard(m["id"])}))
            return

        m = route_match(path, "/api/matches/:id/scorecard")
        if method == "GET" and m:
            sc = compute_scorecard(m["id"])
            if not sc:
                await send(writer, json_response(404, {"error": "Match not found"})); return
            await send(writer, json_response(200, sc))
            return

        m = route_match(path, "/api/matches/:id/insights")
        if method == "GET" and m:
            insights = compute_insights(m["id"])
            if not insights:
                await send(writer, json_response(404, {"error": "Match not found"})); return
            await send(writer, json_response(200, insights))
            return

        m = route_match(path, "/api/matches/:id/chat")
        if method == "GET" and m:
            match = get_match(m["id"])
            if not match:
                await send(writer, json_response(404, {"error": "Match not found"})); return
            await send(writer, json_response(200, {"messages": list_chat(m["id"])}))
            return
        if method == "POST" and m:
            auth, err = require_auth(headers)
            if err: await send(writer, err); return
            match = get_match(m["id"])
            if not match:
                await send(writer, json_response(404, {"error": "Match not found"})); return
            data, err = parse_json_body(body)
            if err: await send(writer, err); return
            text = (data.get("text") or "").strip()
            ok, reason = moderate_text(text)
            if not ok:
                await send(writer, json_response(422, {"error": reason}))
                return
            allowed, retry_after = check_rate_limit(m["id"], auth["id"])
            if not allowed:
                await send(writer, json_response(429, {"error": f"Rate limit exceeded. Try again in {retry_after}s."}, {"Retry-After": str(retry_after)}))
                return
            msg = save_chat(m["id"], auth["id"], auth["name"], text)
            msg["type"] = "chat"
            await hub.broadcast(m["id"], msg)
            await send(writer, json_response(201, {"message": msg}))
            return

        m = route_match(path, "/api/matches/:id/ask")
        if method == "POST" and m:
            match = get_match(m["id"])
            if not match:
                await send(writer, json_response(404, {"error": "Match not found"})); return
            data, err = parse_json_body(body)
            if err: await send(writer, err); return
            question = (data.get("question") or "").strip()
            if not question:
                await send(writer, json_response(400, {"error": "question is required"})); return
            # run in thread to avoid blocking event loop on LLM
            answer = await asyncio.to_thread(answer_question, m["id"], question)
            await send(writer, json_response(200, {"answer": answer}))
            return

        m = route_match(path, "/api/matches/:id/simulate")
        if method == "POST" and m:
            auth, err = require_auth(headers)
            if err: await send(writer, err); return
            if auth["role"] != "admin":
                await send(writer, json_response(403, {"error": "Admin only"})); return
            match = get_match(m["id"])
            if not match:
                await send(writer, json_response(404, {"error": "Match not found"})); return
            data, err = parse_json_body(body)
            if err: await send(writer, err); return
            action = (data.get("action") or "start").strip().lower()
            if action == "start":
                started = await start_simulator(m["id"])
                await send(writer, json_response(200, {"ok": True, "simulator": "started" if started else "already_running"}))
                return
            if action == "one":
                ball = await simulate_one_ball(m["id"])
                await send(writer, json_response(200, {"ok": True, "ball": ball}))
                return
            if action == "stop":
                t = _sim_tasks.get(m["id"])
                if t and not t.done():
                    t.cancel()
                await send(writer, json_response(200, {"ok": True, "simulator": "stopped"}))
                return
            await send(writer, json_response(400, {"error": "action must be start|one|stop"}))
            return

        # static files
        if method == "GET":
            await serve_static(path, writer)
            return

        await send(writer, json_response(404, {"error": "Not found"}))
    except Exception as e:
        try:
            await send(writer, json_response(500, {"error": "Internal server error", "detail": str(e)}))
        except Exception:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass


async def send(writer: asyncio.StreamWriter, resp: bytes) -> None:
    writer.write(resp)
    await writer.drain()
    try:
        writer.close()
        await writer.wait_closed()
    except Exception:
        pass


async def handle_ws_upgrade(req: Dict[str, Any], reader: asyncio.StreamReader, writer: asyncio.StreamWriter, qs: Dict[str, List[str]]) -> None:
    headers = req["headers"]
    key = headers.get("sec-websocket-key")
    if not key:
        await send(writer, json_response(400, {"error": "Missing Sec-WebSocket-Key"}))
        return
    match_id = (qs.get("matchId") or [""])[0]
    since_raw = (qs.get("since") or ["-1"])[0]
    try:
        since = int(since_raw)
    except Exception:
        since = -1
    match = get_match(match_id)
    if not match:
        await send(writer, json_response(404, {"error": "Match not found"}))
        return
    accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
    resp = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n"
        "\r\n"
    )
    writer.write(resp.encode())
    await writer.drain()
    await handle_ws(match_id, since, reader, writer)


async def serve_static(path: str, writer: asyncio.StreamWriter) -> None:
    if path == "/":
        path = "/index.html"
    # prevent traversal
    safe = os.path.normpath(path.lstrip("/"))
    if safe.startswith(".."):
        await send(writer, json_response(403, {"error": "Forbidden"}))
        return
    file_path = os.path.join(PUBLIC_DIR, safe)
    base = os.path.basename(safe)
    # clean URLs: /stats -> stats.html
    if not os.path.isfile(file_path) and "." not in base:
        html_candidate = file_path + ".html"
        if os.path.isfile(html_candidate):
            file_path = html_candidate
    if not os.path.isfile(file_path):
        # Extension-less paths fall back to the home page; missing assets 404.
        index_path = os.path.join(PUBLIC_DIR, "index.html")
        if "." not in base and os.path.isfile(index_path):
            file_path = index_path
        else:
            await send(writer, json_response(404, {"error": "Not found"}))
            return
    ext = os.path.splitext(file_path)[1].lower()
    ctype = {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".json": "application/json",
        ".webmanifest": "application/manifest+json; charset=utf-8",
        ".png": "image/png",
        ".svg": "image/svg+xml",
        ".ico": "image/x-icon",
        ".txt": "text/plain; charset=utf-8",
        ".xml": "application/xml; charset=utf-8",
    }.get(ext, "application/octet-stream")
    with open(file_path, "rb") as f:
        data = f.read()
    await send(writer, http_response(200, data, ctype))


async def main() -> None:
    init_db()
    # ensure demo simulator running
    await start_simulator("demo")
    server = await asyncio.start_server(handle_http, HOST, PORT)
    addrs = ", ".join(str(sock.getsockname()) for sock in server.sockets or [])
    print(f"Krikbuzz Live running on http://{HOST}:{PORT} ({addrs})")
    print(f"Demo match: http://localhost:{PORT}/?match=demo")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
