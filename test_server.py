import json
import asyncio
import unittest
import time
from unittest.mock import patch
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed
import os
os.environ.setdefault("FIREBASE_PROJECT_ID", "demo-refire")
import server


class MatchTest(unittest.IsolatedAsyncioTestCase):
    async def test_duel(self):
        async with server.serve(server.play, "127.0.0.1", 0, process_request=server.health) as service:
            url = f"ws://127.0.0.1:{service.sockets[0].getsockname()[1]}/v1/play"
            async with connect(url) as bad:
                await bad.send('{"op":"create"}')
                self.assertEqual(json.loads(await bad.recv()), {"op": "error", "code": 4001})
                with self.assertRaises(ConnectionClosed):
                    await bad.recv()
                self.assertEqual(bad.close_code, 4001)
            ticker = asyncio.create_task(server.tick())
            try:
                with patch.object(server, "verify", lambda t: (t, time.time()+30)):
                    async with connect(url) as a, connect(url) as b:
                        await a.send('{"op":"create","token":"a.b.c"}')
                        first = json.loads(await a.recv())
                        await b.send(json.dumps(dict(op="join", code=first["code"], token="x.y.z")))
                        self.assertEqual(json.loads(await b.recv())["slot"], 2)
                        await b.send('{"op":"move","x":0,"z":1,"yaw":3.14,"hp":5000}')
                        await asyncio.sleep(.15)
                        state = json.loads(await a.recv())
                        self.assertEqual(state["players"][1][4], 200)
                        self.assertGreater(state["players"][1][2], -6)
                        for _ in range(8):
                            await a.send('{"op":"fire","damage":9999}')
                            await a.send('{"op":"fire"}')
                            await asyncio.sleep(.2)
                        async with asyncio.timeout(3):
                            for client in [a,b]:
                                first_hit = None
                                while True:
                                    state = json.loads(await client.recv())
                                    hp = state["players"][1][4]
                                    if hp < 200 and first_hit is None:
                                        first_hit = hp
                                    if state["winner"]:
                                        self.assertEqual(first_hit, 174)
                                        self.assertEqual(state["winner"], 1)
                                        self.assertEqual(hp, 0)
                                        break
                    await asyncio.sleep(.1)
                    self.assertFalse(server.sessions)
                    self.assertFalse(server.rooms)
            finally:
                ticker.cancel()
