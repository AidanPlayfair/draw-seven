import json
import os
import unittest

from goldfish import battle, deckai, intent

ROOT = os.path.join(os.path.dirname(__file__), "..")


class TestIntent(unittest.TestCase):
    def test_parses_common_requests(self):
        self.assertEqual(intent.parse("casual, under $150, no tutors"), {"bracket": 2, "deck_budget": 150.0, "avoid": ["tutors"]})
        self.assertEqual(intent.parse("no card over $5"), {"card_budget": 5.0})
        self.assertEqual(intent.parse("bracket 3 with no game changers and at most 6 swaps"), {"bracket": 3, "nogc": True, "max_swaps": 6})
        self.assertEqual(intent.parse("cap the deck at three hundred dollars"), {"deck_budget": 300.0})

    def test_negation_and_permission(self):
        self.assertEqual(intent.parse("I don't mind tutors"), {})
        self.assertEqual(intent.parse("play more +1/+1 counters, not counterspells")["avoid"], ["counterspells"])
        self.assertEqual(intent.parse("less graveyard stuff"), {"drop": ["graveyard"]})

    def test_nothing_from_chatter(self):
        for t in ("hello", "make it better", "what do you think?"):
            self.assertEqual(intent.parse(t), {})

    def test_model_answers_are_cleaned(self):
        d = intent.clean('sure! {"bracket": 9, "focus": ["tokens", "dragons"], "avoid": ["tutors"], "hack": 1, "max_swaps": "4"}')
        self.assertEqual(d, {"focus": ["tokens"], "avoid": ["tutors"], "max_swaps": 4})
        self.assertEqual(intent.clean("no json here"), {})
        self.assertEqual(intent.merge({"bracket": 2}, {"bracket": 4, "focus": ["draw"]}), {"bracket": 2, "focus": ["draw"]})

    def test_benchmark_files_are_valid(self):
        for f in ("requests.jsonl", "requests_heldout.jsonl"):
            for line in open(os.path.join(ROOT, "bench", f)):
                r = json.loads(line)
                self.assertEqual(intent.clean(r["want"]), {k: (float(v) if k.endswith("budget") else v) for k, v in r["want"].items()}, r["text"])


class _C:
    def __init__(self, name, oracle, type_line="Sorcery", mv=2):
        self.name, self.oracle, self.type_line, self.mv = name, oracle, type_line, mv
        self.power = self.toughness = None
        self.keywords, self.mana_cost, self.produced = (), "", ""
        self.edhrec_rank = None
        self.is_land = False


class TestAvoidAndPatterns(unittest.TestCase):
    def test_avoid_categories(self):
        self.assertIn("extra_turns", deckai.avoided(_C("Time Warp", "Target player takes an extra turn after this one.")))
        self.assertIn("mld", deckai.avoided(_C("Armageddon", "Destroy all lands.")))
        self.assertNotIn("tutors", deckai.avoided(_C("Rampant Growth", "Search your library for a basic land card, put it onto the battlefield tapped, then shuffle.")))

    def test_pattern_table(self):
        import re
        pats = [(re.compile(r"create (a|one|two|three|\d+) 1/1 red officer creature tokens?"), {"tokens": [["now", "$1", 1, 1, {}]]})]
        e = battle.apply_patterns({}, "landfall — whenever a land you control enters, create two 1/1 red officer creature tokens.", pats)
        self.assertEqual(e["tokens"][0][1], 2)
        self.assertEqual(battle.apply_patterns({"tokens": "kept"}, "create a 1/1 red officer creature token", pats), {"tokens": "kept"})

    def test_card_vectors(self):
        import base64
        names = ["A", "B", "C"]
        raw = bytes([127, 0, 120, 10, 0, 127])     # A ~ B, C orthogonal
        v = deckai.CardVecs({"dim": 2, "names": names, "vec": base64.b64encode(raw).decode()})
        self.assertEqual(v.neighbours("A", 1), ["B"])
        self.assertGreater(v.sim("B", ["A", "C"], top=1), 0.9)
        self.assertEqual(v.sim("Z", ["A"]), 0.0)


if __name__ == "__main__":
    unittest.main()


