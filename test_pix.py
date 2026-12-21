import json
import unittest
from unittest.mock import patch
import pix

class Payment(unittest.TestCase):
    def setUp(self):
        self.doc=None
        self.balance=20
        self.posts=[]
        self.status="PENDING"
        self.price=180
        self.online=True
        self.rev=0
        self.msg=dict(amount=100,rid="a"*32)
        for mock in (patch.dict(pix.os.environ,TURBOFY_CLIENT_ID="test",TURBOFY_CLIENT_SECRET="test"),
                     patch.object(pix.os.path,"isfile",return_value=True),
                     patch.object(pix,"bearer",return_value={}),patch.object(pix,"request",self.call)):
            mock.start()
            self.addCleanup(mock.stop)

    def call(self,url,headers,body=None):
        if url.startswith(pix.PIX):
            if body:
                self.assertEqual(body["externalRef"],headers["x-idempotency-key"])
                self.posts.append(body)
                if not self.online:raise TimeoutError
            return dict(id="pix_1",amountCents=self.price,status=self.status,
                        pix=dict(copyPaste="TEST"),payer=dict(document="private"))
        if url.endswith(":commit"):
            writes=body["writes"]
            w=writes[0]
            self.assertEqual(w["currentDocument"],{"updateTime":str(self.rev)} if self.rev else {"exists":False})
            self.rev+=1
            self.doc={**w["update"],"updateTime":str(self.rev)}
            if len(writes)==3:
                self.assertTrue(writes[1]["update"]["name"].endswith("/wallets/alice"))
                self.assertEqual(writes[2]["currentDocument"],{"exists":False})
                self.balance+=int(writes[1]["updateTransforms"][0]["increment"]["integerValue"])
            return {"writeResults":[{"updateTime":str(self.rev)}]}
        if "/bans/" in url:return None
        return self.doc

    def pay(self,msg=None):
        return pix.payment("demo","alice",self.msg if msg is None else msg)

    def test_paid_once(self):
        reply=self.pay()
        self.assertTrue(reply.pop("qr").startswith("iVBOR"))
        self.assertEqual(reply,dict(status="pending",amount=100,code="TEST"))
        self.assertEqual(self.pay(dict(amount=310,rid="b"*32))["amount"],100)
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.balance,20)
        self.status="PAID"
        self.assertEqual(self.pay({})["status"],"paid")
        self.assertEqual(self.pay()["status"],"paid")
        self.assertEqual(self.balance,120)

    def test_recovery(self):
        self.online=False
        with self.assertRaises(TimeoutError):self.pay()
        self.status="PAID"
        self.assertEqual(self.pay({})["status"],"paid")
        self.assertEqual(self.balance,120)
        self.assertEqual(len(self.posts),1)

    def test_invalid(self):
        for bad in (True,100.0,1,-1,"100"):
            self.assertEqual(self.pay(dict(self.msg,amount=bad))["status"],"invalid")
        self.assertEqual(self.pay(dict(self.msg,price=1,uid="bob",status="PAID"))["status"],"pending")
        self.assertEqual(self.posts[0]["amountCents"],180)
        self.status="PAID"
        self.price=1
        self.assertEqual(self.pay({})["status"],"review")
        self.assertEqual(self.balance,20)

    def test_expired(self):
        self.pay()
        self.status="EXPIRED"
        self.assertEqual(self.pay({})["status"],"expired")
        self.assertEqual(self.balance,20)

    def test_refused(self):
        from io import BytesIO
        def gateway(url,headers,body=None):
            if url==pix.PIX:
                raise pix.HTTPError(url,403,'Forbidden',{},BytesIO(b'IP_NOT_ALLOWED'))
            return self.call(url,headers,body)
        with patch.object(pix,'request',gateway):
            self.assertEqual(self.pay()['reason'],'ip_not_allowed')
        self.assertEqual(self.pay({})['status'],'cancelled')
        self.assertEqual(self.balance,20)
        self.assertEqual(self.pay(dict(amount=310,rid='b'*32))['status'],'review')
