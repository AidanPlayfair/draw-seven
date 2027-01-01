"""The Rust rules engine (engine/) must play exactly the games the Python engine plays."""

import json
import os
import subprocess
import tempfile
import unittest

from goldfish.rules import run, fast

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipUnless(os.path.exists(fast.BIN), "Rust engine not built (cargo build --release --manifest-path engine/Cargo.toml)")
class TestRustParity(unittest.TestCase):
    def games(self, main, cmd, n, **kw):
        cfg = dict(deck=main, commanders=cmd, games=n, turns=8, seed=7, opponents=3, life=40, draw_first=True, search=True,
                   per_game=True, **kw)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(cfg, f)
        try:
            out = subprocess.run([fast.BIN, f.name, ROOT], capture_output=True, text=True, check=True).stdout
        finally:
            os.unlink(f.name)
        return json.loads(out)["per_game"]

    def test_same_games(self):
        decks = json.load(open(os.path.join(ROOT, "bench", "loo", "engine_decks.json")))[:3]
        for d in decks:
            main = [c["name"] for c in d["cards"] if not c.get("deleted") and c["name"] not in d["commanders"] for _ in range(c.get("q", 1))]
            cmd = d["commanders"]
            for disruption in (0.0, 0.25):
                rs = self.games(main, cmd, 6, disruption=disruption)
                for i, r in enumerate(rs):
                    g, _, prog = run.play_game(main, cmd, 8, 7 * 100003 + i, 3, 40, True, True, None, disruption=disruption)
                    self.assertEqual((g.won, g.win_turn), (r["won"], r["win_turn"]), (cmd, i))
                    for a, b in zip(prog, r["prog"]):
                        self.assertAlmostEqual(a, b, places=9, msg=(cmd, i))

    def test_wrapper_matches(self):
        d = json.load(open(os.path.join(ROOT, "bench", "loo", "engine_decks.json")))[1]
        main = [c["name"] for c in d["cards"] if not c.get("deleted") and c["name"] not in d["commanders"] for _ in range(c.get("q", 1))]
        kw = dict(games=8, turns=6, seed=3, opponents=3, life=40, draw_first=True)
        a = fast.run_games(main, d["commanders"], **kw)
        b = run.run_games(main, d["commanders"], **kw)
        self.assertEqual(a.wins_by_turn, b.wins_by_turn)
        for x, y in zip(a.progress_by_turn, b.progress_by_turn):
            self.assertAlmostEqual(x, y, places=9)

    def test_options_and_records_match(self):
        """Mulligan options, opening hands, stall reasons and stuck cards are the same in both engines."""
        d = json.load(open(os.path.join(ROOT, "bench", "loo", "engine_decks.json")))[2]
        main = [c["name"] for c in d["cards"] if not c.get("deleted") and c["name"] not in d["commanders"] for _ in range(c.get("q", 1))]
        for opts in ({}, {"keep_all": True}, {"force_mull": 1}, {"keep_rule": {"min_lands": 3, "max_lands": 4, "min_cheap": 1, "cheap_mv": 2}}):
            kw = dict(games=6, turns=8, seed=5, opponents=3, life=40, draw_first=True, per_game=True, **opts)
            a = fast.run_games(main, d["commanders"], **kw)
            b = run.run_games(main, d["commanders"], **kw)
            self.assertEqual(a.per_game, b.per_game, opts)
            self.assertEqual(a.stall, b.stall, opts)
            self.assertEqual(a.dead, b.dead, opts)
        self.assertTrue(all(len(pg["hand"]) == 7 for pg in b.per_game if pg["mulls"] <= 1))


class TestEngineRecords(unittest.TestCase):
    def test_keep_all_never_mulligans(self):
        d = json.load(open(os.path.join(ROOT, "bench", "loo", "engine_decks.json")))[0]
        main = [c["name"] for c in d["cards"] if not c.get("deleted") and c["name"] not in d["commanders"] for _ in range(c.get("q", 1))]
        r = run.run_games(main, d["commanders"], games=4, turns=4, seed=2, opponents=3, life=40, keep_all=True, per_game=True)
        self.assertTrue(all(pg["mulls"] == 0 and len(pg["hand"]) == 7 for pg in r.per_game))
        self.assertEqual(set(r.stall), set(run.STALLS))
        self.assertTrue(all(len(pg["stall"]) == 4 for pg in r.per_game))
        r = run.run_games(main, d["commanders"], games=4, turns=4, seed=2, opponents=3, life=40, force_mull=2, per_game=True)
        self.assertTrue(all(pg["mulls"] == 2 and len(pg["hand"]) == 6 for pg in r.per_game))    # one mulligan is free


if __name__ == "__main__":
    unittest.main()
