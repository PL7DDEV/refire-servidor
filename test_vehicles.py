import os,unittest
os.environ.setdefault("FIREBASE_PROJECT_ID","demo")
from server import Match,PARKING

class Vehicles(unittest.TestCase):
    def test_driving(self):
        for mode in ("ranked","battle"):
            r=Match(mode,0,island=True)
            a,b=r.add(None,"a"),r.add(None,"b")
            r.started=True
            r.teams={a.team:[a],b.team:[b]}
            for x,z in PARKING:self.assertGreater(r.ground(x,z),-500)
            for p in (a,b):
                p.stage=0
                p.x,p.z=PARKING[0]
                p.y=r.ground(p.x,p.z)
                r.action(p,dict(op="ride",id=1),0)
                self.assertNotIn(p.slot,r.drivers)
                r.action(p,dict(op="ride",id=0),0)
            self.assertEqual(r.drivers,{a.slot:0})
            r.action(a,dict(op="fire"),1)
            self.assertEqual(a.shots,0)
            r.action(a,dict(op="move",a=[21,r.ground(21,0),0,0,0,0,0,0,0,0]),1)
            self.assertEqual(r.cars[0][0],21)
            r.action(a,dict(op="ride",id=-1),2)
            r.action(b,dict(op="ride",id=0),3)
            self.assertEqual(r.drivers,{b.slot:0})
            r.eliminate(b)
            self.assertFalse(r.drivers)
