"""Offline tests: run with `python -m unittest` from the repo root."""

import os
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
