import json
import unittest

from goldfish import deckai
from goldfish.cards import Card


def C(name, type_line, oracle="", mv=2, ci="G", produced="", gc=False, price=None, legal="legal", cost=""):
    return Card(name=name, type_line=type_line, oracle=oracle, mv=mv, color_identity=ci, produced=produced,
                game_changer=gc, price=price, legalities={"commander": legal}, mana_cost=cost)


class DB:
    def __init__(self, cards):
        self.by = {c.name: c for c in cards}

    def get(self, n):
        return self.by.get(n)


def deck():
    cards = [C("Tokenmaker %d" % i, "Sorcery", "Create two 1/1 green Saproling creature tokens.") for i in range(14)]
    cards += [C("Anthem", "Enchantment", "Creatures you control get +1/+1.")]
    cards += [C("Forest %d" % i, "Basic Land — Forest", produced="G", mv=0) for i in range(36)]
    cards += [C("Filler %d" % i, "Creature — Bear", mv=2) for i in range(48)]
    cmd = C("Saproling Lord", "Legendary Creature — Fungus", "Whenever a creature token you control enters, you gain 1 life.", mv=3)
    db = DB(cards + [cmd])
    return db, cmd, {c.name: 1 for c in cards}


class DeckAITest(unittest.TestCase):
    def test_finds_thin_payoffs(self):
        db, cmd, cards = deck()
        v = deckai.DeckView([cmd.name], cards, db, bracket=2)
        self.assertIn("tokens", v.themes)
        gaps = deckai.find_gaps(v)
        self.assertEqual(gaps[0]["id"], "payoff:tokens")
        self.assertIn("thin engine", gaps[0]["why"])

    def test_candidates_obey_the_rules(self):
        db, cmd, cards = deck()
        v = deckai.DeckView([cmd.name], cards, db, bracket=2)
        gap = {"id": "payoff:tokens", "kind": "payoff", "theme": "tokens", "need": 3}
        pool = [C("Good Anthem", "Enchantment", "Creatures you control get +1/+1.", ci="G"),
                C("Off Colour", "Enchantment", "Creatures you control get +1/+1.", ci="R"),
                C("Banned Anthem", "Enchantment", "Creatures you control get +1/+1.", legal="banned"),
                C("Pricey Anthem", "Enchantment", "Creatures you control get +1/+1.", price=80.0),
                C("Changer Anthem", "Enchantment", "Creatures you control get +1/+1.", gc=True),
                C("Not A Payoff", "Instant", "Draw a card.")]
        got = [c["name"] for c in deckai.candidates(v, gap, pool, budget=20)]
        self.assertEqual(got, ["Good Anthem"])               # colour, legality, budget, bracket-2 Game Changers, job

    def test_parsers_only_keep_shortlisted_cards(self):
        text = '<think>x</think>{"picks": [{"card": "good anthem", "why": "w"}, {"card": "Made Up Card"}, {"card": "Good Anthem"}]}'
        self.assertEqual(deckai.parse_picks(text, ["Good Anthem", "Other"]), [{"card": "Good Anthem", "why": "w"}])
        self.assertEqual(deckai.parse_order('{"order": ["b", "zzz"]}', ["a", "b"]), ["b", "a"])
        self.assertIsNone(deckai.parse_counts('{"removal": 8}'))
        self.assertIs(deckai.parse_keep('{"keep": false, "why": "no lands"}'), False)

    def test_explanations_are_checked_against_the_lines(self):
        db, cmd, cards = deck()
        v = deckai.DeckView([cmd.name], cards, db, bracket=2)
        lines = [{"cards": ["Anthem", "Tokenmaker 1"], "share": 0.7}]
        ok = deckai.faithful("Anthem and Tokenmaker 1 win most games.", v, lines)
        self.assertTrue(ok["ok"])
        bad = deckai.faithful("Anthem with Craterhoof Behemoth wins.", v, lines)
        self.assertFalse(bad["ok"])
        self.assertIn("Craterhoof Behemoth", bad["phantom"])

    def test_cuts_keep_protected_cards(self):
        db, cmd, cards = deck()
        v = deckai.DeckView([cmd.name], cards, db, bracket=2)
        names = [c["name"] for c in deckai.cut_scores(v, protect={"Filler 1"})]
        self.assertNotIn("Filler 1", names)
        self.assertIn("Filler 2", names[:48])

    def test_scryfall_query_has_colour_and_format(self):
        db, cmd, cards = deck()
        v = deckai.DeckView([cmd.name], cards, db, bracket=2)
        q = deckai.scryfall_query({"id": "role:removal", "kind": "role", "role": "removal"}, v, budget=5)
        self.assertIn("id<=G", q)
        self.assertIn("f:commander", q)
        self.assertIn("usd<=5", q)


class HandCheckTest(unittest.TestCase):
    def test_keep_decision(self):
        from goldfish import handcheck

        class P:
            max_turn = 10

        class Sim:
            cards = ["Land"] * 40 + ["Spell"] * 59 + ["(empty slot)"]
            p = P()
            mulligans = 3
            is_land = {"Land": True}

            def play(self, rng, index_order=None):
                hand = [self.cards[i] for i in index_order[:7]] if index_order else None
                if hand is not None:
                    return (5 if hand.count("Land") >= 3 else 9), None
                return 7, None
        good = handcheck.check(Sim(), ["Land"] * 3 + ["Spell"] * 4, games=10)
        bad = handcheck.check(Sim(), ["Land"] + ["Spell"] * 6, games=10)
        self.assertTrue(good["keep"])
        self.assertFalse(bad["keep"])
        self.assertIn("error", handcheck.check(Sim(), ["Nope"] * 7, games=5))


if __name__ == "__main__":
    unittest.main()
