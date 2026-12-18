"""ReFIRE BR - solo, two separate matchmaking pools."""
import asyncio
import json
import math
import os
import secrets
import time
from dataclasses import dataclass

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


import random
import gzip
import struct
from pathlib import Path
from websockets.asyncio.server import broadcast

SIZE, WAIT, TICK = 45, 30, .125
POWER = [26,18,23,21,16,84,98,48,40]
COOLDOWN = [.16,.11,.14,.13,.09,.56,.94,.39,.43]
terrain = struct.unpack("<410881h",gzip.decompress(Path(__file__).with_name("navigation.gz").read_bytes()))


def ground(x,z):
    if max(abs(x),abs(z))>320:
        return -3276.8
    return terrain[(round(z)+320)*641+round(x)+320]*.1


def num(v,low,high):
    return type(v) in (int,float) and low<=v<=high


def idx(v,low,high):
    return type(v) is int and low<=v<=high


def wire(data):
    return json.dumps(data,separators=(",",":"),allow_nan=False)


@dataclass
class Player:
    slot: int
    name: str
    ws: object = None
    x: float = 0
    y: float = 185
    z: float = 0
    yaw: float = 0
    stage: int = 1
    hp: float = 200
    kills: int = 0
    gun: int = 0
    tier: int = 0
    duck: int = 0
    vest: int = 0
    helmet: int = 0
    next_fire: float = 0
    next_heal: float = 0
    next_ice: float = 0
    last: float = 0
    shots: int = 0
    next_item: float = 0
    budget: float = 3
    def send(self,**msg):
        if self.ws:
            broadcast([self.ws],wire(msg))

    def dist(self,q):
        return (self.x-q.x)**2+(self.z-q.z)**2+(self.y-q.y)**2


