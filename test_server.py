import asyncio,json,os,time,unittest
from unittest.mock import patch
from contextlib import AsyncExitStack
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed
os.environ.setdefault("FIREBASE_PROJECT_ID","demo")
import server as s

async def receive(ws,op):
    async with asyncio.timeout(10):
        while True:
            m=json.loads(await ws.recv())
            if m["op"]==op:return m

class Tests(unittest.IsolatedAsyncioTestCase):
    def test_bots(self):
        class Socket:
            transport=type("T",(),{"get_write_buffer_size":lambda self:0})()
        with patch.object(s,"broadcast"):
            r=s.Match("ranked",0)
            p=r.add(Socket(),"A")
            r.tick(29.99)
            self.assertFalse(r.started)
            r.tick(30)
            self.assertEqual(len(r.live),45)
            self.assertEqual(r.humans,1)
            p.stage=0
            for i in range(2900):
                p.last=30+i*.125
                r.tick(p.last)
                if r.done:break
            self.assertTrue(r.done)
    async def test_full(self):
        s.rooms.clear()
        async with AsyncExitStack() as stack:
            service=await stack.enter_async_context(s.serve(s.play,"127.0.0.1",0,process_request=s.health))
            url=f"ws://127.0.0.1:{service.sockets[0].getsockname()[1]}/v2/br"
            async with connect(url) as bad:
                await bad.send('{}')
                self.assertEqual(json.loads(await bad.recv())["code"],4001)
                with self.assertRaises(ConnectionClosed):await bad.recv()
                self.assertEqual(bad.close_code,4001)
            stack.enter_context(patch.object(s,"verify",lambda t:(t,time.time()+600)))
            ticker=asyncio.create_task(s.tick())
            stack.callback(ticker.cancel)
            async def client(i):
                ws=await stack.enter_async_context(connect(url))
                await ws.send(json.dumps(dict(op="queue",token=f"a.{i}.c",mode="ranked" if i==45 else "casual")))
                return ws
            sockets=await asyncio.gather(*(client(i) for i in range(46)))
            starts=await asyncio.gather(*(receive(w,"start") for w in sockets[:45]))
            self.assertEqual(len(set(m["slot"] for m in starts)),45)
            self.assertEqual(starts[0]["humans"],45)
            self.assertEqual((await receive(sockets[-1],"queue"))["count"],1)
            for i,w in enumerate(sockets[:45]):
                await w.send(json.dumps(dict(op="move",a=[0,0,-i,0,0,6,0,0,0,0])))
            await asyncio.sleep(.35)
            a,b=sockets[:2]
            for _ in range(2):
                await a.send(json.dumps(dict(op="fire",id=starts[1]["slot"],head=True,damage=30000)))
                self.assertEqual((await receive(a,"hit"))["amount"],196 if _==0 else 4)
                if not _:await asyncio.sleep(.95)
            self.assertEqual((await receive(b,"end"))["place"],45)
            self.assertEqual(len(s.sessions),46)
            await asyncio.gather(*(w.close() for w in sockets))
        self.assertFalse(s.sessions)
