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
        cut = [n for n in ("Sol Ring", "Arcane Signet", "Cursed Mirror", "Ruby Medallion", "Ragavan, Nimble Pilferer",
                           "Sneak Attack") if n in main]            # the mana: blanking it is clearly worse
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


class TestRefineCandidates(unittest.TestCase):
    def test_shares_adds_and_keeps_limits(self):
        from goldfish import analysis
        T = 5
        def card(n, **k):
            return {"name": n, "count": 1, "land": False, "used": True, "mv": 3, "interaction": False, **k}
        meta = {"turn": T, "interaction": 2, "flags": {"GC Add": {"gc": True}},
                "bracket": {"gc_limit": 0, "fast_limit": None},
                "cards": [card("Cut A"), card("Cut B"), card("Cut C"), card("Removal", interaction=True), card("Cut D")]}
        plan = {"swaps": [{"add": "Add 1", "cut": "Cut A"}, {"add": "Add 2", "cut": "Cut B"}], "floor": 2, "skipped": [],
                "cuts_ranked": [{"card": "Removal"}, {"card": "Cut C"}, {"card": "Cut D"}]}
        adds = [{"card": n, "delta": [0, 0, 0, 0, g]} for n, g in
                [("Add 1", .05), ("Add 2", .04), ("GC Add", .03), ("Add 3", .02), ("Add 4", .01), ("Add 5", -.05)]]
        r = analysis.refine_candidates(meta, plan, adds, [{"add": "Add 1", "cut": "Cut A"}, {"add": "Add 2", "cut": "Cut B"}])
        a, b = r["candidates"]
        tried = [s["add"][0] for s in a["specs"] + b["specs"] if s["add"][0] not in ("Add 1", "Add 2")]
        self.assertEqual(len(tried), len(set(tried)))                       # no add tried in two slots
        self.assertNotIn("GC Add", tried)                                    # bracket allows no Game Changers
        self.assertNotIn("Add 5", tried)                                     # clearly worse in the simulator
        self.assertTrue(all(s["cut"][0] == "Cut A" for s in a["specs"] if s["add"][0] != "Add 1"))
        cuts = [s["cut"][0] for s in a["specs"] + b["specs"]]
        self.assertNotIn("Removal", cuts)                                    # interaction floor
        self.assertIn({"label": "Add 1 for Cut C", "add": ["Add 1"], "cut": ["Cut C"], "replaces": "Add 1 for Cut A"}, a["specs"])


class TestMetaSuggestions(unittest.TestCase):
    def test_suggestions_survive_ai_extra(self):
        """The page's call() puts on-device AI readings in req["extra"]; suggestions must come through "cands"."""
        from goldfish import analysis
        req = {"deck": open(os.path.join(ROOT, "examples", "tannuk.txt")).read(), "profile": "", "args": "",
               "extra": {}, "cands": [[], ["Chaos Warp", "Drakuseth, Maw of Flames"], []],
               "extra_names": ["EDH Top 16 staples", "EDHREC recommendations", "gaps"]}
        try:
            m = analysis.handle({**req, "step": "meta"})
        except Exception as e:                            # noqa: BLE001  offline: no card data
            self.skipTest(str(e))
        self.assertEqual(m["cand_sources"]["EDHREC recommendations"], 2)
        self.assertIn("Chaos Warp", m["candidates"])


class TestWorksWith(unittest.TestCase):
    def test_needs_what_the_deck_has(self):
        from goldfish import cli, deckai
        args = cli.build_parser().parse_args(["sim", os.path.join(ROOT, "examples", "tannuk.txt")])
        deck, db = cli._load(args), cli._db(args)
        db.ensure(["Dragon Arch", "Dragonspeaker Shaman", "Goblin Warchief", "Electroduplicate"])
        if db.get("Dragon Arch") is None:
            self.skipTest("offline: no card data")
        v = deckai.DeckView(deck.commanders, dict(deck.main), db, 3)
        self.assertEqual(deckai.needs(db.get("Dragon Arch")), ["multicolored creature"])
        self.assertFalse(deckai.works_with(db.get("Dragon Arch"), v)[0])        # mono-red: no multicolored creatures
        self.assertFalse(deckai.works_with(db.get("Goblin Warchief"), v)[0])    # one Goblin
        self.assertTrue(deckai.works_with(db.get("Dragonspeaker Shaman"), v)[0])  # plenty of Dragons
        self.assertTrue(deckai.works_with(db.get("Electroduplicate"), v)[0])    # any creature