class Match:
    def __init__(self,mode,now):
        self.mode=mode
        self.deadline=now+WAIT
        self.live={}
        self.started=False
        self.done=False
        self.events=[]
        self.taken=set()
        self.walls={}
        self.seq=0
        self.frame=0
        self.radius=455
        self.rng=random.Random()
        self.next_drop=1000000

    def add(self,ws,name):
        slot=next(i for i in range(1,SIZE+1) if i not in self.live)
        p=Player(slot,name[:18],ws)
        self.live[slot]=p
        return p

    def start(self,now):
        self.started=True
        self.epoch=now+2
        self.humans=len(self.live)
        while len(self.live)<SIZE:
            bot=self.add(None,"Bot %02d"%(len(self.live)+1))
            for _ in range(500):
                x,z=self.rng.uniform(-250,250),self.rng.uniform(-250,250)
                if ground(x,z)>-500:
                    bot.x,bot.z,bot.y=x,z,ground(x,z)
                    break
            bot.stage=0
        names={i:p.name for i,p in self.live.items()}
        seed=secrets.randbelow(2**30)
        for p in self.live.values():
            p.send(op="start",slot=p.slot,names=names,seed=seed,humans=self.humans,mode=self.mode)

    def eliminate(self,p,attacker=None,head=False):
        if not self.live.pop(p.slot,None):return
        p.hp=0
        if attacker:attacker.kills+=1
        self.events.append(["out",p.slot,attacker.slot if attacker else 0,head,
                            attacker.gun if attacker else 0,attacker.tier if attacker else 0])
        p.send(op="end",place=len(self.live)+1,kills=p.kills)
        if len(self.live)==1:
            winner=next(iter(self.live.values()))
            winner.send(op="end",place=1,kills=winner.kills)
            self.done=True

    def damage(self,p,q,raw,head):
        protection=q.helmet if head else q.vest
        amount=min(math.ceil(q.hp),round(raw*(1-.15*protection)))
        q.hp-=amount
        q.send(op="hurt",src=p.slot,raw=raw,head=head,hp=max(0,q.hp))
        p.send(op="hit",id=q.slot,amount=amount,head=head,fatal=q.hp<=0)
        if q.hp<=0:self.eliminate(q,p,head)

    def action(self,p,m,now):
        if not self.started or self.done or p.hp<=0:return
        op=m.get("op")
        if op=="move":
            a=m.get("a")
            if not isinstance(a,list) or len(a)!=10:return
            x,y,z,yaw,stage,gun,tier,duck,vest,helmet=a
            if not (num(x,-321,321) and num(z,-321,321) and num(y,-100,200)
                    and num(yaw,-7,7) and idx(stage,0,4) and idx(gun,0,8)
                    and idx(tier,0,4) and idx(duck,0,1) and idx(vest,0,3) and idx(helmet,0,3)):return
            if p.stage==0:
                dist=math.hypot(x-p.x,z-p.z)
                p.budget=min(6,p.budget+max(0,now-p.last)*5.6)
                p.last=now
                if stage or dist>p.budget:
                    p.send(op="correct",pos=[p.x,p.y,p.z])
                    return
                p.budget-=dist
            p.x,p.y,p.z,p.yaw,p.stage,p.gun,p.tier=x,y,z,yaw,stage,gun,tier
            p.duck,p.vest,p.helmet,p.last=duck,vest,helmet,now
            return
        if p.stage or len(self.events)>240:return
        key=m.get("id")
        if op=="fire" and now>=p.next_fire:
            p.next_fire=now+COOLDOWN[p.gun]*(1-.025*p.tier)*.9
            p.shots+=1
            if not idx(key,1,SIZE):return
            q=self.live.get(key)
            if not q or q==p or q.stage==1 or p.dist(q)>(3 if p.gun==8 else 70)**2:return
            dx,dz=q.x-p.x,q.z-p.z
            if -math.sin(p.yaw)*dx-math.cos(p.yaw)*dz < math.hypot(dx,dz)*.65-1.5:return
            head=m.get("head") is True and p.gun!=8
            self.damage(p,q,round(POWER[p.gun]*(1+.08*p.tier))*(2 if head else 1),head)
        elif op=="heal" and now>=p.next_heal:
            p.next_heal=now+3
            p.hp=min(200,p.hp+40)
        elif op=="drop" and now>=p.next_item:
            d,a=m.get("data"),m.get("pos")
            if not isinstance(d,dict) or not isinstance(a,list) or len(a)!=3:return
            if not all(num(v,-330,330) for v in a) or math.dist(a,[p.x,p.y,p.z])>6:return
            kind,i=d.get("kind"),d.get("id")
            bounds={"ammo":(0,4),"gun":(0,7),"kit":(0,0),"ice":(0,0),"bag":(1,3),
                    "vest":(1,3),"helmet":(1,3),"scope":(2,4)}
            if not isinstance(kind,str) or kind not in bounds or not idx(i,*bounds[kind]):return
            if kind=="scope" and i==3:return
            if not idx(d.get("qty"),0,100) or not idx(d.get("tier"),0,4):return
            data={k:d[k] for k in ("id","kind","qty","tier")}
            if kind=="gun" and idx(d.get("scope"),2,4) and d["scope"]!=3:data["scope"]=d["scope"]
            if kind in ("vest","helmet") and num(d.get("durability"),0,120):data["durability"]=d["durability"]
            self.next_drop+=1
            self.events.append(["drop",self.next_drop,a,data])
            p.next_item=now+.04
        elif op=="take" and idx(key,1,self.next_drop) and now>=p.next_item:
            p.next_item=now+.04
            if key not in self.taken and len(self.taken)<12000:
                self.taken.add(key)
                self.events.append(["take",key,p.slot])
        elif op=="ice" and now>=p.next_ice:
            a=m.get("a")
            if isinstance(a,list) and len(a)==4 and all(num(v,-330,330) for v in a) and math.hypot(a[0]-p.x,a[2]-p.z)<14:
                p.next_ice=now+.8
                self.seq+=1
                self.walls[self.seq]=(a,now+25,360)
                self.events.append(["ice",self.seq,a])
        elif op=="crack" and idx(key,1,self.seq) and key in self.walls and now>=p.next_fire:
            a,expiry,hp=self.walls[key]
            if math.hypot(a[0]-p.x,a[2]-p.z)>70:return
            p.next_fire=now+COOLDOWN[p.gun]*.85
            damage=round(POWER[p.gun]*(1+.08*p.tier))
            self.events.append(["crack",key,damage])
            if hp<=damage:del self.walls[key]
            else:self.walls[key]=(a,expiry,hp-damage)

    def bot(self,p,now):
        others=[q for q in self.live.values() if q!=p and not q.stage]
        q=min(others,key=p.dist,default=None)
        chase=q and p.dist(q)<65**2 and math.hypot(p.x,p.z)<self.radius-5
        dx,dz=(q.x-p.x,q.z-p.z) if chase else (-p.x,-p.z)
        d=math.hypot(dx,dz)
        p.yaw=math.atan2(-dx,-dz)
        if chase and d<18 and now>=p.next_fire:
            p.next_fire=now+self.rng.uniform(1.25,2.3)
            steps=max(1,math.ceil(d))
            for i in range(1,steps):
                x,z=p.x+dx*i/steps,p.z+dz*i/steps
                h=ground(x,z)
                if h< -500 or h>p.y+1+(q.y-p.y)*i/steps:return
                if any((a[0]-x)**2+(a[2]-z)**2<4 for a,_,_ in self.walls.values()):return
            p.shots+=1
            self.damage(p,q,6,self.rng.random()<.2)
        elif d>(7 if chase else 1):
            for angle in (0,1.2,-1.2,2.6):
                x=p.x-.75*math.sin(p.yaw+angle)
                z=p.z-.75*math.cos(p.yaw+angle)
                h=ground(x,z)
                if abs(h-p.y)<1.1:
                    p.x,p.z,p.y=x,z,h
                    break

    def tick(self,now):
        humans=[p for p in self.live.values() if p.ws]
        if not humans or self.done:
            self.done=True
            return
        self.frame+=1
        if not self.started:
            if len(humans)==SIZE or now>=self.deadline:self.start(now)
            elif self.frame%8==1:
                for p in humans:p.send(op="queue",count=len(humans),seconds=math.ceil(self.deadline-now))
            return
        t=max(0,now-self.epoch)
        self.radius=max(0,455-max(0,t-90)*2)
        self.walls={k:v for k,v in self.walls.items() if v[1]>now}
        for p in list(self.live.values()):
            if self.done:break
            if p.hp<=0:continue
            if (p.ws and ((not p.last and t>25) or (p.last and now-p.last>12) or (p.stage and t>70))):
                self.eliminate(p)
            elif math.hypot(p.x,p.z)>self.radius or t>330:
                p.hp-=TICK*(13 if p.ws else 9)
                if p.hp<=0:self.eliminate(p)
            elif not p.ws and t>12 and self.frame%2==p.slot%2:
                self.bot(p,now)
        rows={p.slot:[p.slot,round(p.x,2),round(p.y,2),round(p.z,2),round(p.yaw,3),
                      p.stage,p.gun,p.duck,math.ceil(p.hp),p.shots] for p in self.live.values()}
        for p in humans:
            if not p.hp or p.ws.transport.get_write_buffer_size()>65536:
                if p.hp:p.ws.transport.close()
                continue
            nearby=[rows[q.slot] for q in self.live.values() if q!=p and q.stage!=1 and p.dist(q)<135**2]
            p.send(op="state",t=round(t,3),hp=round(p.hp,2),alive=len(rows),kills=p.kills,
                   radius=round(self.radius,2),players=nearby,events=self.events)
        self.events.clear()


