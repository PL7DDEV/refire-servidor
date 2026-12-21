"""Checkout on the existing authenticated game connection."""
import json
import secrets
from urllib.request import Request, urlopen
from urllib.error import HTTPError

PRICES={0:10,9:100,10:150,35:300}
WEIGHTS={4:5,5:5,6:5,7:5,8:5,11:25,12:15,13:20,14:15}

def award(book, action, gross, rand=secrets.randbelow):
    if type(action)!=int or action not in PRICES:
        return "invalid"
    owned=book.setdefault("owned",[])
    if action in owned:
        return "owned"
    pool={k:v for k,v in WEIGHTS.items() if k not in owned}
    if not action and not any(k<=8 for k in pool):
        return "complete"
    price=PRICES[action]
    paid=book.get("paid",0)
    if type(paid)!=int or paid<0 or gross-paid<price:
        return "funds"
    prize=action
    if not action:
        ticket=rand(sum(pool.values()))
        for k,v in pool.items():
            ticket-=v
            if ticket<0:
                prize=k
                break
    if prize<=10 or prize==35:owned.append(prize)
    if prize in (11,12):book["gold"]=book.get("gold",0)+(50 if prize==11 else 150)
    if prize in (13,14):book["xp"]=book.get("xp",0)+(50 if prize==13 else 100)
    book.update(paid=paid+price,last=prize)
    return "ok"

def checkout(project,uid,token,msg):
    if not uid.replace("-","").replace("_","").isalnum():
        return {"status":"invalid"}
    root=f"projects/{project}/databases/(default)/documents"
    url="https://firestore.googleapis.com/v1/"+root
    def call(path,body=None):
        req=Request(url+path,data=json.dumps(body).encode() if body else None,
                    headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
        with urlopen(req,timeout=6) as response:return json.load(response)
    try:
        call("/bans/"+uid)
    except HTTPError as err:
        if err.code!=404:raise
    else:return {"status":"blocked"}
    wallet=call("/wallets/"+uid)["fields"]
    gross=int(wallet["diamonds"]["integerValue"])
    path="/players/"+uid+"/save/local"
    doc=call(path)
    saved=json.loads(doc["fields"]["data"]["stringValue"])
    rev=doc["updateTime"]
    book=saved.setdefault("royale",{})
    rid=msg.get("rid","")
    if not isinstance(rid,str) or len(rid)!=32:return {"status":"invalid"}
    if book.get("rid")!=rid:
        if rev!=msg.get("rev"):return {"status":"conflict"}
        status=award(book,msg.get("buy"),gross)
        if status!="ok":return {"status":status}
        book["rid"]=rid
        data=json.dumps(saved,separators=(",",":"),ensure_ascii=False)
        write={"update":{"name":root+path,"fields":{"data":{"stringValue":data}}},
               "currentDocument":{"updateTime":rev},
               "updateTransforms":[{"fieldPath":"at","setToServerValue":"REQUEST_TIME"}]}
        rev=call(":commit",{"writes":[write]})["writeResults"][0]["updateTime"]
    return {"status":"ok","book":book,"rev":rev,"diamonds":gross-book["paid"],
            "gold":int(wallet["gold"]["integerValue"])+book.get("gold",0)}
