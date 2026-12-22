"""ReFIRE BR - solo, duos and squads."""
import asyncio
import directory
from urllib.error import HTTPError
import json
import math
import os
import secrets
import time
from dataclasses import dataclass

import jwt
from royale import checkout
from pix import payment, KEY as PIX_KEY
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

PROJECT = os.environ["FIREBASE_PROJECT_ID"]
KEYS = jwt.PyJWKClient(
    "https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com",
    timeout=6,
)
rooms = {}
waiting = {}
CAPACITY = {1:45, 2:48, 4:48}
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

WAIT, TICK = 30, .125
POWER = [26,18,23,21,16,84,98,48,40]
COOLDOWN = [.16,.11,.14,.13,.09,.56,.94,.39,.43]
def navigation(name,limit):
    size=limit*2+1
    raw=gzip.decompress(Path(__file__).with_name(name).read_bytes())
    if len(raw)!=size*size*2:raise ValueError(name)
    terrain=memoryview(raw).cast("h")
    def sample(x,z):
        if max(abs(x),abs(z))>limit:return -3276.8
        return terrain[(round(z)+limit)*size+round(x)+limit]*.1
    return sample


ground=navigation("navigation.gz",320)
island_ground=navigation("island.gz",704)


def num(v,low,high):
    return type(v) in (int,float) and low<=v<=high


def idx(v,low,high):
    return type(v) is int and low<=v<=high


def wire(data):
    return json.dumps(data,separators=(",",":"),allow_nan=False)


CAP=(28,30,26,32,24,2,5,7)

def clean_item(d):
    if not isinstance(d,dict):return
    kind,i=d.get("kind"),d.get("id")
    bounds={"ammo":(0,4),"gun":(0,7),"kit":(0,0),"ice":(0,0),"bag":(1,3),
            "vest":(1,3),"helmet":(1,3),"scope":(2,4)}
    if not isinstance(kind,str) or kind not in bounds or not idx(i,*bounds[kind]):return
    if kind=="scope" and i==3:return
    if not idx(d.get("qty"),0 if kind=="gun" else 1,100) or not idx(d.get("tier"),0,4):return
    if kind=="gun" and d["qty"]>CAP[i]:return
    if kind not in ("gun","ammo") and d["qty"]!=1:return
    data={k:d[k] for k in ("id","kind","qty","tier")}
    if kind=="gun" and idx(d.get("scope"),2,4) and (d["scope"]==2 and i<=4 or d["scope"]==4 and i in (0,2,3)):data["scope"]=d["scope"]
    if kind in ("vest","helmet") and num(d.get("durability"),0,120):data["durability"]=d["durability"]
    return data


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
    inventory: list | None = None
    budget: float = 3
    team: int = 0
    damage: int = 0
    heads: int = 0
    survived: int = -1
    group: tuple = ()
    styles: tuple = ()
    voice: bool = False
    muted: tuple = ()
    def send(self,**msg):
        if self.ws:
            broadcast([self.ws],wire(msg))

    def dist(self,q):
        return (self.x-q.x)**2+(self.z-q.z)**2+(self.y-q.y)**2


ZONE_CYCLES = 12
ZONE_PERIOD = 90
ZONE_END = ZONE_CYCLES * ZONE_PERIOD


def zone_radius(seconds):
    cycle, phase = divmod(max(seconds, 0), ZONE_PERIOD)
    progress = cycle + max(0, phase - 60) / 30
    return 712 * max(0, 1 - progress / ZONE_CYCLES)


PARKING=[[20, 0], [-235, -191], [228, 152], [351, -260], [-266, 154], [-76, 268], [-41, -350], [-424, -39], [-298, -396], [194, -484], [169, -158], [-112, 57], [96, 372], [368, 365], [-171, 491], [-418, 299], [347, 199], [-12, -541]]

