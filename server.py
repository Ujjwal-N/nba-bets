from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv()

from betting import Bet as BetCore
from betting import Wallet, resolve_bet
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from mpp import Challenge
from mpp.methods.tempo import ChargeIntent, tempo
from mpp.server import Mpp

app = FastAPI()

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DATA_PATH = Path(__file__).parent / "game_data.json"
BET_WINDOW_SECS = 12
BET_SCALE = 0.05

TEMPO_BIN = os.environ.get("TEMPO_BIN", os.path.expanduser("~/.local/bin/tempo"))
USDC_TOKEN = os.environ.get("USDC_TOKEN", "0x20c000000000000000000000b9537d11c60e8b50")
HOUSE_WALLET = os.environ["HOUSE_WALLET"]
MPP_SECRET_KEY = os.environ["MPP_SECRET_KEY"]

mpp_server = Mpp.create(
    method=tempo(
        chain_id=4217,
        currency=USDC_TOKEN,
        recipient=HOUSE_WALLET,
        intents={"charge": ChargeIntent()},
    ),
    realm="localhost:8000",
)

# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass
class Player:
    name: str
    wallet_address: str | None = None
    balance: float = 10.0
    ws: WebSocket | None = None


@dataclass
class BetState:
    bet_id: str
    prompt: str
    options: list[str]
    answer: str
    yes_payout: float
    no_payout: float
    resolve_after_index: int
    opened_at: float = 0.0
    picks: dict[str, str] = field(default_factory=dict)
    status: str = "open"  # open -> locked -> resolved


@dataclass
class GameState:
    q1_events: list[dict[str, Any]] = field(default_factory=list)
    players: dict[str, Player] = field(default_factory=dict)
    active_bet: BetState | None = None
    last_consumed_index: int = -1
    bet_counter: int = 0
    current_video_time: float = 0.0


state = GameState()
game_raw: dict[str, Any] = {}

# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------

audit_log: list[dict[str, Any]] = []


def log_event(event_type: str, data: dict[str, Any]) -> None:
    audit_log.append({"ts": round(time.time(), 2), "event": event_type, **data})


# ---------------------------------------------------------------------------
# Pre-seeded bets (Q1, LAL @ GSW Xmas 2024)
# after = Q1 event index that triggers the bet
# resolve = Q1 event index whose outcome resolves the bet
# odds = P(Yes), used to compute payouts
# ---------------------------------------------------------------------------

PRESEEDED_BETS: list[dict[str, Any]] = [
    {"after": 1, "resolve": 2, "prompt": "Does Steph Curry score first?", "answer": "Yes", "odds": 0.30},
    {"after": 2, "resolve": 3, "prompt": "Does LeBron answer back?", "answer": "Yes", "odds": 0.35},
    {"after": 4, "resolve": 6, "prompt": "LeBron scores again?", "answer": "Yes", "odds": 0.30},
    {"after": 7, "resolve": 11, "prompt": "Is the next score a 3-pointer?", "answer": "Yes", "odds": 0.30},
    {"after": 11, "resolve": 18, "prompt": "Does Hachimura dunk it?", "answer": "No", "odds": 0.15},
    {"after": 20, "resolve": 24, "prompt": "Next score is a 3-pointer?", "answer": "Yes", "odds": 0.30},
    {"after": 24, "resolve": 27, "prompt": "Turnover before next score?", "answer": "Yes", "odds": 0.15},
    {"after": 29, "resolve": 31, "prompt": "Does Wiggins score next?", "answer": "Yes", "odds": 0.25},
    {"after": 31, "resolve": 38, "prompt": "LeBron with a dunk?", "answer": "Yes", "odds": 0.20},
    {"after": 39, "resolve": 41, "prompt": "Next score is a 3?", "answer": "Yes", "odds": 0.30},
    {"after": 41, "resolve": 42, "prompt": "Steph Curry turnover?", "answer": "Yes", "odds": 0.12},
    {"after": 44, "resolve": 46, "prompt": "Wiggins hits a 3?", "answer": "Yes", "odds": 0.20},
    {"after": 46, "resolve": 49, "prompt": "Back-to-back 3-pointers?", "answer": "Yes", "odds": 0.15},
    {"after": 49, "resolve": 50, "prompt": "Does Cam Reddish score?", "answer": "Yes", "odds": 0.15},
    {"after": 50, "resolve": 51, "prompt": "Wiggins scores again?", "answer": "Yes", "odds": 0.25},
    {"after": 51, "resolve": 52, "prompt": "Does Dalton Knecht score?", "answer": "Yes", "odds": 0.15},
    {"after": 53, "resolve": 55, "prompt": "Reaves with the next bucket?", "answer": "Yes", "odds": 0.25},
    {"after": 55, "resolve": 56, "prompt": "Next score a free throw?", "answer": "No", "odds": 0.20},
    {"after": 57, "resolve": 61, "prompt": "Wiggins hits another 3?", "answer": "Yes", "odds": 0.20},
    {"after": 61, "resolve": 62, "prompt": "Reaves answers with a 3?", "answer": "Yes", "odds": 0.25},
    {"after": 62, "resolve": 63, "prompt": "Foul on the next play?", "answer": "Yes", "odds": 0.12},
    {"after": 64, "resolve": 65, "prompt": "LeBron scores next?", "answer": "Yes", "odds": 0.30},
    {"after": 66, "resolve": 72, "prompt": "Kuminga hits a 3?", "answer": "No", "odds": 0.20},
    {"after": 74, "resolve": 80, "prompt": "Knecht ties the game?", "answer": "Yes", "odds": 0.10},
    {"after": 80, "resolve": 81, "prompt": "Schroeder hits the buzzer beater?", "answer": "No", "odds": 0.15},
]

