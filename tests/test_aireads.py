import json
import unittest

from goldfish import aireads, battle
from goldfish.cards import Card


class AIReadsTest(unittest.TestCase):
    def tearDown(self):
        battle.EXTRA.clear()

    def test_parse_keeps_schema_keys_only(self):
        e = aireads.parse_answer('<think>x</think> Sure: {"burn": [3, "each"], "colour": "red"}')
        self.assertEqual(e, {"burn": [3, "each"]})
        self.assertIsNone(aireads.parse_answer("no json here"))
        self.assertEqual(aireads.parse_answer("{}"), {})

    def test_check_and_apply_feed_the_reader(self):
        res = aireads.check({"answers": {"Zap Lad": json.dumps({"burn": [2, "each"]}), "Bad": "{oops"}})
        self.assertIn("Zap Lad", res["readings"])
        self.assertTrue(any("Bad" in n for n in res["notes"]))
        aireads.apply(res["readings"])
        c = Card(name="Zap Lad", type_line="Creature — Goblin", oracle="Whenever ~ dies, something odd happens.",
                 mana_cost="{1}{R}", mv=2, power=1, toughness=1)
        self.assertEqual(battle.read(c).get("burn"), (2, "each"))
        aireads.apply({})
        self.assertFalse(battle.read(c).get("burn"))

    def test_vet_drops_what_the_text_cannot_do(self):
        junji = ("Flying, menace\nWhen Junji dies, choose one —\n• Each opponent discards two cards and loses 2 life.\n"
                 "• Put target non-Dragon creature card from a graveyard onto the battlefield under your control.")
        kept, dropped = aireads.vet({"cheat": {"from": "graveyard", "repeat": False}}, junji)
        self.assertEqual(kept, {})
        self.assertEqual(dropped, ["cheat"])
        lynx = "At the beginning of your end step, target opponent creates a 1/1 black Rat creature token."
        self.assertEqual(aireads.vet({"tokens": [["end", 1, 1, 1, {}]]}, lynx)[0], {})
        heir = "Whenever a Vampire you control deals combat damage to a player, put a +1/+1 counter on it."
        self.assertIn("counters", aireads.vet({"counters": [{"when": "hit", "n": 1, "on": "each"}]}, heir)[0])


class NewPatternsTest(unittest.TestCase):
    def read(self, name, type_line, oracle):
        return battle._read(name, type_line, oracle.lower().replace(name.lower(), "~"), None, None, (), "", 0)

    def test_patterns(self):
        e = self.read("Mimic", "Artifact Creature — Shapeshifter",
                      "Each other creature you control of the chosen type enters with an additional +1/+1 counter on it.")
        self.assertEqual(e["counters"], [{"when": "creature_etb", "n": 1, "on": "new"}])
        e = self.read("Surge", "Enchantment", "Whenever a creature you control enters, it deals damage equal to its power to any target.")
        self.assertEqual(e["creature_etb_power"], "one")
        e = self.read("Reflection", "Enchantment",
                      "At the beginning of each end step, each opponent loses life equal to the life they lost this turn.")
        self.assertTrue(e["double_loss"])
        e = self.read("Niv", "Legendary Creature — Dragon", "Whenever you draw a card, Niv deals 1 damage to any target.")
        self.assertEqual(e["pinger"], 2)
        e = self.read("Gold", "Creature — Dragon", "Flying\nWhenever Gold deals combat damage to a player, roll a d20. "
                      "You create a number of 1/1 blue Faerie Dragon creature tokens with flying equal to the result.")
        self.assertEqual(e["hit_tokens"][0], 10)
        e = self.read("Temple", "Legendary Land", "Whenever another Shrine you control enters, each opponent loses 1 life.")
        self.assertEqual(e["drain"][0]["kind"], "enchantment")
        e = self.read("Banner", "Artifact", "Creatures you control of the chosen type get +1/+1.")
        self.assertEqual(e["anthem"], [(1, "chosen", False)])


if __name__ == "__main__":
    unittest.main()