class Match:
    def __init__(self,mode,now,width=1,island=False):
        self.island=island
        self.ground=island_ground if island else ground
        self.limit=704 if island else 320
        self.width=width
        self.capacity=CAPACITY[width]
        self.teams={}
        self.watch={}
        self.elapsed=0
        self.mode=mode
        self.deadline=now+WAIT
        self.live={}
        self.started=False
        self.done=False
        self.events=[]
        self.cars=[[x,z,0,0] for x,z in PARKING] if island else []
        self.drivers={}
        self.changed=set()
        self.taken=set()
        self.walls={}
        self.seq=0
        self.frame=0
        self.radius=712 if island else 455
        self.rng=random.Random()
        self.next_drop=1000000
        self.crates={}

    def spot(self,count):
        for team in range(self.capacity//self.width):
            if sum(p.team==team for p in self.live.values())+count<=self.width:
                return team
        return None

    def add(self,ws,name,team=None):
        slot=next(i for i in range(1,self.capacity+1) if i not in self.live)
        p=Player(slot,name[:18],ws)
        p.team=self.spot(1) if team is None else team
        self.live[slot]=p
        return p

    def start(self,now):
        self.started=True
        self.epoch=now+2
        self.humans=len(self.live)
        while len(self.live)<self.capacity:
            bot=self.add(None,"Bot %02d"%(len(self.live)+1))
            mate=next((q for q in self.live.values() if q.team==bot.team and not q.stage),None)
            extent=565 if self.island else 250
            for _ in range(500):
                x,z=self.rng.uniform(-extent,extent),self.rng.uniform(-extent,extent)
                if mate:x,z=mate.x+self.rng.uniform(-6,6),mate.z+self.rng.uniform(-6,6)
                if self.ground(x,z)>-500:
                    bot.x,bot.z,bot.y=x,z,self.ground(x,z)
                    break
            bot.stage=0
        names={i:p.name for i,p in self.live.items()}
        seed=secrets.randbelow(2**30)
        for p in self.live.values():
            self.teams.setdefault(p.team,[]).append(p)
        for mates in self.teams.values():
            if any(m.ws for m in mates):
                for m in mates:
                    if not m.ws:m.stage=1
        for p in self.live.values():
            allies=[{"slot":q.slot,"styles":q.styles,"voice":q.voice,"bot":not q.ws} for q in self.teams[p.team] if q!=p]
            p.send(op="start",slot=p.slot,names=names,seed=seed,humans=self.humans,
                   mode=self.mode,width=self.width,capacity=self.capacity,allies=allies)

    def relay_audio(self,p,pcm):
        if not self.started or self.done or not p.voice or len(pcm)!=960:return
        if p.slot not in self.live and p.slot not in self.watch:return
        peers=[q.ws for q in self.teams[p.team] if q!=p and q.ws and q.voice
               and p.slot not in q.muted and q.ws.transport.get_write_buffer_size()<8192]
        if peers:broadcast(peers,bytes([p.slot])+pcm)

    def finish_team(self,team,place):
        members=self.teams[team]
        stats={str(p.slot):dict(kills=p.kills,damage=p.damage,headshots=p.heads,
                seconds=p.survived if p.survived>=0 else self.elapsed,
                weapon=min(p.gun,7),points=(30 if place==1 else 15 if place<=3 else 5)+2*p.kills
                if self.mode=="ranked" else 0) for p in members}
        for p in members:
            self.watch.pop(p.slot,None)
            p.send(op="end",place=place,kills=p.kills,team_stats=stats)

    def eliminate(self,p,attacker=None,head=False):
        if self.done or not self.live.pop(p.slot,None):return
        self.park(p)
        p.survived=self.elapsed
        p.hp=0
        if attacker:attacker.kills+=1
        self.events.append(["out",p.slot,attacker.slot if attacker else 0,head,
                            attacker.gun if attacker else 0,attacker.tier if attacker else 0])
        if not p.stage:
            items=p.inventory
            if items is None:  # Bots and clients predating inventory sync
                items=[dict(kind="kit",id=0,tier=1,qty=1)]
                if p.gun<8:
                    ammo=(0,1,0,0,1,2,3,4)[p.gun]
                    items.extend([dict(kind="gun",id=p.gun,tier=p.tier,qty=CAP[p.gun]),
                                  dict(kind="ammo",id=ammo,tier=0,qty=(24,30,8,6,12)[ammo])])
                for kind,lvl in (("vest",p.vest),("helmet",p.helmet)):
                    if lvl:items.append(dict(kind=kind,id=lvl,tier=lvl,qty=1))
            pos=[p.x,p.y,p.z]
            for item in items:
                self.next_drop+=1
                self.crates[self.next_drop]=pos
                self.events.append(["drop",self.next_drop,pos,item,p.slot])
        remaining={q.team for q in self.live.values()}
        if p.team not in remaining:
            self.finish_team(p.team,len(remaining)+1)
        elif p.ws:
            self.watch[p.slot]=p
        if len(remaining)==1:
            self.finish_team(next(iter(remaining)),1)
            self.done=True

    def damage(self,p,q,raw,head):
        if p.team==q.team or not p.hp or q.hp<=0:return
        protection=q.helmet if head else q.vest
        amount=min(math.ceil(q.hp),round(raw*(1-.15*protection)))
        p.damage+=amount
        p.heads+=int(head)
        q.hp-=amount
        q.send(op="hurt",src=p.slot,raw=raw,head=head,hp=max(0,q.hp))
        p.send(op="hit",id=q.slot,amount=amount,head=head,fatal=q.hp<=0)
        if q.hp<=0:self.eliminate(q,p,head)

    def park(self,p):
        i=self.drivers.pop(p.slot,None)
        if i is not None:
            self.cars[i][3]=0
            self.changed.add(i)
            p.budget=3

    def action(self,p,m,now):
        if not self.started or self.done or p.hp<=0:return
        op=m.get("op")
        ride=self.drivers.get(p.slot)
        if op=="ride" and not p.stage:
            i=m.get("id")
            if i==-1:
                self.park(p)
            elif ride is None and idx(i,0,len(self.cars)-1):
                x,z,_,owner=self.cars[i]
                if not owner and math.hypot(p.x-x,p.z-z)<=4 and abs(p.y-self.ground(x,z))<3:
                    self.drivers[p.slot]=i
                    self.cars[i][3]=p.slot
                    self.changed.add(i)
                    p.budget=5
            return
        if op=="move":
            a=m.get("a")
            if not isinstance(a,list) or len(a)!=10:return
            x,y,z,yaw,stage,gun,tier,duck,vest,helmet=a
            if not (num(x,-self.limit-1,self.limit+1) and num(z,-self.limit-1,self.limit+1) and num(y,-100,200)
                    and num(yaw,-7,7) and idx(stage,0,4) and idx(gun,0,8)
                    and idx(tier,0,4) and idx(duck,0,1) and idx(vest,0,3) and idx(helmet,0,3)):return
            if p.stage==0:
                dist=math.hypot(x-p.x,z-p.z)
                speed=5.6 if ride is None else (27 if ride%2 else 22)
                p.budget=min(6 if ride is None else 12,p.budget+max(0,now-p.last)*speed)
                p.last=now
                if stage or dist>p.budget or (ride is not None and abs(y-self.ground(x,z))>2):
                    p.send(op="correct",pos=[p.x,p.y,p.z])
                    return
                p.budget-=dist
            p.x,p.y,p.z,p.yaw,p.stage,p.gun,p.tier=x,y,z,yaw,stage,gun,tier
            p.duck,p.vest,p.helmet,p.last=duck,vest,helmet,now
            if ride is not None:
                self.cars[ride][:3]=[round(x,2),round(z,2),round(yaw,3)]
                self.changed.add(ride)
            items=m.get("bag")
            if isinstance(items,list) and len(items)<=40:
                clean=[clean_item(d) for d in items]
                if all(clean):p.inventory=clean
            return
        if ride is not None or p.stage or len(self.events)>240:return
        key=m.get("id")
        if op=="fire" and now>=p.next_fire:
            p.next_fire=now+COOLDOWN[p.gun]*(1-.025*p.tier)*.9
            p.shots+=1
            if not idx(key,1,self.capacity):return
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
            if not all(num(v,-self.limit-10,self.limit+10) for v in a) or math.dist(a,[p.x,p.y,p.z])>6:return
            data=clean_item(d)
            if not data:return
            self.next_drop+=1
            self.events.append(["drop",self.next_drop,a,data])
            p.next_item=now+.04
        elif op=="take" and idx(key,1,self.next_drop) and now>=p.next_item:
            pos=self.crates.get(key)
            if pos and (abs(p.y-pos[1])>1.5 or math.dist((p.x,p.y,p.z),pos)>3):return
            p.next_item=now+.04
            if key not in self.taken and len(self.taken)<12000:
                self.taken.add(key)
                self.events.append(["take",key,p.slot])
        elif op=="ice" and now>=p.next_ice:
            a=m.get("a")
            if isinstance(a,list) and len(a)==4 and all(num(v,-self.limit-10,self.limit+10) for v in a) and math.hypot(a[0]-p.x,a[2]-p.z)<14:
                p.next_ice=now+.8
                self.seq+=1
                self.walls[self.seq]=(a,now+25,360)
                self.events.append(["ice",self.seq,a,m.get("refire") is True,m.get("angel") is True])
        elif op=="crack" and idx(key,1,self.seq) and key in self.walls and now>=p.next_fire:
            a,expiry,hp=self.walls[key]
            if math.hypot(a[0]-p.x,a[2]-p.z)>70:return
            p.next_fire=now+COOLDOWN[p.gun]*.85
            damage=round(POWER[p.gun]*(1+.08*p.tier))
            self.events.append(["crack",key,damage])
            if hp<=damage:del self.walls[key]
            else:self.walls[key]=(a,expiry,hp-damage)

    def deploy_bot(self,p):
        humans=[q for q in self.teams[p.team] if q.ws and q.hp>0]
        leader=next((q for q in humans if not q.stage),None)
        if not leader and humans:return
        if leader:
            for _ in range(100):
                x=leader.x+self.rng.uniform(-9,9)
                z=leader.z+self.rng.uniform(-9,9)
                h=self.ground(x,z)
                if h>-500 and math.hypot(x-leader.x,z-leader.z)>3:
                    p.x,p.y,p.z=x,h,z
                    break
        p.stage=0

    def bot(self,p,now):
        others=[q for q in self.live.values() if q.team!=p.team and not q.stage]
        q=min(others,key=p.dist,default=None)
        chase=q and p.dist(q)<65**2 and math.hypot(p.x,p.z)<self.radius-5
        dx,dz=(q.x-p.x,q.z-p.z) if chase else (-p.x,-p.z)
        if not chase and math.hypot(p.x,p.z)<self.radius-10:
            friend=next((m for m in self.teams[p.team] if m.ws and m.hp>0 and not m.stage),None)
            if friend:
                dx,dz=friend.x-p.x,friend.z-p.z
                if math.hypot(dx,dz)<5:return
        d=math.hypot(dx,dz)
        p.yaw=math.atan2(-dx,-dz)
        if chase and d<18 and now>=p.next_fire:
            p.next_fire=now+self.rng.uniform(1.25,2.3)
            steps=max(1,math.ceil(d))
            for i in range(1,steps):
                x,z=p.x+dx*i/steps,p.z+dz*i/steps
                h=self.ground(x,z)
                if h< -500 or h>p.y+1+(q.y-p.y)*i/steps:return
                if any((a[0]-x)**2+(a[2]-z)**2<4 for a,_,_ in self.walls.values()):return
            p.shots+=1
            self.damage(p,q,6,self.rng.random()<.2)
        elif d>(7 if chase else 1):
            for angle in (0,1.2,-1.2,2.6):
                x=p.x-.75*math.sin(p.yaw+angle)
                z=p.z-.75*math.cos(p.yaw+angle)
                h=self.ground(x,z)
                if abs(h-p.y)<1.1:
                    p.x,p.z,p.y=x,z,h
                    break

    def tick(self,now):
        humans=[p for p in self.live.values() if p.ws]
        if (not humans and not self.watch) or self.done:
            self.done=True
            return
        self.frame+=1
        if not self.started:
            if len(humans)==self.capacity or now>=self.deadline:self.start(now)
            elif self.frame%8==1:
                for p in humans:p.send(op="queue",count=len(humans),seconds=math.ceil(self.deadline-now))
            return
        t=max(0,now-self.epoch)
        self.elapsed=int(t)
        self.radius=zone_radius(t) if self.island else max(0,455-max(0,t-90)*2)
        self.walls={k:v for k,v in self.walls.items() if v[1]>now}
        for p in list(self.live.values()):
            if self.done:break
            if p.hp<=0:continue
            if not p.ws and p.stage:
                self.deploy_bot(p)
                if p.stage:continue
            if (p.ws and ((not p.last and t>25) or (p.last and now-p.last>12) or (p.stage and t>(95 if self.island else 70)))):
                self.eliminate(p)
            elif math.hypot(p.x,p.z)>self.radius or t>=(ZONE_END if self.island else 330):
                p.hp-=TICK*(13 if p.ws else 9)
                if p.hp<=0:self.eliminate(p)
            elif not p.ws and t>12 and self.frame%2==p.slot%2:
                self.bot(p,now)
        rows={p.slot:[p.slot,round(p.x,2),round(p.y,2),round(p.z,2),round(p.yaw,3),
                      p.stage,p.gun,p.duck,math.ceil(p.hp),p.shots] for p in self.live.values()}
        if self.done:return
        self.events.extend(["ride",i,*self.cars[i]] for i in self.changed)
        self.changed.clear()
        for p in {u.slot:u for u in humans+list(self.watch.values())}.values():
            if p.ws is None or (p.hp<=0 and p.slot not in self.watch):continue
            if p.ws.transport.get_write_buffer_size()>65536:
                p.ws.transport.close()
                continue
            allies=[q for q in self.teams[p.team] if q!=p and q.hp>0]
            if p.hp<=0 and not allies:continue
            focus=p if p.hp>0 else allies[0]
            nearby=[rows[q.slot] for q in self.live.values() if q!=p and
                    (q.team==p.team or (q.stage!=1 and focus.dist(q)<135**2))]
            p.send(op="state",t=round(t,3),hp=round(p.hp,2),alive=len(rows),kills=p.kills,
                   radius=round(self.radius,2),players=nearby,events=self.events,focus=focus.slot)
        self.events.clear()


async def tick():
    while True:
        now=time.monotonic()
        for key,group in list(waiting.items()):
            if now-group["since"]>90:
                cancel_group(key,4006)
        for code,room in list(rooms.items()):
            room.tick(now)
            if room.done:rooms.pop(code,None)
        await asyncio.sleep(max(.01,TICK-(time.monotonic()-now)))


def reject(ws,code):
    broadcast([ws],wire(dict(op="error",code=code)))
    asyncio.create_task(ws.close(code,"Fila encerrada"))


def cancel_group(key,code):
    group=waiting.pop(key,None)
    if group:
        for ws,_,_,_,_ in group["clients"].values():reject(ws,code)


def admit(key,uid,ws,hello,now,seat):
    mode,width,party,island=key
    group=waiting.setdefault(key,{"since":now,"clients":{}})
    clients=group["clients"]
    styles=hello.get("styles",[])
    if not isinstance(styles,list) or len(styles) not in (3,5):styles=[0]*5
    styles=styles+[0]*(5-len(styles))
    styles=[v if type(v)==int and v in allowed else 0 for v,allowed in zip(styles,[(3,),range(4,8),(),(9,),(10,)])]
    clients[uid]=(ws,str(hello.get("name","Jogador")),styles,seat,hello.get("voice") is True)
    if len(clients)<len(party):
        for client,_,_,_,_ in clients.values():
            broadcast([client],wire(dict(op="party",count=len(clients),total=len(party))))
        return
    room=next((r for r in rooms.values() if r.island==island and r.mode==mode and r.width==width and
               not r.started and not r.done and r.deadline>now and r.spot(len(party)) is not None),None)
    if not room:
        if len(rooms)>=6:
            cancel_group(key,4002)
            return
        room=Match(mode,now,width,island)
        rooms[secrets.token_hex(8)]=room
    waiting.pop(key)
    team=room.spot(len(party))
    for client,name,styles,ref,voice in clients.values():
        p=room.add(client,name,team)
        p.group=party
        p.styles=styles
        p.voice=voice
        ref.extend([room,p])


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
    if hello.get("op") in ("royale","pix","directory"):
        try:
            async with auth_slots:
                if hello["op"]=="directory":
                    answer=await asyncio.to_thread(directory.search,PROJECT,uid,hello)
                elif hello["op"]=="pix":
                    answer=await asyncio.to_thread(payment,PROJECT,uid,hello)
                else:
                    answer=await asyncio.to_thread(checkout,PROJECT,uid,token,hello)
        except HTTPError as e:
            source="gateway" if e.url.startswith("https://api.turbofypay.com/") else "storage"
            print(hello["op"],source,e.code,flush=True)
            answer={"status":"offline","stage":source,"http":e.code}
        except Exception as e:
            print(hello["op"],type(e).__name__,flush=True)
            answer={"status":"offline","stage":type(e).__name__}
        await ws.send(json.dumps(answer))
        return
    mode=hello.get("mode")
    if hello.get("op")!="queue" or mode not in ("casual","ranked"):
        await ws.close(4003,"Atualize o jogo")
        return
    if uid in sessions or len(sessions)>=96:
        await ws.close(4002,"Sessao indisponivel")
        return
    width=hello.get("width",1)
    party=hello.get("party",[uid])
    if (type(width)!=int or width not in CAPACITY or not isinstance(party,list)
        or not 1<=len(party)<=width or uid not in party
        or not all(isinstance(v,str) and 0<len(v)<=128 for v in party)
        or len(set(party))!=len(party)):
        await ws.close(4003,"Equipe invalida")
        return
    key=(mode,width,tuple(sorted(party)),ws.request.path=="/v3/br")
    now=time.monotonic()
    seat=[]
    admit(key,uid,ws,hello,now,seat)
    sessions.add(uid)
    try:
        window,total=now,0
        async with asyncio.timeout(ZONE_END + 180 if key[3] else 580):
            async for raw in ws:
                now=time.monotonic()
                if now-window>=1:window,total=now,0
                total+=1
                if total>70:break
                if isinstance(raw,bytes):
                    if seat:seat[0].relay_audio(seat[1],raw)
                    continue
                m=json.loads(raw)
                if not seat or not isinstance(m,dict):continue
                if m.get("op")=="mute":
                    ids=m.get("ids")
                    if isinstance(ids,list) and len(ids)<=3 and all(idx(v,1,48) for v in ids):
                        seat[1].muted=tuple(ids)
                elif m.get("op")=="ping" and idx(m.get("seq"),1,2147483647):
                    seat[1].send(op="pong",seq=m["seq"])
                else:
                    seat[0].action(seat[1],m,now)
    except (ConnectionClosed,TimeoutError,ValueError,RecursionError):pass
    finally:
        sessions.discard(uid)
        if not seat:
            if waiting.get(key,{}).get("clients",{}).get(uid,[None])[0] is ws:
                cancel_group(key,4006)
        else:
            room,p=seat
            if not room.started:
                for q in list(room.live.values()):
                    if q.group==p.group:
                        room.live.pop(q.slot,None)
                        if q!=p:reject(q.ws,4006)
                if not room.live:room.done=True
            elif not room.done:
                p.ws=None
                room.watch.pop(p.slot,None)
                if p.hp:room.eliminate(p)


def health(ws,request):
    if request.path in ("/","/healthz"):return ws.respond(200,"ReFIRE BR - Solo / Duo / Squad\n")
    if request.path not in ("/v2/br","/v3/br"):return ws.respond(404,"Not found\n")


async def main():
    print("Pix credentials:", "configured" if os.getenv("TURBOFY_CLIENT_ID") and os.getenv("TURBOFY_CLIENT_SECRET") else "missing",
          "Firestore file:", "present" if os.path.isfile(PIX_KEY) else "missing",flush=True)
    async with serve(play,"0.0.0.0",int(os.getenv("PORT","10000")),process_request=health,
                     max_size=8192,compression=None):
        await tick()


if __name__=="__main__":asyncio.run(main())
