"""Offline tests: run with `python -m unittest` from the repo root."""

import json
import os
import sys
import tempfile
import unittest

from goldfish.cards import Card, CardDB
from goldfish.decklist import parse_dek, parse_text
from goldfish.profile import Kit, Profile, Tutor, finds_match
from goldfish.sim import Simulator, run_parallel
from goldfish.wincons import board_state_kit


class TestDecklist(unittest.TestCase):
    def test_trailing_commander_block(self):
        body = "\n".join(f"1 Card {i}" for i in range(97)) + "\n1 Sol Ring\n\n1 Uugguu, the Omniplasm\n"
        d = parse_text(body)
        self.assertEqual(d.commanders, ["Uugguu, the Omniplasm"])
        self.assertEqual(sum(d.main.values()), 98)

    def test_sections_and_set_codes(self):
        text = ("Commander\n1 Uugguu, the Omniplasm (MH3) 207 *F*\n\nDeck\n1x Sol Ring (C21) 263\n"
                "5 Forest\n\nSideboard\n1 Counterspell\n")
        d = parse_text(text)
        self.assertEqual(d.commanders, ["Uugguu, the Omniplasm"])
        self.assertEqual(d.main["Forest"], 5)
        self.assertEqual(d.main["Sol Ring"], 1)
        self.assertEqual(d.side["Counterspell"], 1)

    def test_cmdr_tag(self):
        d = parse_text("1 Uugguu, the Omniplasm *CMDR*\n1 Sol Ring\n")
        self.assertEqual(d.commanders, ["Uugguu, the Omniplasm"])

    def test_dek(self):
        xml = ('<?xml version="1.0"?><Deck><Cards CatID="1" Quantity="98" Sideboard="false" Name="Island"/>'
               '<Cards CatID="2" Quantity="1" Sideboard="false" Name="Sol Ring"/>'
               '<Cards CatID="3" Quantity="1" Sideboard="true" Name="Uugguu, the Omniplasm"/></Deck>')
        d = parse_dek(xml)
        self.assertEqual(d.commanders, ["Uugguu, the Omniplasm"])
        self.assertEqual(sum(d.main.values()), 99)


def _db():
    db = CardDB(cache_dir=tempfile.mkdtemp(), offline=True)
    for c in [
        Card("Forest", 0, "Basic Land — Forest", produced="G"),
        Card("Island", 0, "Basic Land — Island", produced="U"),
        Card("Swamp", 0, "Basic Land — Swamp", produced="B"),
        Card("Uugguu, the Omniplasm", 3, "Legendary Creature — Ooze", "{B}{G}{U}", "BGU", "BGU"),
        Card("Combo A", 2, "Artifact"), Card("Combo B", 2, "Creature — Human", colors="B"),
        Card("Tutor", 2, "Sorcery", colors="B"),
        Card("Filler", 3, "Sorcery"),
    ]:
        db.add(c)
    return db


class TestSim(unittest.TestCase):
    def test_predicates(self):
        c = Card("X", 2, "Instant", colors="U")
        self.assertTrue(finds_match("instant mv<=2 | sorcery mv<=2", c))
        self.assertFalse(finds_match("green creature", c))

    def test_no_key_cards_keeps_on_lands(self):
        import random
        db = _db()
        cards = ["Forest"] * 38 + ["Filler"] * 61
        sim = Simulator(cards, db.get("Uugguu, the Omniplasm"), db, Profile())
        sizes = [sim.deal(random.Random(i))[1] for i in range(200)]
        self.assertGreater(sum(s == 7 for s in sizes), 120)   # most 7s have 2-4 lands and are kept

    def test_two_card_combo_runs(self):
        db = _db()
        cards = ["Forest"] * 12 + ["Island"] * 12 + ["Swamp"] * 12 + ["Combo A", "Combo B", "Tutor"] + ["Filler"] * 60
        prof = Profile(kits=[Kit("A+B", [{"Combo A": 2}, {"Combo B": 2}], commander=True, setup={"Combo A", "Combo B"})],
                       tutors=[Tutor("Tutor", 2, "any")], keep_if_any={"Tutor"})
        sim = Simulator(cards, db.get("Uugguu, the Omniplasm"), db, prof)
        res, _ = run_parallel(sim, 400, seed=3, workers=1)
        cum = res.cumulative()
        self.assertEqual(cum[0], 0.0)                      # can't cast Uugguu + pieces on turn 1
        self.assertGreater(cum[-1], 0.0)
        self.assertTrue(all(a <= b for a, b in zip(cum, cum[1:])))

    def test_paired_compare_adds_wins(self):
        db = _db()
        base = ["Forest"] * 12 + ["Island"] * 12 + ["Swamp"] * 12 + ["Combo A", "Combo B"] + ["Filler"] * 61
        plus = base[:-1] + ["Tutor"]
        prof = Profile(kits=[Kit("A+B", [{"Combo A": 2}, {"Combo B": 2}], setup={"Combo A", "Combo B"})],
                       tutors=[Tutor("Tutor", 2, "any")])
        cmd = db.get("Uugguu, the Omniplasm")
        a, b = Simulator(base, cmd, db, prof), Simulator(plus, cmd, db, prof)
        ra, rb = run_parallel(a, 600, seed=5, workers=1, sim_b=b)
        self.assertGreaterEqual(rb.cumulative()[-1], ra.cumulative()[-1])

    def test_board_state(self):
        db = _db()
        k = board_state_kit("test", ["Uugguu, the Omniplasm", "Combo A|Combo B"], db, "Uugguu, the Omniplasm")
        self.assertTrue(k.commander)
        self.assertEqual(k.slots, [{"Combo A": 2, "Combo B": 2}])


if __name__ == "__main__":
    unittest.main()


