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


if __name__ == "__main__":
    unittest.main()