class TestWarpAndCheat(unittest.TestCase):
    def _c(self, name, oracle, tl="Legendary Creature — Human", mv=4, colors=("R",)):
        c = _C(name, oracle, tl, mv)
        c.colors = list(colors)
        c.mana_cost = ""
        return c

    def test_reads_warp_grant_and_free_cast(self):
        t = self._c("Tannuk, Steadfast Second", "Other creatures you control have haste.\nArtifact cards and red creature cards in your hand have warp {2}{R}. (You may cast a card from your hand for its warp cost.)")
        e = battle._read(t.name, t.type_line, t.oracle, None, None, (), "", 4)
        self.assertEqual(e["grant_warp"], {"cost": 3, "kinds": ["artifact", "red creature"]})
        self.assertTrue(e["team_haste"])
        m = battle._read("Darksteel Monolith", "Artifact", "Indestructible\nOnce each turn, you may pay {0} rather than pay the mana cost for a colorless spell you cast from your hand.", None, None, (), "", 8)
        self.assertEqual(m["free_cast"], {"kind": "colorless", "per_turn": 1})
        sa = battle._read("Sneak Attack", "Enchantment", "{R}: You may put a creature card from your hand onto the battlefield. That creature gains haste. Sacrifice the creature at the beginning of the next end step.", None, None, (), "", 4)
        self.assertTrue(sa["cheat"]["repeat"])

    def test_cheat_theme(self):
        deckai._HITS.clear()
        big = self._c("Big", "Trample\nWhen ~ enters, it deals 6 damage to each opponent.", "Creature — Dragon", 8)
        self.assertEqual(deckai.theme_hits(big).get("cheat"), "payoff")
        sa = self._c("Sneak Attack", "{R}: You may put a creature card from your hand onto the battlefield.", "Enchantment", 4)
        self.assertEqual(deckai.theme_hits(sa).get("cheat"), "enabler")


class TestCheatsAndBlinks(unittest.TestCase):
    def r(self, name, tl, oracle, mv=3):
        return battle._read(name, tl, oracle, None, None, (), "", mv)

    def test_reads(self):
        self.assertEqual(self.r("Ragavan", "Legendary Creature — Monkey", "Whenever ~ deals combat damage to a player, create a Treasure token.\nDash {1}{R} (You may cast this spell for its dash cost.)", 1)["dash"], 2)
        wg = self.r("Worldgorger Dragon", "Creature — Nightmare Dragon", "Flying, trample\nWhen this creature enters, exile all other permanents you control.\nWhen this creature leaves the battlefield, return the exiled cards to the battlefield under their owners' control.", 6)
        self.assertTrue(wg["mass_blink"])
        kj = self.r("Kiki-Jiki, Mirror Breaker", "Legendary Creature — Goblin Shaman", "Haste\n{T}: Create a token that's a copy of target nonlegendary creature you control, except it has haste. Sacrifice it at the beginning of the next end step.", 5)
        self.assertEqual(kj["hasty_copy"]["cost"], 0)
        self.assertTrue(kj["hasty_copy"]["nonlegendary"])
        il = self.r("Ilharg, the Raze-Boar", "Legendary Creature — Boar God", "Trample\nWhenever Ilharg attacks, you may put a creature card from your hand onto the battlefield tapped and attacking. Return that creature to your hand at the beginning of the next end step.", 5)
        self.assertEqual(il["cheat"]["leaves"], "hand")
        cy = self.r("Cybermen Squadron", "Artifact Creature — Cyberman", "Nonlegendary artifact creatures you control have myriad.", 6)
        self.assertEqual(cy["grant_myriad"], {"nonlegendary": True, "kind": "artifact"})
        gf = self.r("Ghostly Flicker", "Instant", "Exile two target artifacts, creatures, and/or lands you control, then return those cards to the battlefield under your control.", 3)
        self.assertEqual(gf["blink"]["n"], 2)

    def test_alias(self):
        from goldfish import decklist
        self.assertEqual(decklist.KNOWN_ALIASES["the transporter"], "Conjurer's Closet")


