import os,unittest
os.environ.setdefault("FIREBASE_PROJECT_ID","demo")
from server import zone_radius

class Gas(unittest.TestCase):
    def test_cycles(self):
        for i in range(12):
            start=i*90
            r=712*(12-i)/12
            for t in [0,30,59.99,60]:
                self.assertAlmostEqual(zone_radius(start+t),r)
            for t in [1,15,29.99,30]:
                self.assertAlmostEqual(zone_radius(start+60+t),r-712*t/360)
        self.assertEqual(zone_radius(1200),0)
        self.assertGreater(zone_radius(440),0)