class TestNewFeatures(unittest.TestCase):
    def test_colour_check_blocks_offcolour(self):
        db = _db()
        db.add(Card("Blue Piece", 2, "Artifact", "{U}{U}", "U", "U"))
        # only Swamps and Forests: Uugguu can't even be cast, and UU pieces can't be paid
        cards = ["Forest"] * 18 + ["Swamp"] * 18 + ["Blue Piece", "Combo B"] + ["Filler"] * 61
        prof = Profile(kits=[Kit("A+B", [{"Blue Piece": 2}, {"Combo B": 2}], commander=False)])
        sim = Simulator(cards, db.get("Uugguu, the Omniplasm"), db, prof)
        res, _ = run_parallel(sim, 300, seed=2, workers=1)
        self.assertEqual(res.cumulative()[-1], 0.0)
        sim.check_colors = False
        res2, _ = run_parallel(sim, 300, seed=2, workers=1)
        self.assertGreater(res2.cumulative()[-1], 0.0)

    def test_auto_fill_roles(self):
        from goldfish.profile import auto_fill
        db = _db()
        db.add(Card("Talisman X", 2, "Artifact", "{2}", "", "", produced="UB", oracle="{T}: Add {U} or {B}."))
        db.add(Card("Tutor Spell", 2, "Sorcery", "{1}{B}", "B", "B", oracle="Search your library for a card, put it into your hand."))
        p = Profile()
        added = auto_fill(p, ["Talisman X", "Tutor Spell", "Forest"], db, "BGU")
        self.assertIn("Talisman X", p.rocks)
        self.assertEqual(p.tutors[0].name, "Tutor Spell")
        self.assertEqual(len(added), 2)

    def test_warped_jewel_is_free_draw(self):
        # a rock that draws, warped by a card that grants warp: needs 3 free, costs nothing net
        from goldfish.profile import auto_fill
        db = _db()
        db.add(Card("Jewel", 6, "Artifact", "{6}", "", "", produced="WUBRG",
                    oracle="When Jewel enters, draw three cards.\n{T}: Add three mana of any one color."))
        db.add(Card("Granter", 4, "Legendary Creature — Dwarf", "{2}{R}{R}", "R", "R",
                    oracle="Artifact cards and red creature cards in your hand have warp {2}{R}."))
        p = Profile()
        auto_fill(p, ["Jewel", "Granter"], db, "R")
        self.assertEqual(p.draw["Jewel"], {"cost": 0, "needs": 3, "cards": 3})
        p2 = Profile()
        auto_fill(p2, ["Jewel"], db, "R")                  # no warp: pay 6
        self.assertEqual(p2.draw["Jewel"], {"cost": 6, "cards": 3})

    def test_cheat_kind_alternatives(self):
        from goldfish import forge
        from goldfish.sim import _kind_ok
        self.assertEqual(forge.valid_kind("Creature.Red,Creature.Artifact"), {"kind": "red|artifact"})   # Purphoros
        self.assertEqual(forge.valid_kind("Artifact,Creature"), {})
        self.assertEqual(forge.valid_kind("Creature.Goblin+YouCtrl"), {"kind": "goblin"})
        self.assertTrue(_kind_ok(Card("Big Robot", 7, "Artifact Creature — Golem"), "red|artifact"))
        self.assertFalse(_kind_ok(Card("Elf", 1, "Creature — Elf", colors="G"), "red|artifact"))

    def test_conditional_combo(self):
        from goldfish.wincons import Combo
        c = Combo("1", ["A", "B"], {}, False, ["Near-infinite lifeloss"], prerequisites="sufficient creatures")
        self.assertTrue(c.wins and c.conditional)

    def test_template_slot(self):
        from goldfish import wincons
        db = _db()
        wincons._TEMPLATE_MEMO["t:zombie"] = ["Combo B"]
        cb = wincons.Combo("1", ["Combo A"], {"Combo A": "B"}, False, ["Infinite lifeloss"],
                           templates=[("A Zombie", "t:zombie", 1)])
        k = wincons.combo_to_kit(cb, db, {}, {"Combo A", "Combo B"})
        self.assertEqual(k.slots[-1], {"Combo B": 2})
        self.assertIsNone(wincons.combo_to_kit(cb, db, {}, {"Combo A"}))

    def test_mulligan_tuner_runs(self):
        from goldfish import optimize as opt
        db = _db()
        cards = ["Forest"] * 12 + ["Island"] * 12 + ["Swamp"] * 12 + ["Combo A", "Combo B"] + ["Filler"] * 61
        prof = Profile(kits=[Kit("A+B", [{"Combo A": 2}, {"Combo B": 2}], setup={"Combo A", "Combo B"})])
        out = opt.tune_mulligans(cards, db.get("Uugguu, the Omniplasm"), db, prof, games=100)
        self.assertTrue(len(out) >= 10)


class TestWinStates(unittest.TestCase):
    def test_altwin_replaces_payoff(self):
        from goldfish.profile import AltWin
        from goldfish.winstates import derive_altwin_kits, parse_alt
        db = _db()
        db.add(Card("Helix Pinnacle", 1, "Enchantment"))
        engine = Kit("Loop", [{"Combo A": 2}, {"Combo B": 2}, {"Blood Artist": 2}], produces={"mana"}, payoff_slot=-1)
        ks = derive_altwin_kits([engine], [AltWin("Helix Pinnacle", "mana", True)], db)
        self.assertEqual(len(ks), 1)
        self.assertEqual(ks[0].slots, [{"Combo A": 2}, {"Combo B": 2}, {"Helix Pinnacle": 1}])
        self.assertEqual(parse_alt("Helix Pinnacle").needs, "mana")
        self.assertEqual(derive_altwin_kits([engine], [AltWin("Felidar Sovereign", "life")], db), [])

    def test_damage_threshold(self):
        from goldfish.profile import Threshold
        db = _db()
        db.add(Card("Bear", 2, "Creature — Bear", "{1}{G}", "G", "G", power=2.0))
        cards = ["Forest"] * 36 + ["Bear"] * 63
        prof = Profile(thresholds=[Threshold("beatdown", "damage", 6)], max_turn=6)
        sim = Simulator(cards, db.get("Uugguu, the Omniplasm"), db, prof, mulligans=0)
        res, _ = run_parallel(sim, 200, seed=1, workers=1)
        cum = res.cumulative()
        self.assertEqual(cum[1], 0.0)            # bears cast on T2 attack on T3 at the earliest
        self.assertGreater(cum[-1], 0.9)
        self.assertEqual(set(res.by_kit), {"beatdown"})


