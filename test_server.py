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
        s.auth_slots=asyncio.Semaphore(4)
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
            await a.send(json.dumps(dict(op="ping",seq=54)))
            self.assertEqual(await receive(a,"pong"),{"op":"pong","seq":54})
            for _ in range(2):
                await a.send(json.dumps(dict(op="fire",id=starts[1]["slot"],head=True,damage=30000)))
                self.assertEqual((await receive(a,"hit"))["amount"],196 if _==0 else 4)
                if not _:await asyncio.sleep(.95)
            self.assertEqual((await receive(b,"end"))["place"],45)
            self.assertEqual(len(s.sessions),46)
            await asyncio.gather(*(w.close() for w in sockets))
        self.assertFalse(s.sessions)

class TeamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        s.auth_slots=asyncio.Semaphore(4)
        s.rooms.clear()
        s.waiting.clear()
        self.stack=AsyncExitStack()
        self.addAsyncCleanup(self.stack.aclose)
        service=await self.stack.enter_async_context(s.serve(s.play,"127.0.0.1",0,process_request=s.health))
        self.url=f"ws://127.0.0.1:{service.sockets[0].getsockname()[1]}/v2/br"
        self.stack.enter_context(patch.object(s,"verify",lambda t:(t.split('.')[1],time.time()+600)))
        self.stack.callback(asyncio.create_task(s.tick()).cancel)

    async def client(self,i,width,party=None):
        ws=await self.stack.enter_async_context(connect(self.url))
        await ws.send(json.dumps(dict(op="queue",mode="ranked",width=width,voice=True,token=f"x.{i}.z",
                                      party=list(map(str,party or [i])),name="P"+str(i))))
        return ws

    async def full(self,width):
        n=s.CAPACITY[width]
        w=await asyncio.gather(*(self.client(i,width,range(i//width*width,i//width*width+width)) for i in range(n)))
        data=await asyncio.gather(*(receive(ws,"start") for ws in w))
        for i,m in enumerate(data):
            expected=set(range(i//width*width,i//width*width+width))-{i}
            self.assertEqual({x["slot"] for x in m["allies"]},{data[j]["slot"] for j in expected})
        room=next(iter(s.rooms.values()))
        self.assertEqual(len(room.teams),n//width)
        p,q,enemy=[room.live[data[i]["slot"]] for i in (0,1,width)]
        room.damage(q,p,250,True)
        self.assertEqual(p.hp,200)
        room.damage(q,enemy,250,True)
        self.assertEqual(q.kills,1)
        room.eliminate(p)
        self.assertIn(p.slot,room.watch)
        for _ in range(20):
            msg=await receive(w[0],"state")
            if msg["hp"]==0:break
        self.assertEqual(room.live[msg["focus"]].team,p.team)
        for other in list(room.live.values()):
            if other.team!=p.team:room.eliminate(other)
        for ws in w[:width]:
            result=await receive(ws,"end")
            self.assertEqual(result["place"],1)
            self.assertEqual(result["team_stats"][str(q.slot)]["damage"],200)
            self.assertEqual(len(result["team_stats"]),width)
        self.assertEqual((await receive(w[width],"end"))["place"],n//width)
        await asyncio.gather(*(ws.close() for ws in w))

    async def test_duos(self):await self.full(2)
    async def test_squads(self):await self.full(4)

    async def test_cancel(self):
        a=await self.client(1,2,[1,2])
        self.assertEqual((await receive(a,"party"))["count"],1)
        self.assertFalse(s.rooms)
        b=await self.client(2,2,[2,1])
        await receive(b,"queue")
        await b.close()
        self.assertEqual((await receive(a,"error"))["code"],4006)
        self.assertFalse(s.waiting)

    async def test_fill(self):
        a=await self.client(1,2)
        b=await self.client(2,4)
        await receive(a,"queue")
        await receive(b,"queue")
        self.assertEqual(len(s.rooms),2)
        for room in s.rooms.values():room.deadline=time.monotonic()
        for ws,size in [(a,2),(b,4)]:
            info=await receive(ws,"start")
            self.assertEqual(info["humans"],1)
            self.assertEqual(len(info["allies"]),size-1)
            self.assertEqual(len(info["names"]),s.CAPACITY[size])

    async def test_voice(self):
        a,b,c,d=[await self.client(i,2) for i in range(4)]
        await receive(d,'queue')
        room=next(iter(s.rooms.values()))
        room.deadline=time.monotonic()
        first=await receive(a,"start")
        for ws in (b,c,d):await receive(ws,"start")
        await a.send(bytes(960))
        async with asyncio.timeout(2):
            msg=await b.recv()
            while not isinstance(msg,bytes):msg=await b.recv()
        self.assertEqual(msg,bytes([first["slot"]])+bytes(960))
        await b.send(json.dumps(dict(op="mute",ids=[first["slot"]])))
        await b.send(json.dumps(dict(op="ping",seq=1)))
        await receive(b,"pong")
        await a.send(bytes(960))
        await a.send(json.dumps(dict(op="ping",seq=2)))
        await receive(a,"pong")
        for ws in (b,c,d):
            await ws.send(json.dumps(dict(op="ping",seq=3)))
            await receive(ws,"pong") # A leaked binary packet would fail JSON decoding.