async def tick():
    while True:
        now=time.monotonic()
        for code,room in list(rooms.items()):
            room.tick(now)
            if room.done:rooms.pop(code,None)
        await asyncio.sleep(max(.01,TICK-(time.monotonic()-now)))


async def play(ws):
    try:
        hello=json.loads(await asyncio.wait_for(ws.recv(),10))
        token=hello.pop("token",None)
        if not isinstance(token,str) or token.count(".")!=2:raise ValueError()
        async with auth_slots:uid,exp=await asyncio.to_thread(verify,token)
    except Exception:
        await ws.send('{"op":"error","code":4001}')
        await ws.close(4001,"Login necessario")
        return
    mode=hello.get("mode")
    if hello.get("op")!="queue" or mode not in ("casual","ranked"):
        await ws.close(4003,"Atualize o jogo")
        return
    if uid in sessions or len(sessions)>=90:
        await ws.close(4002,"Sessao indisponivel")
        return
    now=time.monotonic()
    room=next((r for r in rooms.values() if r.mode==mode and not r.started and not r.done
               and len(r.live)<SIZE and r.deadline>now),None)
    if not room:
        if len(rooms)>=4:
            await ws.close(4002,"Servidor cheio")
            return
        room=Match(mode,now)
        rooms[secrets.token_hex(8)]=room
    p=room.add(ws,str(hello.get("name","Jogador")))
    sessions.add(uid)
    try:
        window,total=now,0
        async with asyncio.timeout(450):
            async for raw in ws:
                now=time.monotonic()
                if now-window>=1:window,total=now,0
                total+=1
                if total>70:break
                m=json.loads(raw)
                if isinstance(m,dict):room.action(p,m,now)
    except (ConnectionClosed,TimeoutError,ValueError,RecursionError):pass
    finally:
        sessions.discard(uid)
        if not room.started:
            room.live.pop(p.slot,None)
            if not room.live:room.done=True
        elif not room.done and p.hp:room.eliminate(p)


def health(ws,request):
    if request.path in ("/","/healthz"):return ws.respond(200,"ReFIRE BR v2 - 45 players\n")
    if request.path!="/v2/br":return ws.respond(404,"Not found\n")


async def main():
    async with serve(play,"0.0.0.0",int(os.getenv("PORT","10000")),process_request=health,
                     max_size=8192,compression=None):
        await tick()


if __name__=="__main__":asyncio.run(main())