class TestEndTurnAndTreasure(unittest.TestCase):
    def r(self, name, tl, oracle, mv=3):
        return battle._read(name, tl, oracle, None, None, (), "", mv)

    def test_end_turn(self):
        self.assertEqual(self.r("Sundial of the Infinite", "Artifact", "{1}, {T}: End the turn. Activate only during your turn.", 2)["end_turn"], {"cost": 1, "tap": True})
        self.assertEqual(self.r("Obeka, Brute Chronologist", "Legendary Creature — Ogre Wizard", "{T}: The player whose turn it is may end the turn.", 4)["end_turn"]["cost"], 0)
        self.assertEqual(self.r("Discontinuity", "Instant", "During your turn, this spell costs {2}{U}{U} less to cast.\nEnd the turn.", 5)["end_turn"]["cost"], 1)

    def test_treasure(self):
        self.assertEqual(self.r("Ancient Copper Dragon", "Creature — Elder Dragon", "Flying\nWhenever this creature deals combat damage to a player, roll a d20. You create a number of Treasure tokens equal to the result.", 6)["treasure"]["n"], 10.5)
        self.assertEqual(self.r("Goldspan Dragon", "Creature — Dragon", "Flying, haste\nWhenever this creature attacks or becomes the target of a spell, create a Treasure token.\nTreasures you control have \"{T}, Sacrifice this artifact: Add two mana of any one color.\"", 5)["treasure_value"], 2)
        self.assertTrue(self.r("Neheb, the Eternal", "Legendary Creature — Zombie Minotaur Warrior", "At the beginning of each of your postcombat main phases, add {R} for each 1 life your opponents have lost this turn.", 5)["post_combat_mana"])


class TestMyriad(unittest.TestCase):
    def test_cybermen(self):
        e = battle._read("Cybermen Squadron", "Artifact Creature — Cyberman", "Nonlegendary artifact creatures you control have myriad.", 5, 5, (), "{7}", 7)
        self.assertEqual(e["grant_myriad"], {"nonlegendary": True, "kind": "artifact"})


class TestInfiniteCombat(unittest.TestCase):
    def test_port_razer_and_calamity(self):
        r = battle._read("Port Razer", "Creature — Orc Pirate", "Whenever Port Razer deals combat damage to a player, untap each creature you control. After this combat phase, there is an additional combat phase.\nPort Razer can't attack a player it has already attacked this turn.", 4, 4, (), "{3}{R}{R}", 5)
        self.assertTrue(r["combat_untap_all"])
        c = battle._read("Calamity, Galloping Inferno", "Legendary Creature — Horse Mount", "Haste\nWhenever Calamity attacks while saddled, choose a nonlegendary creature that saddled it this turn and create a tapped and attacking token that's a copy of it. Sacrifice that token at the beginning of the next end step. Repeat this process once.\nSaddle 1", 4, 6, ("Haste",), "{4}{R}{R}", 6)
        self.assertTrue(c["saddle_copy"])
        k = battle._read("Kiki-Jiki, Mirror Breaker", "Legendary Creature — Goblin Shaman", "Haste\n{T}: Create a token that's a copy of target nonlegendary creature you control, except it has haste. Sacrifice it at the beginning of the next end step.", 2, 2, ("Haste",), "{2}{R}{R}{R}", 5)
        self.assertTrue(k["hasty_copy"]["instant"])


class TestDeepSpaceRead(unittest.TestCase):
    def test_ds9(self):
        e = battle._read("Deep Space 9", "Legendary Artifact — Spacecraft", "When Deep Space 9 enters and at the beginning of your upkeep, exile the top four cards of your library. Put all permanent cards exiled this way onto the battlefield.", None, None, (), "{9}", 9)
        self.assertEqual(e["top_to_battlefield"], {"n": 4, "upkeep": True})


class TestJewelDraw(unittest.TestCase):
    def test_auto_fill_reads_jewel_draw(self):
        from goldfish.profile import Profile, auto_fill
        from goldfish.cards import Card
        class DB:
            def get(self, n):
                return Card("Coveted Jewel", 6, "Artifact", oracle="When this artifact enters, draw three cards.\\n{T}: Add three mana of any one color.\\nWhenever one or more creatures an opponent controls attack you and aren't blocked, that player draws three cards and gains control of this artifact. Untap it.")
        p = Profile()
        auto_fill(p, ["Coveted Jewel"], DB(), "R")
        self.assertEqual(p.draw.get("Coveted Jewel", {}).get("cards"), 3)


