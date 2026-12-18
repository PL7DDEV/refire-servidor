"""ReFIRE: salas privadas de teste. Sem recompensas ou escrita no Firebase."""
import asyncio
import json
import math
import os
import secrets
import time
from dataclasses import dataclass, field

import jwt
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

PROJECT = os.environ["FIREBASE_PROJECT_ID"]
KEYS = jwt.PyJWKClient(
    "https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com",
    timeout=6,
)
rooms = {}
sessions = set()
auth_slots = asyncio.Semaphore(4)


def verify(token):
    key = KEYS.get_signing_key_from_jwt(token).key
    claims = jwt.decode(token, key, algorithms=["RS256"], audience=PROJECT,
                        issuer="https://securetoken.google.com/" + PROJECT,
                        options={"require": ["exp", "iat", "sub", "auth_time"]})
    if not 0 < len(claims["sub"]) <= 128 or claims["auth_time"] > time.time():
        raise ValueError("identity")
    return claims["sub"], claims["exp"]


def health(ws, request):
    if request.path in ("/", "/healthz"):
        return ws.respond(200, "ReFIRE online v1\n")
    if request.path != "/v1/play":
        return ws.respond(404, "Not found\n")


@dataclass
class Player:
    ws: object
    slot: int
    z: float
    yaw: float
    x: float = 0
    hp: int = 200
    dx: float = 0
    dz: float = 0
    last_input: float = 0
    next_shot: float = 0


@dataclass
class Room:
    players: dict = field(default_factory=dict)
    winner: int = 0
    started: bool = False

    def step(self, now):
        if not self.started or self.winner:
            return
        for p in self.players.values():
            if now - p.last_input > .3:
                continue
            distance = .25 / max(1, math.hypot(p.dx, p.dz))
            p.x = max(-9, min(9, p.x + p.dx * distance))
            p.z = max(-11, min(11, p.z + p.dz * distance))

    def action(self, p, msg, now):
        if self.winner or not self.started:
            return
        if msg.get("op") == "move":
            values = [msg.get(k) for k in ("x", "z", "yaw")]
            if all(type(v) in (float, int) and -100 <= v <= 100 for v in values):
                p.dx, p.dz, p.yaw = values
                p.last_input = now
        elif msg.get("op") == "fire" and now >= p.next_shot:
            p.next_shot = now + .16
            other = self.players[3-p.slot]
            x, z = other.x-p.x, other.z-p.z
            c, s = math.cos(p.yaw), math.sin(p.yaw)
            if -s*x-c*z > 0 and abs(c*x-s*z) <= .4:
                other.hp = max(0, other.hp-26)
                if not other.hp:
                    self.winner = p.slot

    def state(self):
        return json.dumps({"op": "state", "winner": self.winner, "started": self.started,
                           "players": [[p.slot, round(p.x, 3), round(p.z, 3),
                                       round(p.yaw, 4), p.hp] for p in self.players.values()]},
                          separators=(",", ":"))


async def tick():
    while True:
        await asyncio.sleep(.05)
        for room in list(rooms.values()):
            room.step(time.monotonic())
            if not room.started:
                continue
            packet = room.state()
            for player in list(room.players.values()):
                if player.ws.transport.get_write_buffer_size() < 32768:
                    try:
                        await player.ws.send(packet)
                    except ConnectionClosed:
                        pass


def parse(raw):
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("packet")
    return data


async def play(ws):
    try:
        hello = parse(await asyncio.wait_for(ws.recv(), 10))
        token = hello.pop("token", None)
        if not isinstance(token, str) or token.count(".") != 2:
            raise ValueError("missing token")
        async with auth_slots:
            uid, exp = await asyncio.to_thread(verify, token)
    except Exception:
        await ws.send('{"op":"error","code":4001}')
        await ws.close(4001, "Login necessario")
        return
    if uid in sessions or len(sessions) >= 32:
        await ws.close(4002, "Sessao indisponivel")
        return
    op, code = hello.get("op"), hello.get("code")
    if op == "create":
        code = secrets.token_hex(4).upper()
        while code in rooms:
            code = secrets.token_hex(4).upper()
        rooms[code] = Room()
    elif (op != "join" or not isinstance(code, str) or code not in rooms
          or rooms[code].started):
        await ws.close(4003, "Sala indisponivel")
        return
    room = rooms[code]
    slot = len(room.players)+1
    p = Player(ws, slot, 6 if slot == 1 else -6, 0 if slot == 1 else math.pi)
    room.players[slot] = p
    sessions.add(uid)
    room.started = slot == 2
    try:
        await ws.send(json.dumps({"op": "room", "code": code, "slot": slot}))
        window, total = time.monotonic(), 0
        async with asyncio.timeout(min(900, max(0, exp-time.time()))):
            async for raw in ws:
                now = time.monotonic()
                if now - window >= 1:
                    window, total = now, 0
                total += 1
                if total > 60:
                    await ws.close(4004, "Limite de mensagens")
                    break
                room.action(p, parse(raw), now)
    except (ConnectionClosed, TimeoutError, ValueError, RecursionError):
        pass
    finally:
        sessions.discard(uid)
        room.players.pop(slot, None)
        if rooms.get(code) is room:
            rooms.pop(code)
        if room.started and not room.winner:
            room.winner = 3-slot
        for other in list(room.players.values()):
            await other.ws.close(4005, "Sala encerrada")


async def main():
    async with serve(play, "0.0.0.0", int(os.getenv("PORT", "10000")),
                     process_request=health, max_size=8192, compression=None):
        await tick()


if __name__ == "__main__":
    asyncio.run(main())