# ---------------------------------------------------------------------------
# Game data loading
# ---------------------------------------------------------------------------


def load_game_data() -> None:
    global game_raw
    game_raw = json.loads(DATA_PATH.read_text())
    state.q1_events = [e for e in game_raw["events"] if e["period"] == 1]
    state.active_bet = None
    state.last_consumed_index = -1
    state.bet_counter = 0
    for b in PRESEEDED_BETS:
        b["_used"] = False


def get_next_preseeded_bet(consumed_index: int, video_time: float) -> BetState | None:
    """Return the next unused bet whose trigger index has been reached."""
    for b in PRESEEDED_BETS:
        if consumed_index >= b["after"] and not b.get("_used"):
            b["_used"] = True
            state.bet_counter += 1
            odds = b["odds"]
            yes_payout = round(min((1 - odds) / odds, 10.0) * BET_SCALE, 4)
            no_payout = round(min(odds / (1 - odds), 5.0) * BET_SCALE, 4)
            return BetState(
                bet_id=f"b{state.bet_counter}",
                prompt=b["prompt"],
                options=["Yes", "No"],
                answer=b["answer"],
                yes_payout=yes_payout,
                no_payout=no_payout,
                resolve_after_index=b["resolve"],
                opened_at=video_time,
            )
    return None


# ---------------------------------------------------------------------------
# Tempo transfers (house pays winners)
# ---------------------------------------------------------------------------


