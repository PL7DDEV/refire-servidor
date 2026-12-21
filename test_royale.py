import unittest
from royale import award,checkout
from unittest.mock import patch
from urllib.error import HTTPError
import json

class ShopTest(unittest.TestCase):
    def test_buy(self):
        b={}
        assert award(b,9,99)=="funds"
        assert award(b,9,250)=="ok"
        assert award(b,9,250)=="owned"
        assert award(b,10,250)=="ok"
        assert award(b,0,250)=="funds"
        assert b["paid"]==250 and b["owned"]==[9,10]
    def test_draw(self):
        b={}
        for i in range(5):assert award(b,0,100,lambda _:0)=="ok"
        assert b["owned"]==[4,5,6,7,8] and b["paid"]==50
        assert award(b,0,100)=="complete"
        b={}
        for n in [25,50,65,85]:award(b,0,100,lambda _:n)
        assert b["gold"]==200 and b["xp"]==150 and b["paid"]==40
    def test_retry(self):
        doc={"fields":{"data":{"stringValue":"{}"}},"updateTime":"t1"}
        def fake(req,timeout):
            from io import BytesIO
            if "/bans/" in req.full_url:raise HTTPError("",404,"",{},None)
            if "/wallets/" in req.full_url:r={"fields":{"diamonds":{"integerValue":"250"},"gold":{"integerValue":"0"}}}
            elif req.data:
                w=json.loads(req.data)["writes"][0]
                assert w["currentDocument"]["updateTime"]==doc["updateTime"]
                doc.update(fields=w["update"]["fields"],updateTime="t2")
                r={"writeResults":[{"updateTime":"t2"}]}
            else:r=doc
            return BytesIO(json.dumps(r).encode())
        with patch("royale.urlopen",fake):
            for i in range(2):
                assert checkout("demo","u","demo",dict(rid="a"*32,buy=10,rev="t1"))["diamonds"]==100
            assert checkout("demo","u","demo",dict(rid="b"*32,buy=9,rev="t1"))["status"]=="conflict"

class SakuraTest(unittest.TestCase):
    def test_vip(self):
        b={"paid":10}
        self.assertEqual(award(b,35,309),"funds")
        self.assertEqual(award(b,35,310),"ok")
        self.assertEqual(award(b,35,999),"owned")
        self.assertEqual((b["paid"],b["owned"]),(310,[35]))
