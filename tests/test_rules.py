"""The rules engine (goldfish/rules) on positions where the right answer is known."""

import unittest

from goldfish.rules.core import Game
from goldfish.rules.ai import GoldfishAI
from goldfish.rules import actions as A, combo
from goldfish.rules.turn import combat
from goldfish.rules.run import run_games, coverage


def setup(bf=(), hand=(), lib=(), opps=3, life=40, combos=None):
    names = list(bf) + list(hand) + list(lib) + ["Island"] * 20
    g = Game(names, [], opponents=opps, life=life, seed=1, ai=GoldfishAI(combos))
    g.opp_library = 92
    g.extra_main_after_combat = False
    pool = list(g.me.library)

    def take(n):
        return next(o for o in pool if o.name == n and o.zone == "Library")
    for n in bf:
        o = take(n)
        g.me.library.remove(o)
        o.zone = "None"
        g.move(o, "Battlefield")
        o.sick = False
    for n in hand:
        o = take(n)
        g.me.library.remove(o)
        o.zone = "Hand"
        g.me.hand.append(o)
    for o in reversed([take(n) for n in lib]):
        g.me.library.remove(o)
        g.me.library.insert(0, o)
    g.turn, g.phase, g.active = 3, "Main1", g.me
    g.flush_triggers()
    return g


def card(g, name, zone=None):
    for o in list(g.me.hand) + list(g.battlefield) + list(g.me.graveyard):
        if o.name == name and (zone is None or o.zone == zone):
            return o
    raise KeyError(name)


