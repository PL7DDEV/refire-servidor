"""One outstanding Pix per Firebase account. No client-selected prices or charge IDs."""
import json
import os
import re
import secrets
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, quote
from urllib.request import build_opener, HTTPRedirectHandler, Request

import jwt
import segno

PACKAGES = {100:180, 310:560, 520:840, 1060:1800, 2180:3520, 5600:8400}
PIX = "https://api.turbofypay.com/sellers/pix"
OAUTH = "https://oauth2.googleapis.com/token"
KEY = "/etc/secrets/refire-pix.json"
lock = threading.Lock()
access = ""
until = 0


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, headers, body=None):
    if isinstance(body, dict):
        body = json.dumps(body, separators=(",", ":")).encode()
        headers = dict(headers, **{"Content-Type":"application/json"})
    with build_opener(NoRedirect).open(Request(url, body, headers), timeout=8) as res:
        return json.loads(res.read(1048576))


def bearer(project):
    global access, until
    with lock:
        now = int(time.time())
        if now >= until:
            with open(KEY) as f:
                key = json.load(f)
            if key["project_id"] != project or key["type"] != "service_account":
                raise ValueError("Wrong Firestore account")
            assertion = jwt.encode(dict(iss=key["client_email"], aud=OAUTH, iat=now,
                exp=now+3600, scope="https://www.googleapis.com/auth/datastore"),
                key["private_key"], algorithm="RS256")
            body = urlencode(dict(grant_type="urn:ietf:params:oauth:grant-type:jwt-bearer",
                                  assertion=assertion)).encode()
            token = request(OAUTH, {"Content-Type":"application/x-www-form-urlencoded"}, body)
            access = token["access_token"]
            until = now + int(token["expires_in"]) - 90
        return {"Authorization":"Bearer "+access}


def read(url, auth):
    try:
        return request(url, auth)
    except HTTPError as e:
        if e.code != 404:
            raise
        return None


def write(name, data, rev=None):
    return {"update":{"name":name,"fields":{"data":{"stringValue":json.dumps(data)}}},
            "currentDocument":{"updateTime":rev} if rev else {"exists":False}}


def wallet_change(name, pending, diamonds=0):
    fields = []
    if diamonds:
        fields.append({"fieldPath":"diamonds","increment":{"integerValue":str(diamonds)}})
    result = {"update":{"name":name,"fields":{"pixPending":{"booleanValue":True}} if pending else {}}, "updateMask":{"fieldPaths":["pixPending"]},
              "currentDocument":{"exists":True}}
    if fields:
        result["updateTransforms"] = fields
    return result


def qr_png(code):
    return segno.make_qr(code, error="m", encoding="utf-8").png_data_uri(scale=5, border=4).split(",",1)[1]


def payment(project, uid, msg):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",uid):
        return dict(status="invalid")
    amount = msg.get("amount",0)
    rid = msg.get("rid","")
    if type(amount) is not int or (amount and (amount not in PACKAGES or
            not isinstance(rid,str) or not re.fullmatch("[0-9a-f]{32}",rid))):
        return dict(status="invalid")
    if not (os.getenv("TURBOFY_CLIENT_ID") and os.getenv("TURBOFY_CLIENT_SECRET") and os.path.isfile(KEY)):
        return dict(status="disabled")
    headers = {"User-Agent":"ReFIRE/1.0","Accept":"application/json","x-client-id":os.environ["TURBOFY_CLIENT_ID"],
               "x-client-secret":os.environ["TURBOFY_CLIENT_SECRET"]}
    root = f"projects/{project}/databases/(default)/documents/"
    url = "https://firestore.googleapis.com/v1/"+root
    auth = bearer(project)
    if read(url+"bans/"+uid,auth) is not None:
        return dict(status="blocked")
    path = "pixOrders/"+uid
    wallet = root+"wallets/"+uid
    def commit(*writes):
        return request(url[:-1]+":commit",auth,{"writes":writes})["writeResults"][0]["updateTime"]
    doc = read(url+path,auth)
    order = json.loads(doc["fields"]["data"]["stringValue"]) if doc else {}
    rev = doc["updateTime"] if doc else None
    new_order = not order or order.get("status") in ("paid","expired","cancelled")
    if new_order:
        if not amount or rid == order.get("rid"):
            return dict(status=order.get("status","none"),amount=order.get("amount",0))
        order = dict(amount=amount, rid=rid, ref="rf-"+secrets.token_hex(16), status="issuing")
        rev = commit(write(root+path,order,rev),wallet_change(wallet,True))
    amount = order["amount"]
    cents = PACKAGES[amount]
    ref = order["ref"]
    if order["status"]=="issuing":
        # A timeout may have occurred after issuance. Recover before replaying a POST.
        charge = read(PIX+"/"+ref, headers) if not new_order else None
        if not charge:
            if msg.get("amount")!=amount:
                return dict(status="retry",amount=amount)
            try:
                charge = request(PIX,dict(headers,**{"x-idempotency-key":ref}),
                                 dict(amountCents=cents,externalRef=ref,description=f"ReFIRE - {amount} diamantes"))
            except HTTPError as exc:
                if exc.code not in (401,403):
                    raise
                # Never clear a retry whose first response may have been lost.
                if new_order:
                    order["status"]="cancelled"
                    commit(write(root+path,order,rev),wallet_change(wallet,False))
                body=exc.read(4096).decode("utf8","ignore").lower()
                reason=next((k for k in ("cloudflare","ip_not_allowed","ip_whitelist","ip_blocked","forbidden_ip","invalid_credentials","scope","permission","revoked","expired","blocked") if k in body),"denied")
                return dict(status="disabled",stage="gateway",http=exc.code,reason=reason)
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,160}",charge["id"]) or charge["amountCents"]!=cents:
            return dict(status="review")
        order.update(charge=charge["id"],status="pending")
        rev=commit(write(root+path,order,rev))
    else:
        charge=request(PIX+"/"+quote(order["charge"],safe=""),headers)
    if (charge["id"]!=order["charge"] or charge["amountCents"]!=cents or
            charge.get("externalRef",ref)!=ref):
        return dict(status="review")
    status=charge["status"]
    if status=="PENDING":
        code=charge["pix"]["copyPaste"]
        if not isinstance(code,str) or not 1<=len(code.encode())<=1800:
            return dict(status="review")
        return dict(status="pending",amount=amount,code=code,qr=qr_png(code))
    if status not in ("PAID","CANCELLED","EXPIRED"):
        return dict(status="review")
    if status=="PAID":
        # Always confirm settlement separately, even if creation returned PAID.
        confirmed=request(PIX+"/"+ref,headers)
        if (confirmed["status"]!="PAID" or confirmed["id"]!=order["charge"] or
                confirmed["amountCents"]!=cents or confirmed.get("externalRef",ref)!=ref):
            return dict(status="review")
    order["status"]=status.lower()
    writes=[write(root+path,order,rev),wallet_change(wallet,False,amount if status=="PAID" else 0)]
    if status=="PAID":
        writes.append(write(root+"pixReceipts/"+order["charge"],dict(uid=uid,amount=amount,cents=cents,ref=ref)))
    commit(*writes)
    return dict(status=order["status"],amount=amount)
