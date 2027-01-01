"""Rules-engine tests of deck changes (goldfish/enginetest.py) and the analysis steps built on them."""

import os
import unittest

from goldfish import enginetest
from goldfish.rules import fast

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestApply(unittest.TestCase):
    def test_apply(self):
        m = {"Forest": 3, "Llanowar Elves": 1}
        self.assertEqual(enginetest.apply(m, ["Island"], ["Forest", "Nope"]), {"Forest": 2, "Llanowar Elves": 1, "Island": 1})
        self.assertEqual(enginetest.apply(m, [], ["Llanowar Elves"]), {"Forest": 3})
        self.assertEqual(m, {"Forest": 3, "Llanowar Elves": 1})

    def test_mean_se(self):
        self.assertEqual(enginetest._mean_se([]), (0.0, 0.0))
        m, se = enginetest._mean_se([0.0, 1.0, 0.0, 1.0])
        self.assertAlmostEqual(m, 0.5)
        self.assertGreater(se, 0)


@unittest.skipUnless(os.path.exists(fast.BIN), "Rust engine not built")
class TestPaired(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from goldfish import cli
        args = cli.build_parser().parse_args(["sim", os.path.join(ROOT, "examples", "tannuk.txt"), "--profile", os.path.join(ROOT, "profiles", "tannuk.toml")])
        deck = cli._load(args)
        prof = cli._profile(args, deck)
        db = cli._db(args)
        sim = cli._sim_for(deck, prof, db, prof.mulligans, args=args)
        cls.b = enginetest.Bench(deck, prof, db, sim, args, priors={})

    def test_same_list_is_no_change(self):
        r = self.b.paired(dict(self.b.deck.main), seed=3, max_games=200)
        self.assertEqual(r["gain"], 0.0)
        self.assertEqual(r["verdict"], "no clear difference")
        self.assertEqual(r["games"], 200)

    def test_blanks_are_worse(self):
        main = dict(self.b.deck.main)
        cut = [n for n in ("Ragavan, Nimble Pilferer", "Kiki-Jiki, Mirror Breaker", "Dragon's Smile", "Ilharg, the Raze-Boar",
                           "Etali, Primal Storm", "Trumpeting Carnosaur") if n in main]
        new = enginetest.apply(main, ["Blank Card (draw-seven)"] * len(cut), cut)
        r = self.b.paired(new, seed=4, max_games=600)
        self.assertLess(r["gain"], 0)
        self.assertEqual(r["verdict"], "worse")
        self.assertLessEqual(r["games"], 600)


if __name__ == "__main__":
    unittest.main()


class TestManaVariants(unittest.TestCase):
    def test_cuts_least_valuable_first(self):
        import shutil
        from goldfish import analysis
        shutil.copy(os.path.join(ROOT, "examples", "tannuk.txt"), "/tmp/deck.txt")
        req = {"deck": open("/tmp/deck.txt").read(), "profile": "", "args": ""}
        values = [{"card": "Sol Ring", "delta": [0, 0, -0.02, -0.05, -0.08]},
                  {"card": "Bolt Bend", "delta": [0, 0, 0, 0, 0.001]},
                  {"card": "Red Elemental Blast", "delta": [0, 0, 0, 0, 0.0]}]
        try:
            mv = analysis.handle({**req, "step": "mana_variants", "values": values, "adds": []})
        except Exception as e:                           # noqa: BLE001  offline: no card data
            self.skipTest(str(e))
        plus1 = next(s for s in mv["specs"] if s["label"] == "+1 land")
        self.assertEqual(plus1["add"], ["Mountain"])
        self.assertEqual(plus1["cut"], ["Bolt Bend"])                 # least valuable; interaction is cut last
        plus2 = next(s for s in mv["specs"] if s["label"] == "+2 lands")
        self.assertEqual(plus2["cut"], ["Bolt Bend", "Sol Ring"])