async def tempo_transfer(amount: float, to_address: str) -> bool:
    """Transfer USDC from the house wallet to a player."""
    try:
        proc = await asyncio.create_subprocess_exec(
            TEMPO_BIN, "wallet", "transfer",
            f"{amount:.6f}", USDC_TOKEN, to_address,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate()
        success = proc.returncode == 0
        log_event("tempo_transfer", {
            "amount": amount, "to": to_address, "success": success,
            "stdout": stdout.decode()[:200],
        })
        return success
    except Exception as e:
        log_event("tempo_transfer_error", {"amount": amount, "to": to_address, "error": str(e)})
        return False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def broadcast(msg: dict[str, Any]) -> None:
    data = json.dumps(msg)
    for p in state.players.values():
        if p.ws:
            try:
                await p.ws.send_text(data)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# HTTP endpoints
# ---------------------------------------------------------------------------


@app.on_event("startup")
async def startup() -> None:
    load_game_data()


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(Path(__file__).parent / "index.html")


@app.get("/api/game")
async def get_game() -> JSONResponse:
    return JSONResponse(game_raw)


@app.get("/api/audit")
async def get_audit() -> JSONResponse:
    return JSONResponse(audit_log)


@app.post("/api/reset")
async def reset_game() -> JSONResponse:
    state.players.clear()
    state.current_video_time = 0.0
    audit_log.clear()
    load_game_data()
    return JSONResponse({"status": "ok", "q1_events": len(state.q1_events)})


# ---------------------------------------------------------------------------
# MPP bet endpoint (player pays USDC to place a bet)
#
# Flow:
#   1. Client POST /api/bet  (no auth)  -> 402 + WWW-Authenticate challenge
#   2. Client pays on-chain, retries with Authorization: Payment <credential>
#   3. Server verifies payment, registers pick  -> 200
# ---------------------------------------------------------------------------


@app.post("/api/bet")
async def place_bet_mpp(request: Request) -> Response:
    body = await request.json()
    bet_id = body.get("bet_id")
    pick = body.get("pick")
    player_name = body.get("player", "anon")

    bet = state.active_bet
    if not bet or bet.bet_id != bet_id or bet.status != "open":
        return JSONResponse({"error": "bet not available"}, status_code=400)
    if pick not in bet.options:
        return JSONResponse({"error": "invalid pick"}, status_code=400)
    if player_name in bet.picks:
        return JSONResponse({"error": "already picked"}, status_code=400)

    charge_amount = bet.yes_payout if pick == "Yes" else bet.no_payout
    auth_header = request.headers.get("Authorization")

    try:
        result = await mpp_server.charge(
            authorization=auth_header,
            amount=f"{charge_amount:.6f}",
            description=f"Bet: {bet.prompt} - {pick}",
        )
    except Exception as e:
        log_event("mpp_error", {"error": str(e)})
        return JSONResponse({"error": str(e)}, status_code=500)

    # No payment yet — return 402 challenge
    if isinstance(result, Challenge):
        www_auth = result.to_www_authenticate(realm="localhost:8000")
        log_event("mpp_challenge", {"bet_id": bet_id, "amount": charge_amount})
        return Response(status_code=402, headers={"WWW-Authenticate": www_auth})

    # Payment verified
    _, receipt = result
    bet.picks[player_name] = pick
    if player_name not in state.players:
        state.players[player_name] = Player(name=player_name)

    log_event("pick_mpp", {
        "bet_id": bet_id, "player": player_name, "pick": pick,
        "paid": charge_amount, "tx": str(receipt)[:200],
    })
    await broadcast({"type": "bet_picked", "bet_id": bet_id, "player": player_name, "pick": pick})
    return JSONResponse({"status": "ok", "bet_id": bet_id, "pick": pick, "paid": charge_amount})


# ---------------------------------------------------------------------------
# WebSocket (game feed, virtual bets, video sync)
# ---------------------------------------------------------------------------


@app.websocket("/ws/{player_name}")
async def ws_endpoint(ws: WebSocket, player_name: str) -> None:
    await ws.accept()

    player = state.players.get(player_name)
    if player:
        player.ws = ws
    else:
        player = Player(name=player_name, ws=ws)
        state.players[player_name] = player

    log_event("player_joined", {"player": player_name})
    await ws.send_text(json.dumps({
        "type": "welcome",
        "player": player_name,
        "home_team": game_raw.get("home_team", ""),
        "away_team": game_raw.get("away_team", ""),
        "home_full": game_raw.get("home_full", ""),
        "away_full": game_raw.get("away_full", ""),
        "balance": player.balance,
        "has_wallet": player.wallet_address is not None,
    }))

    try:
        while True:
            raw = await ws.receive_text()
            msg = json.loads(raw)
            action = msg.get("action")

            if action == "set_wallet":
                addr = msg.get("address", "").strip()
                if addr.startswith("0x") and len(addr) == 42:
                    player.wallet_address = addr
                    log_event("wallet_set", {"player": player_name, "address": addr})
                    await ws.send_text(json.dumps({"type": "wallet_set", "address": addr}))

            elif action == "video_time":
                video_time = msg.get("time", 0.0)
                if video_time < state.current_video_time - 5:
                    load_game_data()
                state.current_video_time = video_time
                await on_video_time(video_time)

            elif action == "place_bet":
                bet = state.active_bet
                pick = msg.get("pick")
                if not bet or bet.bet_id != msg.get("bet_id"):
                    continue
                if bet.status != "open" or player_name in bet.picks or pick not in bet.options:
                    continue
                bet.picks[player_name] = pick
                log_event("pick", {"bet_id": bet.bet_id, "player": player_name, "pick": pick})
                await broadcast({"type": "bet_picked", "bet_id": bet.bet_id, "player": player_name, "pick": pick})

    except WebSocketDisconnect:
        if player.ws is ws:
            player.ws = None
        log_event("player_left", {"player": player_name})


# ---------------------------------------------------------------------------
# Game engine (video-synced PBP → bet lifecycle)
# ---------------------------------------------------------------------------


async def on_video_time(video_time: float) -> None:
    q1 = state.q1_events

    # Advance consumed index based on video position
    new_consumed = state.last_consumed_index
    for i in range(state.last_consumed_index + 1, len(q1)):
        offset = q1[i].get("video_offset")
        if offset is not None and video_time >= offset:
            new_consumed = i
        else:
            break

    # No new events — just check if bet window expired
    if new_consumed == state.last_consumed_index:
        bet = state.active_bet
        if bet and bet.status == "open" and video_time >= bet.opened_at + BET_WINDOW_SECS:
            bet.status = "locked"
            await broadcast({"type": "bet_locked", "bet_id": bet.bet_id})
        return

    state.last_consumed_index = new_consumed
    bet = state.active_bet

    # Lock if window expired
    if bet and bet.status == "open" and video_time >= bet.opened_at + BET_WINDOW_SECS:
        bet.status = "locked"
        await broadcast({"type": "bet_locked", "bet_id": bet.bet_id})

    # Resolve if the answer event has been consumed
    if bet and bet.status in ("open", "locked") and new_consumed >= bet.resolve_after_index:
        if bet.status == "open":
            bet.status = "locked"
            await broadcast({"type": "bet_locked", "bet_id": bet.bet_id})

        bet.status = "resolved"
        bet_core = BetCore(
            bet_id=bet.bet_id, prompt=bet.prompt, answer=bet.answer,
            yes_payout=bet.yes_payout, no_payout=bet.no_payout,
            picks=dict(bet.picks),
        )
        wallets = {name: Wallet(name, p.balance) for name, p in state.players.items()}
        player_results = resolve_bet(bet_core, wallets)
        for name, w in wallets.items():
            state.players[name].balance = w.balance

        balances = {p.name: round(p.balance, 4) for p in state.players.values()}
        rounded_results = {k: round(v, 4) for k, v in player_results.items()}
        log_event("bet_resolved", {
            "bet_id": bet.bet_id, "prompt": bet.prompt, "answer": bet.answer,
            "picks": dict(bet.picks), "results": rounded_results, "balances": balances,
        })

        # Pay winners via Tempo
        tempo_status: dict[str, str] = {}
        for pname, change in player_results.items():
            player = state.players.get(pname)
            if change > 0 and player and player.wallet_address:
                ok = await tempo_transfer(change, player.wallet_address)
                tempo_status[pname] = "sent" if ok else "failed"

        await broadcast({
            "type": "bet_resolved",
            "bet_id": bet.bet_id, "answer": bet.answer,
            "picks": bet.picks, "balances": balances,
            "player_results": rounded_results, "tempo_status": tempo_status,
        })
        state.active_bet = None

    # Open next bet
    if state.active_bet is None:
        new_bet = get_next_preseeded_bet(new_consumed, video_time)
        if new_bet:
            state.active_bet = new_bet
            log_event("bet_open", {
                "bet_id": new_bet.bet_id, "prompt": new_bet.prompt,
                "answer": new_bet.answer,
                "yes_payout": new_bet.yes_payout, "no_payout": new_bet.no_payout,
            })
            await broadcast({
                "type": "bet_open",
                "bet_id": new_bet.bet_id, "prompt": new_bet.prompt,
                "options": new_bet.options,
                "yes_payout": new_bet.yes_payout, "no_payout": new_bet.no_payout,
                "opened_at": video_time, "deadline": video_time + BET_WINDOW_SECS,
            })