class TestPlanRoles(unittest.TestCase):
    def test_roles_generic_tags_miss(self):
        from goldfish.cards import Card
        from goldfish.deckai import plan_roles
        def r(name, tl, oracle, mv=2, power=None):
            return plan_roles(Card(name, mv, tl, oracle=oracle, power=power))
        self.assertIn("ramp", r("Ruby Medallion", "Artifact", "Red spells you cast cost {1} less to cast."))
        self.assertNotIn("ramp", r("Bolt Bend", "Instant", "This spell costs {3} less to cast if you control a creature with power 4 or greater.\nChange the target of target spell or ability with a single target.", 4))
        self.assertIn("interaction", r("Bolt Bend", "Instant", "Change the target of target spell or ability with a single target.", 4))
        self.assertIn("enabler", r("Sundial of the Infinite", "Artifact", "{1}, {T}: End the turn. Activate only during your turn."))
        self.assertIn("stax", r("Eidolon of Rhetoric", "Enchantment Creature", "Each player can't cast more than one spell each turn.", 3))
        self.assertIn("tutor", r("Expedition Map", "Artifact", "{2}, {T}, Sacrifice Expedition Map: Search your library for a land card, reveal it, put it into your hand, then shuffle.", 1))


class TestRemovalFalsePositive(unittest.TestCase):
    def test_colossus_shuffle_isnt_removal(self):
        from goldfish.cards import Card
        from goldfish.suggest import role_tags
        c = Card("Darksteel Colossus", 11, "Artifact Creature — Golem", oracle="Trample, indestructible\nIf Darksteel Colossus would be put into a graveyard from anywhere, reveal Darksteel Colossus and shuffle it into its owner's library instead.", power=11)
        self.assertNotIn("removal", role_tags(c))


class TestCutNet(unittest.TestCase):
    def test_model_scores_a_deck(self):
        import os
        from goldfish import cutnet, deckai
        from goldfish.cards import Card
        if cutnet.load() is None:
            self.skipTest("no data/cutnet.json")
        cards = {"Sol Ring": Card("Sol Ring", 1, "Artifact", oracle="{T}: Add {C}{C}."),
                 "Shock": Card("Shock", 1, "Instant", oracle="Shock deals 2 damage to any target.", colors="R"),
                 "Ogre": Card("Ogre", 3, "Creature — Ogre", oracle="", power=3, toughness=3, colors="R"),
                 "Mountain": Card("Mountain", 0, "Basic Land — Mountain", oracle="({T}: Add {R}.)")}
        class DB:
            def get(self, n):
                return cards.get(n)
        v = deckai.DeckView([], {"Sol Ring": 1, "Shock": 4, "Ogre": 4, "Mountain": 20}, DB(), None)
        ks = cutnet.keep_scores(v, "60")
        self.assertEqual(set(ks), {"Sol Ring", "Shock", "Ogre"})
        self.assertEqual(len(cutnet.features(cutnet.DeckCtx(v, "60"), cards["Ogre"])), len(cutnet.load().mu))


class TestCheatLimits(unittest.TestCase):
    def r(self, name, tl, oracle, mv=2):
        return battle._read(name, tl, oracle, None, None, (), "", mv)

    def test_kinds_and_mana_values(self):
        self.assertEqual(self.r("Warren Instigator", "Creature — Goblin Berserker", "Double strike\nWhenever this creature deals damage to an opponent, you may put a Goblin creature card from your hand onto the battlefield.")["cheat"]["kind"], "goblin")
        self.assertEqual(self.r("Aether Vial", "Artifact", "At the beginning of your upkeep, you may put a charge counter on this artifact.\n{T}: You may put a creature card with mana value equal to the number of charge counters on this artifact from your hand onto the battlefield.", 1)["cheat"]["mv"], "counters")
        self.assertNotIn("cheat", self.r("Dragon's Approach", "Sorcery", "Dragon's Approach deals 3 damage to each opponent. You may exile this spell and four cards named Dragon's Approach from your graveyard. If you do, search your library for a Dragon creature card, put it onto the battlefield, then shuffle.", 3))
        t = self.r("Dragonmaster Outcast", "Creature — Human Shaman", "At the beginning of your upkeep, if you control six or more lands, create a 5/5 red Dragon creature token with flying.", 1)["tokens"]
        self.assertEqual(t[0][4]["min_lands"], 6)