class TestRulesEngine(unittest.TestCase):
    def test_oracle_consultation_wins(self):
        g = setup(bf=["Island", "Island", "Swamp"], hand=["Thassa's Oracle", "Demonic Consultation"])
        self.assertTrue(A.cast(g, card(g, "Demonic Consultation")))
        g.flush_triggers()
        self.assertEqual(len(g.me.library), 0)
        self.assertTrue(A.cast(g, card(g, "Thassa's Oracle")))
        g.flush_triggers()
        self.assertTrue(g.won)

    def test_token_doubling_replacement(self):
        g = setup(bf=["Doubling Season", "Krenko, Mob Boss", "Mountain", "Mountain", "Mountain"])
        for o, ch, cost, key in A.activatable(g, g.me):
            A.activate(g, g.me, o, ch, cost, key)
        g.flush_triggers()
        self.assertEqual(sum(1 for o in g.battlefield if "goblin" in g.ch(o).subtypes), 3)   # Krenko + 1 doubled

    def test_layers_set_then_modify(self):
        g = setup(bf=["Glorious Anthem", "Grizzly Bears", "Humility"])
        c = g.ch(card(g, "Grizzly Bears"))
        self.assertEqual((c.power, c.toughness), (2, 2))         # 7b sets 1/1, 7c adds +1/+1

    def test_blood_moon_nonbasic(self):
        g = setup(bf=["Blood Moon", "Watery Grave", "Island"])
        c = g.ch(card(g, "Watery Grave"))
        self.assertEqual(c.subtypes, {"mountain"})
        self.assertEqual([ch[0].get("Produced") for ch in c.abilities], ["R"])
        self.assertIn("island", g.ch(card(g, "Island")).subtypes)

    def test_craterhoof_lethal(self):
        g = setup(bf=["Grizzly Bears", "Llanowar Elves"] + ["Forest"] * 8, hand=["Craterhoof Behemoth"], opps=1, life=20)
        self.assertTrue(A.cast(g, card(g, "Craterhoof Behemoth")))
        g.flush_triggers()
        self.assertEqual(g.ch(card(g, "Craterhoof Behemoth")).power, 8)
        combat(g)
        self.assertEqual(g.opps[0].life, 3)

    def test_cultivate(self):
        g = setup(bf=["Forest"] * 3, hand=["Cultivate"], lib=["Plains", "Swamp"])
        self.assertTrue(A.cast(g, card(g, "Cultivate")))
        g.flush_triggers()
        self.assertEqual(sum(1 for o in g.battlefield if "land" in g.ch(o).types), 4)
        self.assertEqual(len(g.me.hand), 1)

    def test_equip_gives_haste(self):
        g = setup(bf=["Lightning Greaves", "Mountain", "Mountain", "Mountain"], hand=["Goblin Guide"], opps=1, life=20)
        g.ai.main_phase(g, "Main1")
        self.assertTrue(any(k == "Shroud" for k in g.ch(card(g, "Goblin Guide")).keywords))

    def test_druid_vizier_loop_found(self):
        pieces = [{"Devoted Druid"}, {"Vizier of Remedies"}, {"Walking Ballista"}]
        g = setup(bf=["Devoted Druid", "Vizier of Remedies"] + ["Forest"] * 4, hand=["Walking Ballista"], opps=1, life=20,
                  combos=[pieces])
        r = combo.search(g, {"Devoted Druid", "Vizier of Remedies", "Walking Ballista"})
        self.assertEqual(r[0], "loop")
        g.ai.main_phase(g, "Main1")
        self.assertTrue(g.won)

    def test_druid_alone_doesnt_kill_itself(self):
        g = setup(bf=["Devoted Druid", "Forest"], opps=1, life=20)
        g.ai.main_phase(g, "Main1")
        self.assertIn("Devoted Druid", [o.name for o in g.battlefield])

    def test_games_run_and_coverage(self):
        deck = ["Llanowar Elves", "Grizzly Bears", "Giant Growth", "Forest"] * 15
        r = run_games(deck, games=3, turns=5, opponents=1, life=20)
        self.assertEqual(r.games, 3)
        cov = coverage(["Sol Ring", "Llanowar Elves", "Not A Real Card"])
        self.assertIn("Sol Ring", cov["ok"])
        self.assertIn("Not A Real Card", cov["missing"])


    # --- warp granted in hand, and casting from exile for free -----------------------------------
    def _next_turn(self, g):
        from goldfish.rules.turn import end_step_cleanup
        end_step_cleanup(g)
        g.turn += 1
        g.cast_log, g.spells_cast_turn = [], 0
        for o in g.battlefield:
            o.tapped = False
        g.bump()

    def test_tannuk_grants_warp_in_hand(self):
        g = setup(bf=["Tannuk, Steadfast Second"] + ["Mountain"] * 3, hand=["Blightsteel Colossus"])
        b = card(g, "Blightsteel Colossus")
        self.assertIn("warp", A.castable_zones(g, g.me, b))
        self.assertTrue(A.cast(g, b, how="warp"))
        g.flush_triggers()
        self.assertEqual(b.zone, "Battlefield")
        self._next_turn(g)
        self.assertEqual(b.zone, "Exile")                       # exiled at end step
        self.assertEqual(A.castable_zones(g, g.me, b), ["exile"])   # castable again, at full price

    def test_dragons_smile_recasts_warped_card_free_once(self):
        g = setup(bf=["Tannuk, Steadfast Second", "Dragon's Smile"] + ["Mountain"] * 6,
                  hand=["Blightsteel Colossus", "Darksteel Colossus"])
        b, d = card(g, "Blightsteel Colossus"), card(g, "Darksteel Colossus")
        self.assertTrue(A.cast(g, b, how="warp"))
        g.flush_triggers()
        self.assertTrue(A.cast(g, d, how="warp"))
        g.flush_triggers()
        self._next_turn(g)
        self.assertIn("alt0", A.castable_zones(g, g.me, b))
        self.assertEqual(A.total_cost(g, g.me, b, "alt0").mana, [])
        self.assertTrue(A.cast(g, b, how="alt0"))
        g.flush_triggers()
        self.assertNotIn("alt0", A.castable_zones(g, g.me, d))   # once each turn
        self._next_turn(g)
        self.assertEqual(b.zone, "Battlefield")                  # cast normally this time: it stays

    def test_free_from_exile_does_not_grant_permission(self):
        g = setup(bf=["Dragon's Smile"], hand=["Port Razer"])
        r = card(g, "Port Razer")
        g.me.hand.remove(r)
        r.zone = "None"
        g.move(r, "Exile")                                       # exiled, but nothing lets you cast it
        g.bump()
        self.assertEqual(A.castable_zones(g, g.me, r), [])

    def test_darksteel_monolith_free_colorless_once(self):
        g = setup(bf=["Darksteel Monolith"], hand=["Blightsteel Colossus", "Darksteel Colossus", "Port Razer"])
        self.assertNotIn("alt0", A.castable_zones(g, g.me, card(g, "Port Razer")))   # red: not colorless
        self.assertTrue(A.cast(g, card(g, "Blightsteel Colossus"), how="alt0"))
        self.assertNotIn("alt0", A.castable_zones(g, g.me, card(g, "Darksteel Colossus")))

    def test_wild_magic_sorcerer_cascades_first_exile_cast(self):
        g = setup(bf=["Tannuk, Steadfast Second", "Wild-Magic Sorcerer"] + ["Mountain"] * 6, hand=["Port Razer"],
                  lib=["Ruby Medallion", "Sol Ring"])
        r = card(g, "Port Razer")
        self.assertTrue(A.cast(g, r, how="warp"))
        g.flush_triggers()
        self._next_turn(g)
        self.assertTrue(A.cast(g, r, how="exile"))
        g.flush_triggers()
        self.assertTrue(any(o.name == "Ruby Medallion" for o in g.battlefield))

    def test_breach_escape_costs_mana_and_three_cards(self):
        G = ["Port Razer", "Bolt Bend", "Red Elemental Blast", "Jeska's Will", "Sol Ring"]
        g = setup(bf=["Underworld Breach"] + ["Mountain"] * 4, lib=G)
        for n in G:
            o = next(x for x in g.me.library if x.name == n)
            g.me.library.remove(o)
            o.zone = "None"
            g.move(o, "Graveyard")
        g.bump()
        r = card(g, "Port Razer")
        self.assertIn("escape", A.castable_zones(g, g.me, r))
        self.assertEqual(A.total_cost(g, g.me, r, "escape").mana, ["3", "R", "R"])   # not free
        self.assertFalse(A.cast(g, r, how="escape"))                                  # 4 lands: can't pay 5

if __name__ == "__main__":
    unittest.main()