class TestWebPage(unittest.TestCase):
    def test_every_module_is_loaded_by_the_web_page(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        html = open(os.path.join(here, "web", "index.html")).read()
        for f in os.listdir(os.path.join(here, "goldfish")):
            if f.endswith(".py") and f != "__main__.py":
                self.assertIn(f"goldfish/{f}", html, f"web/index.html doesn't load goldfish/{f}")
        for f in os.listdir(os.path.join(here, "goldfish", "rules")):
            if f.endswith(".py"):
                self.assertIn(f"goldfish/rules/{f}", html, f"web/index.html doesn't load goldfish/rules/{f}")


class TestDig(unittest.TestCase):
    def _deck(self, db, pieces, n_filler):
        return ["Forest"] * 12 + ["Island"] * 12 + ["Swamp"] * 12 + pieces + ["Filler"] * n_filler

    def test_finite_dig_returns_pieces(self):
        from goldfish.profile import DigEngine
        db = _db()
        cards = self._deck(db, ["Combo A", "Combo B"], 61)
        kit = Kit("A+B", [{"Combo A": 2}, {"Combo B": 2}], commander=False, setup={"Combo A", "Combo B"})
        no_dig = Simulator(cards, db.get("Uugguu, the Omniplasm"), db, Profile(kits=[kit]))
        dig = Simulator(cards, db.get("Uugguu, the Omniplasm"), db,
                        Profile(kits=[kit], digs=[DigEngine("Mill", card="", commander=True, cost=1, mill=6,
                                                            returns="permanent mv<=3", per_turn=4)]))
        dig.check_colors = no_dig.check_colors = False
        a, b = run_parallel(no_dig, 300, seed=4, workers=1)[0], run_parallel(dig, 300, seed=4, workers=1)[0]
        self.assertGreater(b.cumulative()[-1], a.cumulative()[-1])
        self.assertTrue(any("dug" in k for k in b.by_kit))

    def test_graveyard_slot_and_infinite_dig(self):
        db = _db()
        cards = self._deck(db, ["Combo A", "Combo B"], 61)
        engine = Kit("Engine", [{"Combo A": 2}], commander=False, engine=True, produces={"dig"},
                     setup={"Combo A"})
        payoff = Kit("Reanimate B", [{"Combo B@gy": 0}], commander=False)
        sim = Simulator(cards, db.get("Uugguu, the Omniplasm"), db, Profile(kits=[engine, payoff]))
        sim.check_colors = False
        res, _ = run_parallel(sim, 300, seed=6, workers=1)
        self.assertTrue(res.by_kit and all("milled the library" in k for k in res.by_kit))


class TestFormats(unittest.TestCase):
    def test_guess_and_legality(self):
        from goldfish.formats import FORMATS, guess_format, legality_problems
        db = _db()
        db.add(Card("Bolt", 1, "Instant", legalities={"modern": "legal", "pauper": "legal"}))
        db.add(Card("Rare Thing", 2, "Creature", legalities={"modern": "legal", "pauper": "not_legal"}))
        d = parse_text("4 Bolt\n4 Rare Thing\n20 Forest\n32 Filler\n")
        self.assertEqual(guess_format(d).key, "constructed")
        probs = legality_problems(d, db, FORMATS["pauper"])
        self.assertTrue(any("Rare Thing" in p for p in probs))
        d.main["Bolt"] = 5
        self.assertTrue(any("5 copies of Bolt" in p for p in legality_problems(d, db, FORMATS["modern"])))

    def test_on_the_play_sees_one_card_fewer(self):
        from goldfish.formats import FORMATS
        db = _db()
        # a kit that needs 8 specific cards seen by turn 1: possible on the draw only
        cards = ["Combo A"] * 30 + ["Filler"] * 30
        prof = Profile(kits=[Kit("needs the draw", [{"Combo A": 0}] , commander=False)])
        sim = Simulator(cards, None, db, prof, mulligans=0, fmt=FORMATS["modern"])
        self.assertTrue(sim.on_play)
        self.assertEqual(len(sim.cards), 60)
        res, _ = run_parallel(sim, 200, seed=1, workers=1)
        self.assertGreater(res.cumulative()[0], 0.9)          # 30 of 60 are Combo A: almost always in 7

    def test_no_free_mulligan_in_1v1(self):
        from goldfish.formats import FORMATS
        db = _db()
        sim = Simulator(["Forest"] * 60, None, db, Profile(keep_if_any={"Nope"}), mulligans=3, fmt=FORMATS["modern"])
        import random
        _, size = sim.deal(random.Random(1))
        self.assertEqual(size, 4)           # never keeps (no key card): 7 -> 6 -> 5 -> 4


class TestLimited(unittest.TestCase):
    def test_builds_two_colour_decks(self):
        from collections import Counter
        from goldfish import limited as lim
        db = CardDB(cache_dir=tempfile.mkdtemp(), offline=True)
        for col, land in (("R", "Mountain"), ("G", "Forest"), ("U", "Island")):
            db.add(Card(land, 0, f"Basic Land — {land}", produced=col))
            for i in range(14):
                db.add(Card(f"{col} Bear {i}", 2, "Creature — Bear", "{1}{%s}" % col, col, col,
                            power=2.0, toughness=2.0, rarity="common"))
            for i in range(6):
                db.add(Card(f"{col} Bolt {i}", 1, "Instant", "{%s}" % col, col, col, rarity="common",
                            oracle="Deal 3 damage to target creature." if col != "U" else "Draw a card."))
        pool = Counter({n: 1 for n in db._cards and [c.name for c in db._cards.values()] if "Basic" not in db.get(n).type_line})
        builds = lim.build_options(pool, db, {}, n_options=2, allow_splash=False)
        self.assertEqual(len(builds), 2)
        for b in builds:
            self.assertEqual(len(b.spells) + sum(b.lands.values()), 40)
            self.assertEqual(len(b.colors), 2)
        self.assertIn("RG", {b.colors for b in builds} | {b.colors[::-1] for b in builds})

    def test_ratings_file(self):
        from goldfish import limited as lim
        path = os.path.join(tempfile.mkdtemp(), "r.csv")
        with open(path, "w") as f:
            f.write("Name,GIH WR\nGood Card,60.0%\nBad Card,50.0%\n")
        r = lim.load_ratings_file(path)
        self.assertGreater(r["Good Card"], r["Bad Card"])


class TestSpellbookLocal(unittest.TestCase):
    def test_local_find(self):
        import io
        from collections import Counter
        from goldfish import wincons
        from goldfish.decklist import Deck
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import build_spellbook_index as bsi

        def var(i, cards, ident="B", feat="Infinite lifeloss"):
            return {"id": str(i), "status": "OK", "identity": ident, "requires": [],
                    "uses": [{"card": {"name": c}, "zoneLocations": ["B"], "mustBeCommander": False} for c in cards],
                    "produces": [{"feature": {"name": feat}}]}
        export = json.dumps({"variants": [var(1, ["A", "B"]), var(2, ["A", "C"]), var(3, ["A", "D", "E"]),
                                          var(4, ["A", "Z"], ident="R")]})
        data = bsi.compact(bsi.iter_variants(io.StringIO(export)))
        wincons._LOCAL = None
        by_card = {}
        for i, row in enumerate(data["variants"]):
            for u in row[1]:
                by_card.setdefault(u[0], []).append(i)
        data["by_card"] = by_card
        data["ident"] = {"Cmd": {"B"}}
        deck = Deck(commanders=["Cmd"], main=Counter({"A": 1, "B": 1, "D": 1}))
        res = wincons._local_find(deck, data)
        self.assertEqual([v["id"] for v in res["included"]], ["1"])
        self.assertEqual(sorted(v["id"] for v in res["almostIncluded"]), ["2", "3"])   # 4 is off-colour


class TestPlan(unittest.TestCase):
    def test_keeps_minimum_interaction(self):
        from goldfish.analysis import plan
        cards = [{"name": n, "count": 1, "mv": 2, "type": "Instant", "land": False, "interaction": i, "used": u, "roles": []}
                 for n, i, u in [("Bolt", True, False), ("Counter", True, False), ("Filler", False, False),
                                 ("Engine", False, True), ("Forest", False, False)]]
        cards[-1]["land"] = True
        meta = {"turn": 2, "cards": cards, "interaction": 2}
        values = [{"card": "Engine", "delta": [0, -0.10]}]
        adds = [{"card": "A", "delta": [0, 0.05]}, {"card": "B", "delta": [0, 0.04]}, {"card": "C", "delta": [0, 0.03]}]
        p = plan(meta, values, adds, min_interaction=1, max_swaps=8)
        cuts = [s["cut"] for s in p["swaps"]]
        self.assertEqual(len(cuts), 2)                 # Filler and one interaction piece; never Engine or a land
        self.assertIn("Filler", cuts)
        self.assertNotIn("Engine", cuts)
        self.assertEqual(p["interaction_after"], 1)
        p = plan(meta, values, adds, min_interaction=None, max_swaps=8)   # blank: keep what you have
        self.assertEqual([s["cut"] for s in p["swaps"]], ["Filler"])


class TestBracket(unittest.TestCase):
    def test_game_changer_needs_a_game_changer_slot(self):
        from goldfish.analysis import plan
        from goldfish.suggest import deck_bracket
        self.assertEqual(deck_bracket(6, 2, 0), 4)
        self.assertEqual(deck_bracket(3, 0, 1), 4)
        self.assertEqual(deck_bracket(2, 0, 0), 3)
        self.assertEqual(deck_bracket(7, 0, 0), 5)
        cards = [{"name": n, "count": 1, "mv": 2, "type": "Instant", "land": False, "interaction": False, "used": False,
                  "roles": [], "gc": g, "fast": False} for n, g in [("Filler", False), ("OldGC", True)]]
        meta = {"turn": 2, "cards": cards, "interaction": 0, "flags": {"Tutor": {"gc": True, "fast": False}},
                "bracket": {"gc_limit": 1, "fast_limit": 0}}
        p = plan(meta, [], [{"card": "Tutor", "delta": [0, 0.05]}], None)
        self.assertEqual([(s["add"], s["cut"]) for s in p["swaps"]], [("Tutor", "OldGC")])
        self.assertEqual(p["gc_after"], 1)


class TestMechanics(unittest.TestCase):
    def test_text_detection(self):
        from goldfish.profile import auto_fill, is_clone
        db = _db()
        add = lambda n, mv, t, o, **k: db.add(Card(n, mv, t, k.get("cost", ""), k.get("col", ""), k.get("col", ""),
                                                   produced=k.get("prod", ""), oracle=o))
        add("Ritual", 1, "Instant", "Add {B}{B}{B}.", col="B")
        add("Petal", 0, "Artifact", "{T}, Sacrifice this artifact: Add one mana of any color.", prod="WUBRG")
        add("Diamond", 2, "Artifact", "If this artifact would enter, you may discard a land card instead. If you do, put it "
                                      "onto the battlefield. {T}: Add one mana of any color.", prod="WUBRG")
        add("Growth", 2, "Sorcery", "Search your library for a basic land card, put that card onto the battlefield tapped, then shuffle.")
        add("Entombish", 1, "Instant", "Search your library for a card, put that card into your graveyard, then shuffle.")
        add("Order", 4, "Sorcery", "As an additional cost, sacrifice a green creature. Search your library for a green creature "
                                   "card, put it onto the battlefield, then shuffle.")
        add("Recruiter", 3, "Creature — Human", "When this creature enters, search your library for a creature card with "
                                                "mana value 2 or less, reveal it, put it into your hand, then shuffle.")
        add("Arena", 3, "Enchantment", "At the beginning of your upkeep, you draw a card and you lose 1 life.")
        add("Wheel", 3, "Sorcery", "Each player discards their hand, then draws seven cards.")
        add("Copycat", 4, "Creature — Shapeshifter", "You may have this creature enter as a copy of any creature on the battlefield.")
        p = Profile()
        auto_fill(p, ["Ritual", "Petal", "Diamond", "Growth", "Entombish", "Order", "Recruiter", "Arena", "Wheel"], db, "BGU")
        self.assertEqual(p.oneshot["Ritual"]["gain"], 2)
        self.assertIn("Petal", p.oneshot)
        self.assertIn("Diamond", p.land_mox)
        self.assertEqual(p.rocks["Growth"]["gain"], 1)
        t = {x.name: x for x in p.tutors}
        self.assertEqual(t["Entombish"].timing, "graveyard")
        self.assertEqual(t["Order"].timing, "battlefield")
        self.assertEqual(t["Recruiter"].finds, "mv<=2 creature")
        self.assertTrue(p.draw["Arena"]["per_turn"])
        self.assertEqual(p.draw["Wheel"]["cards"], 4)
        self.assertTrue(is_clone(db.get("Copycat")))

    def test_tapped_lands_and_graveyard_tutor(self):
        db = _db()
        db.add(Card("Tapland", 0, "Land", "", "", "", produced="B", oracle="This land enters tapped. {T}: Add {B}."))
        sim = Simulator(["Tapland"] * 40 + ["Filler"] * 59, db.get("Uugguu, the Omniplasm"), db, Profile())
        self.assertEqual(sim.mana_by_turn(["Tapland"] * 3, 3), [0, 1, 2])
        sim2 = Simulator(["Swamp"] * 40 + ["Filler"] * 59, db.get("Uugguu, the Omniplasm"), db, Profile())
        self.assertEqual(sim2.mana_by_turn(["Swamp"] * 3, 3), [1, 2, 3])
        # Entomb puts the reanimation target in the graveyard; the spell brings it back
        db.add(Card("Fatty", 8, "Creature — Demon", "", "B", "B"))
        db.add(Card("Reanimate", 1, "Sorcery", "{B}", "B", "B"))
        prof = Profile(tutors=[Tutor("Entomb", 1, "any", "graveyard")],
                       kits=[Kit("Reanimate Fatty", [{"Fatty@gy": 0}, {"Reanimate": 1}], commander=False)])
        cards = ["Swamp"] * 40 + ["Fatty", "Reanimate", "Entomb"] + ["Filler"] * 56
        sim3 = Simulator(cards, db.get("Uugguu, the Omniplasm"), db, prof)
        sim3.check_colors = False
        order = ["Entomb", "Reanimate", "Swamp", "Swamp", "Filler", "Filler", "Filler"] + ["Swamp"] * 10 + ["Fatty"] + ["Filler"] * 81
        self.assertTrue(sim3.check(order, 7, 2))


class TestEngines(unittest.TestCase):
    def test_zones_and_summoning_sickness(self):
        from goldfish.wincons import Combo, combo_to_kit
        db = _db()
        for n, t in [("Druidish", "Creature — Elf"), ("Reanimate", "Sorcery"), ("Fatty", "Creature — Demon"), ("Wincard", "Instant")]:
            db.add(Card(n, 2, t, "{1}{G}", "G", "G"))
        cb = Combo("1", ["Druidish", "Reanimate", "Fatty", "Wincard"], {"Druidish": "B", "Reanimate": "H", "Fatty": "G", "Wincard": "L"},
                   False, ["Win the game"], prerequisites="Druidish does not have summoning sickness.")
        k = combo_to_kit(cb, db, {}, set())
        self.assertEqual(k.slots, [{"Druidish": 2}, {"Reanimate": 0}, {"Fatty@gy": 0}, {"Wincard@lib": 0}])
        self.assertEqual(k.earlier, {"Druidish"})

    def test_library_slot_reducer_drops_keys(self):
        db = _db()
        db.add(Card("Inspector", 3, "Artifact Creature", "{3}", "", ""))
        db.add(Card("Big Artifact", 5, "Artifact", "{5}", "", ""))
        db.add(Card("Explorer", 2, "Enchantment", "{G}", "G", "G"))
        db.add(Card("Key", 1, "Artifact", "{1}", "", ""))
        db.add(Card("Ringo", 1, "Artifact", "{1}", "", ""))
        prof = Profile(reducers={"Inspector": {"cost": 3, "amount": 1, "finds": "artifact"}},
                       land_drops={"Explorer": {"cost": 1, "extra": 1}},
                       untappers={"Key": {"cost": 1, "pay": 1}}, rocks={"Ringo": {"cost": 1, "gain": 2}})
        sim = Simulator(["Swamp"] * 40 + ["Ringo", "Key", "Inspector", "Explorer", "Big Artifact"] + ["Filler"] * 54,
                        db.get("Uugguu, the Omniplasm"), db, prof)
        # extra land drop from turn 2 when there are lands to play
        self.assertEqual(sim.mana_by_turn(["Explorer"] + ["Swamp"] * 6, 3), [0, 3, 5])   # left over after casting it
        # Sol-Ring-like rock + key: the key adds (2 - 1) a turn once both are out
        self.assertEqual(sim.mana_by_turn(["Ringo", "Key", "Swamp", "Swamp", "Swamp", "Swamp"], 4)[-1], 4 + 2 + 1)
        sim.mana_by_turn(["Inspector"] + ["Swamp"] * 6, 4)
        self.assertEqual(sim._reducers, ["Inspector"])
        self.assertEqual(sim._reduced("Big Artifact", 5, ("Inspector",)), 4)

    def test_auto_dig_from_commander_text(self):
        from goldfish.profile import auto_digs
        db = _db()
        db.add(Card("Tayamish", 4, "Legendary Creature — Elemental", "{1}{W}{B}{G}", "WBG", "WBG", oracle=(
            "Each other creature you control enters with an additional vigilance counter on it.\n{3}, Remove three counters "
            "from among creatures you control: Mill three cards, then return a permanent card with mana value 3 or less "
            "from your graveyard to the battlefield.")))
        p = Profile()
        auto_digs(p, db.get("Tayamish"))
        d = p.digs[0]
        self.assertEqual((d.cost, d.mill, d.counters, d.counter_per_creature, d.returns), (3, 3, 3, 1, "permanent mv<=3"))


class TestMoreMechanics(unittest.TestCase):
    def test_doublers_and_alt_costs(self):
        from goldfish.sim import alt_cost
        db = _db()
        db.add(Card("Reflection", 3, "Enchantment", "{3}", "", ""))
        db.add(Card("Pitch", 5, "Instant", "{3}{U}{U}", "U", "U", oracle="You may pay 1 life and exile a blue card from your hand rather than pay this spell's mana cost."))
        db.add(Card("Convoker", 5, "Instant", "{4}{G}", "G", "G", keywords=["Convoke"]))
        db.add(Card("Probe", 1, "Sorcery", "{U/P}", "U", "U"))
        db.add(Card("Dork", 1, "Creature — Elf", "{G}", "G", "G"))
        self.assertEqual(alt_cost(db.get("Pitch")), {"free": True})
        self.assertEqual(alt_cost(db.get("Probe")), {"phyrexian": 1})
        prof = Profile(doublers={"Reflection": {"cost": 3, "land_extra": 1, "perm_mult": 2}},
                       rocks={"Dork": {"cost": 1, "gain": 1}})
        cards = ["Swamp"] * 40 + ["Reflection", "Pitch", "Convoker", "Probe", "Dork"] + ["Filler"] * 54
        sim = Simulator(cards, db.get("Uugguu, the Omniplasm"), db, prof)
        # T1 dork (0 left), T2 2 lands + dork = 3 -> Reflection (0 left), T3 3 lands x2 + dork x2 = 8
        self.assertEqual(sim.mana_by_turn(["Dork", "Reflection"] + ["Swamp"] * 5, 3), [0, 0, 8])
        self.assertEqual(sim._effective("Pitch", 5, (), (0, 0, 3)), 0)
        self.assertEqual(sim._effective("Probe", 1, (), (0, 0, 3)), 0)
        self.assertEqual(sim._effective("Convoker", 5, (), (2, 0, 3)), 2)   # 2 creatures + the commander

    def test_untap_all_and_drains(self):
        from goldfish.profile import auto_fill, read_drains
        db = _db()
        db.add(Card("Harvest", 3, "Instant", "{1}{G}{G}", "G", "G", oracle="Target player untaps all basic lands they control."))
        db.add(Card("Eriettish", 3, "Legendary Creature — Human Warlock", "{1}{W}{B}", "WB", "WB", power=2.0, toughness=4.0, oracle=(
            "At the beginning of your end step, each opponent loses X life and you gain X life, where X is the number of Auras you control.")))
        p = Profile()
        auto_fill(p, ["Harvest"], db, "G")
        self.assertEqual(p.oneshot["Harvest"], {"gain": -3, "per_land": 1, "colors": "*"})
        d = read_drains(db.get("Eriettish"), True)
        self.assertEqual((d[0]["when"], d[0]["count"]), ("end", "aura"))
        db.add(Card("Pacifism-ish", 2, "Enchantment — Aura", "{1}{W}", "W", "W", oracle="Enchant creature\nEnchanted creature can't attack or block."))
        db.add(Card("Plains", 0, "Basic Land — Plains", produced="W"))
        db.add(Card("Scrubland", 0, "Land — Plains Swamp", produced="WB"))
        prof = Profile(drains=d, opponents=3, life=40)
        cards = ["Scrubland"] * 40 + ["Pacifism-ish"] * 30 + ["Filler"] * 29
        sim = Simulator(cards, db.get("Eriettish"), db, prof)
        sim.check_colors = False
        order = ["Scrubland", "Scrubland", "Scrubland", "Pacifism-ish", "Pacifism-ish", "Pacifism-ish", "Pacifism-ish",
                 "Scrubland", "Pacifism-ish", "Scrubland", "Pacifism-ish"] + ["Filler"] * 88
        dmg = sim.damage_by_turn(order, 7, 4)
        self.assertGreater(dmg["dealt"][-1], 3 * 3)          # auras on (assumed) opposing creatures drain every end step


class TestCopyEngine(unittest.TestCase):
    def test_gray_merchant_with_uugguu_is_lethal(self):
        from goldfish.engines import copy_engines
        db = _db()
        ug = Card("Oozy Commander", 3, "Legendary Creature — Ooze", "{B}{G}{U}", "BGU", "BGU", power=3.0, oracle=(
            "Whenever another nontoken Ooze creature you control dies, create two tokens that are copies of that creature, "
            "except they're 2/2 and they aren't legendary."))
        db.add(ug)
        db.add(Card("Merchant", 5, "Creature — Zombie", "{3}{B}{B}", "B", "B", power=2.0, oracle=(
            "When this creature enters, each opponent loses X life, where X is your devotion to black.")))
        db.add(Card("Imagey", 2, "Creature — Illusion", "{1}{U}", "U", "U", oracle="You may have this creature enter as a copy of any creature on the battlefield."))
        db.add(Card("Seer", 1, "Creature — Vampire", "{B}", "B", "B", oracle="Sacrifice a creature: Scry 1."))
        db.add(Card("Leyliney", 4, "Enchantment", "{2}{G}{G}", "G", "G", oracle="Creatures you control are the chosen type in addition to their other types."))
        db.add(Card("Tri", 0, "Land", produced="BGU"))
        engs = copy_engines({"Oozy Commander": ug}, ["Oozy Commander"])
        self.assertEqual((engs[0].copies, engs[0].ctype), (2, "ooze"))
        prof = Profile(opponents=3, life=40, enablers={"Leyliney": 4}, copy_engines=engs)
        cards = ["Tri"] * 40 + ["Merchant", "Imagey", "Seer", "Leyliney"] + ["Filler"] * 55
        sim = Simulator(cards, ug, db, prof)
        sim.check_colors = False
        order = ["Tri"] * 5 + ["Leyliney", "Seer"] + ["Tri"] * 6 + ["Merchant", "Imagey"] + ["Filler"] * 85
        d = sim.damage_by_turn(order, 7, 8)
        self.assertGreaterEqual(d["dealt"][-1], 120)       # Gray + clone + two sacrifices: 40 a player


class TestAutoProfile(unittest.TestCase):
    def test_merge_llm_checks_cards(self):
        from collections import Counter
        from goldfish.autoprofile import merge_llm, to_toml
        from goldfish.decklist import Deck
        db = _db()
        for n in ("Gray Merchant of Asphodel", "Phantasmal Image", "Viscera Seer"):
            db.add(Card(n, 2, "Creature", "{1}{B}", "B", "B"))
        deck = Deck(commanders=["Uugguu, the Omniplasm"], main=Counter({"Gray Merchant of Asphodel": 1, "Phantasmal Image": 1, "Viscera Seer": 1}))
        answer = """```toml
[[kit]]
name = "Gray drain"
enabler = true
slots = [{ "Gray Merchant of Asphodel" = 5 }, { "Phantasmal image" = 2 }, { "Viscera Seer" = 1 }]

[[kit]]
name = "Made up"
slots = [{ "Black Lotus" = 0 }, { "Viscera Seer" = 1 }]
```"""
        kits, notes = merge_llm(Profile(), deck, db, answer)
        self.assertEqual([k.name for k in kits], ["AI: Gray drain"])
        self.assertIn({"Phantasmal Image": 2}, kits[0].slots)            # case fixed to the deck's name
        self.assertTrue(any("Black Lotus" in n for n in notes))
        p = Profile(name="x", kits=kits)
        path = os.path.join(tempfile.mkdtemp(), "p.toml")
        with open(path, "w") as f:
            f.write(to_toml(p))
        from goldfish.profile import load_profile
        self.assertEqual(load_profile(path).kits[0].slots, kits[0].slots)   # round-trips


class TestCardNames(unittest.TestCase):
    def test_alternate_names_duplicates_unknown(self):
        from collections import Counter
        from goldfish.cards import norm
        from goldfish.decklist import Deck, check_names
        from goldfish.profile import canonical_names
        db = _db()
        tower = Card("Phyrexian Tower", 0, "Legendary Land", oracle="{T}, Sacrifice a creature: Add {B}{B}.")
        db.add(tower)
        db._cards[norm("Starfleet HQ, Under Assault")] = tower          # how the fuzzy lookup stores a flavour name
        deck = Deck(commanders=["Uugguu, the Omniplasm"],
                    main=Counter({"Starfleet HQ, Under Assault": 1, "Phyrexian Tower": 1, "Swamp": 5}))
        notes = check_names(deck, db)
        kinds = {(w, k) for w, _, k in notes}
        self.assertIn(("Starfleet HQ, Under Assault", "alternate name"), kinds)
        self.assertTrue(any(k == "duplicate" for _, _, k in notes))
        self.assertEqual(deck.main["Phyrexian Tower"], 2)
        p = Profile(kits=[Kit("x", [{"Starfleet HQ, Under Assault": 0}, {"Swamp": 0}])])
        self.assertEqual(canonical_names(p, db), 1)
        self.assertEqual(p.kits[0].slots[0], {"Phyrexian Tower": 0})


class TestOpponentDraws(unittest.TestCase):
    def test_nekusar_pings_on_draws_and_wheels(self):
        from goldfish.profile import read_drains
        db = _db()
        nek = Card("Nekusarish", 5, "Legendary Creature — Zombie Wizard", "{2}{U}{B}{R}", "UBR", "UBR", power=2.0, oracle=(
            "At the beginning of each player's draw step, that player draws an additional card.\n"
            "Whenever an opponent draws a card, Nekusarish deals 1 damage to that player."))
        db.add(nek)
        db.add(Card("Wheelish", 3, "Sorcery", "{2}{R}", "R", "R", oracle="Each player discards their hand, then draws seven cards."))
        db.add(Card("Tri", 0, "Land", produced="UBR"))
        d = read_drains(nek, True)
        self.assertEqual((d[0]["when"], d[0]["amount"]), ("opp_draw", 1))
        sim = Simulator(["Tri"] * 40 + ["Wheelish"] + ["Filler"] * 58, nek, db, Profile(drains=d, opponents=3, life=40))
        sim.check_colors = False
        order = ["Tri"] * 9 + ["Wheelish"] + ["Filler"] * 89
        dmg = sim.damage_by_turn(order, 7, 7)
        # Nekusar out on turn 5; turn 6: wheel (3 opponents x 7) + their draw steps (2 cards each) ...
        self.assertGreaterEqual(dmg["dealt"][-1], 3 * 7 + 3 * 2)


def _race(cmd, cards, order, T=6, opp=3, life=40, hsz=7):
    """Damage race for a hand-built deck: returns the race output."""
    db = _db()
    for c in [cmd] + [c for c in cards if isinstance(c, Card)]:
        db.add(c)
    db.add(Card("Tri", 0, "Land", produced="WUBRG"))
    names = [c.name if isinstance(c, Card) else c for c in cards]
    sim = Simulator(["Tri"] * 40 + names + ["Filler"] * (59 - len(names)), cmd, db, Profile(opponents=opp, life=life))
    sim.check_colors = False
    return sim, sim.damage_by_turn(order + ["Filler"] * 99, hsz, T)


class TestStrategies(unittest.TestCase):
    """Every way EDHREC strategies win: the readers in battle.py and the race in sim.py."""

    def test_readers(self):
        from goldfish import battle
        C = lambda name, t, o, p=None, tg=None, kw=(): Card(name, 3, t, "", "", "", oracle=o, power=p, toughness=tg, keywords=list(kw))
        cases = [
            (C("Mob", "Creature — Goblin", "{T}: Create X 1/1 red Goblin creature tokens, where X is the number of Goblins you control.", 3, 3),
             lambda e: e["tokens"][0][0] == "activated" and e["tokens"][0][4]["x"] == "goblin"),
            (C("Lord", "Creature — Elf", "Other Elves you control get +1/+1.", 2, 2), lambda e: e["anthem"] == [(1, "elf", True)]),
            (C("Hoof", "Creature — Beast", "Haste\nWhen this creature enters, creatures you control gain trample and get +X/+X until end of turn, where X is the number of creatures you control.", 5, 5, ["Haste"]),
             lambda e: e["pump"][0]["each"] == "creature"),
            (C("Sword", "Artifact — Equipment", "Equipped creature gets +2/+2 and has double strike.\nEquip {3}"),
             lambda e: e["gear"]["power"] == 2 and "double strike" in e["gear"]["grants"] and e["gear"]["equip"] == 3),
            (C("Elfy", "Creature — Phyrexian Elf", "Infect", 1, 1, ["Infect"]), lambda e: e["infect"]),
            (C("Crab", "Creature — Crab", "Landfall — Whenever a land you control enters, each opponent mills three cards.", 0, 3),
             lambda e: e["mill"][0] == {"when": "landfall", "n": 3, "each": True, "x": None}),
            (C("Raise", "Sorcery", "Put target creature card from a graveyard onto the battlefield under your control. You lose life equal to its mana value."),
             lambda e: e["cheat"]["from"] == "graveyard"),
            (C("Wall Lord", "Legendary Creature — Human", "Each creature you control with defender assigns combat damage equal to its toughness rather than its power."),
             lambda e: e["toughness_damage"] == "defender"),
            (C("Artist", "Creature — Vampire", "Whenever this creature or another creature dies, target player loses 1 life and you gain 1 life.", 0, 1),
             lambda e: e["death_drain"] == (1, False)),
            (C("Shot", "Sorcery", "Grapeshot deals 1 damage to any target.\nStorm", kw=["Storm"]), lambda e: e["storm"] == ("damage", 1)),
            (C("Ape Bolt", "Instant", "Destroy target creature. Its controller creates a 3/3 green Ape creature token."), lambda e: "tokens" not in e),
            (C("Cycler", "Creature — Elf", "Cascade", 3, 3, ["Cascade"]), lambda e: e["cascade"] == 1),
            (C("Copter", "Artifact — Vehicle", "Flying\nCrew 1", 3, 3), lambda e: e["crew"] == 1),
            (C("Closet", "Artifact", "At the beginning of your end step, you may exile target creature you control, then return that card to the battlefield under your control."),
             lambda e: e["blink"]["when"] == "end"),
            (C("Ninja Boss", "Legendary Creature — Human Ninja", "Whenever a Ninja you control deals combat damage to a player, reveal the top card of your library and put that card into your hand. Each opponent loses life equal to that card's mana value.", 1, 3),
             lambda e: e["hit_drain"][0]["who"] == "ninja"),
            (C("Hasty", "Enchantment", "Creatures you control have haste."), lambda e: e["team_haste"]),
            (C("Pacer", "Sorcery", "Untap all creatures that attacked this turn. After this main phase, there is an additional combat phase followed by an additional main phase."),
             lambda e: e["extra_combat"] == ("now", 1)),
            (C("Warp", "Sorcery", "Target player takes an extra turn after this one."), lambda e: e["extra_turn"] == 1),
        ]
        for c, ok in cases:
            e = battle.read(c)
            self.assertTrue(ok(e), f"{c.name}: {e}")

    def test_poison(self):
        cmd = Card("Poisoner", 2, "Legendary Creature — Phyrexian", "{1}{G}", "G", "G", power=2.0, toughness=2.0, oracle="Infect", keywords=["Infect"])
        pump = Card("Giant Growth-ish", 1, "Instant", "{G}", "G", "G", oracle="Target creature gets +3/+3 until end of turn.")
        sim, d = _race(cmd, [pump] * 8, ["Tri"] * 7 + [pump.name] * 4, T=7)
        self.assertGreater(d["poison"][-1], 10)
        self.assertEqual(d["why"][-1], "poison")

    def test_mill(self):
        cmd = Card("Miller", 3, "Legendary Creature — Human", "{2}{U}", "U", "U", power=1.0, toughness=1.0,
                   oracle="At the beginning of your upkeep, each opponent mills ten cards.")
        sim, d = _race(cmd, [], ["Tri"] * 7, T=8)
        self.assertGreaterEqual(d["milled"][-1], 3 * 40)
        self.assertEqual(d["why"][-1], "mill")

    def test_tokens_anthem_and_extra_combat(self):
        cmd = Card("Plain Commander", 6, "Legendary Creature — Human", "{5}{W}", "W", "W", power=1.0, toughness=1.0)
        maker = Card("Token Engine", 2, "Enchantment", "{1}{W}", "W", "W", oracle="At the beginning of your upkeep, create two 1/1 white Soldier creature tokens.")
        anthem = Card("Anthem", 2, "Enchantment", "{1}{W}", "W", "W", oracle="Creatures you control get +1/+1.")
        relent = Card("Again", 4, "Sorcery", "{2}{R}{R}", "R", "R", oracle="Untap all creatures that attacked this turn. After this main phase, there is an additional combat phase followed by an additional main phase.")
        order = ["Tri", maker.name, "Tri", anthem.name, "Tri", "Tri", "Tri", "Tri", relent.name]
        _, base = _race(cmd, [maker, anthem], ["Tri", maker.name, "Tri", "Tri", "Tri", "Tri", "Tri", "Tri"], T=6)
        _, more = _race(cmd, [maker, anthem, relent], order, T=6)
        self.assertGreaterEqual(base["dealt"][-1], 12)             # 2 + 4 + 6 tokens attack on turns 4-6
        self.assertGreater(more["dealt"][-1], 1.5 * base["dealt"][-1])   # anthem and a second combat

    def test_voltron_commander_damage(self):
        cmd = Card("Knight Commander", 2, "Legendary Creature — Human Knight", "{1}{W}", "W", "W", power=2.0, toughness=2.0)
        sword = Card("Big Sword", 2, "Artifact — Equipment", "{2}", "", "", oracle="Equipped creature gets +4/+0 and has double strike.\nEquip {2}")
        _, d = _race(cmd, [sword], ["Tri"] * 3 + [sword.name] + ["Tri"] * 4, T=7)
        self.assertGreaterEqual(d["cmd"][-1], 21 * 2)
        self.assertEqual(d["why"][-1], "commander damage")

    def test_reanimate_after_entomb(self):
        cmd = Card("Necro", 3, "Legendary Creature — Zombie", "{2}{B}", "B", "B", power=1.0, toughness=1.0)
        fatty = Card("Fatty", 9, "Creature — Eldrazi", "{9}", "", "", power=12.0, toughness=12.0)
        ent = Card("Entombish", 1, "Instant", "{B}", "B", "B", oracle="Search your library for a card, put that card into your graveyard, then shuffle.")
        rean = Card("Reanimatish", 1, "Sorcery", "{B}", "B", "B", oracle="Put target creature card from a graveyard onto the battlefield under your control.")
        db = _db()
        for c in (cmd, fatty, ent, rean):
            db.add(c)
        db.add(Card("Tri", 0, "Land", produced="WUBRG"))
        prof = Profile(opponents=3, life=40, tutors=[Tutor("Entombish", 1, "any", "graveyard")])
        sim = Simulator(["Tri"] * 40 + ["Fatty", "Entombish", "Reanimatish"] + ["Filler"] * 56, cmd, db, prof)
        sim.check_colors = False
        d = sim.damage_by_turn(["Tri", "Entombish", "Reanimatish", "Tri", "Tri", "Tri", "Tri"] + ["Filler"] * 99, 7, 4)
        self.assertGreaterEqual(d["power"][-1], 12)                # the 12/12 attacks on turn 3

    def test_vehicle_and_cascade(self):
        cmd = Card("Pilot", 2, "Legendary Creature — Human", "{1}{R}", "R", "R", power=1.0, toughness=1.0)
        copter = Card("Copter", 2, "Artifact — Vehicle", "{2}", "", "", power=5.0, toughness=5.0, oracle="Crew 1")
        casc = Card("Cascader", 4, "Creature — Elf", "{3}{G}", "G", "G", power=3.0, toughness=3.0, oracle="Cascade", keywords=["Cascade"])
        bear = Card("Bear", 2, "Creature — Bear", "{1}{G}", "G", "G", power=2.0, toughness=2.0)
        sim, d = _race(cmd, [copter, casc, bear], ["Tri", "Tri", copter.name, "Tri", casc.name, "Tri", "Tri", "Tri"] + ["Bear"] * 3, T=6, hsz=8)
        self.assertGreaterEqual(d["power"][-1], 5 + 3 + 2)           # crewed copter, cascader, a free bear

    def test_undercity_initiative(self):
        from goldfish import battle
        cmd = Card("Delver Captain", 2, "Legendary Creature — Human", "{1}{W}", "W", "W", power=2.0, toughness=2.0)
        adv = Card("Plume Adventurer", 3, "Creature — Orc Cleric", "{2}{W}", "W", "W", power=3.0, toughness=1.0,
                   oracle="When this creature enters, you take the initiative.")
        fatty = Card("Big Find", 7, "Creature — Giant", "{6}{G}", "G", "G", power=7.0, toughness=7.0)
        self.assertTrue(battle.read(adv)["initiative"])
        order = ["Tri", "Tri", adv.name, "Tri", "Tri", "Tri", "Tri", "Tri"] + ["Filler"] * 8 + [fatty.name]
        sim, d = _race(cmd, [adv, fatty], order, T=7)
        # T3 enter + upkeeps T4-T7: entrance, forge, Trap! (5), Catacombs (4/1), Throne (Big Find + 3 counters)
        self.assertGreaterEqual(d["dealt"][-1], 5)
        sim._trace = []
        d2 = sim.damage_by_turn(order + ["Filler"] * 99, 7, 8)
        self.assertGreaterEqual(d2["power"][-1], 3 + 2 + 2 + 4 + 10)    # adventurer+forge, commander, skeleton, 10/10 find
