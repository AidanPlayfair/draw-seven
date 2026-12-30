"""Write docs/STRATEGIES.md: every EDHREC strategy, how it wins, and how the simulator plays it.

    python tools/strategy_report.py tagbench.json docs/STRATEGIES.md

tagbench.json comes from a benchmark run: for each EDHREC tag, the tag's most popular commander,
EDHREC's average deck for that commander and tag, and `goldfish sim --turns 12 --json` on it.
"""

from __future__ import annotations

import json
import sys

# How each kind of deck takes players out, and what in the simulator plays it.
ROUTES = {
    "wide": ("Go wide: many creatures, then pump the team",
             "Creature tokens from every trigger (enters, upkeep, end step, attack, landfall, spells cast, combat damage, "
             "tap abilities, X = number of something), token doublers, anthems and lords, team pumps (Overrun, Craterhoof), "
             "haste for the team"),
    "tall": ("Go tall: bigger creatures",
             "+1/+1 counters (enters with N or X, each turn, on attack, on landfall, on each creature, when you gain life), "
             "counter doublers (Hardened Scales, Doubling Season), proliferate, */* and \"+1/+1 for each\" creatures, "
             "pump spells, toughness as damage (Doran, Arcades)"),
    "voltron": ("Voltron: one big attacker, usually the commander (21 commander damage kills)",
                "Equipment and auras (+N/+N, double strike, infect, haste, lifelink, \"+1/+1 for each\"), equip costs, "
                "aura and equipment tutors that attach (Light-Paws), exalted, commander damage tracked separately"),
    "combat": ("More combat: extra damage steps",
               "Double strike, extra combat phases (one-shot and every turn), extra turns, attack triggers "
               "(Hellrider, Brimaz, Adeline), vehicles with crew, haste"),
    "poison": ("Poison: 10 poison counters",
               "Infect (creatures, equipment, team pumps), toxic, poisonous, \"gets a poison counter\", proliferate"),
    "mill": ("Mill: empty their libraries",
             "One-shot, every-turn, landfall, attack and combat-damage mill, tap abilities (Phenax's creatures mill their "
             "toughness), Persistent Petitioners groups, mill doublers (Bruvac, Fraying Sanity), Mesmeric Orb"),
    "burn": ("Burn and drain",
             "Burn and X spells (X = the mana left), damage doublers (Fiery Emancipation, Torbran), pingers, end-step, "
             "upkeep, enter and cast drains, Gray Merchant devotion, opponents' upkeeps (Sulfuric Vortex, curses), "
             "opponents' draws (Nekusar, Sheoldred, wheels), combat-damage drains (Yuriko), \"tap ten Elves\" drains"),
    "aristocrats": ("Aristocrats: sacrifice creatures for drains",
                    "Death drains (Blood Artist, Zulaport), fling outlets (Goblin Bombardment), free sac outlets, "
                    "Teysa doubling death triggers, and the turn you sacrifice everything for lethal"),
    "lifegain": ("Lifegain: turn life gained into damage",
                 "Life gained from creatures entering, lifelink (incl. team lifelink), \"you gain N life\" effects and "
                 "drains, then payoffs (Sanguine Bond, Vito, Marauding Blight-Priest) and counters on gain (Ajani's Pridemate)"),
    "lands": ("Lands and landfall",
              "Land drops, extra land drops, ramp spells and fetch lands that trigger landfall again, landfall tokens, "
              "counters, drains and mill, earthbend land creatures"),
    "cheat": ("Cheat big creatures in",
              "Reanimation (after Entomb, Buried Alive, discard outlets or a creature dying), Sneak Attack and Elvish "
              "Piper from hand, Natural Order from the library, Show and Tell"),
    "spells": ("Spells: casting lots of them",
               "Storm (damage, drain, mill and token copies), cast triggers (Talrand, Young Pyromancer, Guttersnipe, Vivi), "
               "prowess, cantrips and draw engines feeding more spells, cascade and discover"),
    "value": ("Value: card advantage, then whatever the deck's threats are",
              "Draw engines and cantrips (extra cards each turn), blink re-triggering enter effects (Brago, Ephemerate), "
              "clones, cascade, monarch; the deck's creatures, tokens and drains finish"),
    "combo": ("Combos and alternate wins",
              "Commander Spellbook's combos for the deck, alternate-win cards fed by infinite engines, and alternate wins "
              "the race checks itself (Felidar Sovereign, Test of Endurance, Epic Struggle, Mayael's Aria, Biovisionary)"),
    "control": ("Control, stax and denial: survive, then win with a finisher",
                "A goldfish has no opponents to stop, so these decks are measured by their finishers (combos, threats, "
                "drains); the denial cards themselves don't add damage"),
    "type": ("Creature type: a tribe with lords and payoffs",
             "Combat with the tribe's creatures, lords and anthems for that type, \"+1/+1 for each other X\", tribal "
             "token makers and cost reducers, plus whatever route the tribe uses (Elves' drains, Ninjas' combat damage)"),
    "format": ("Deckbuilding or format restriction",
               "Not a way to win: the deck is played like any other and wins by its cards"),
}

T = {}
for k, tags in {
    "wide": "Tokens, Go Wide, Populate, Amass, Offspring, Incubate, Myriad, Squad, Hare Apparent, Saprolings, Treasure, "
            "Anthems, Weenies, Thopters, Servos, Eggs, Party, Squirrels",
    "tall": "+1/+1 Counters, Counters Matter, Proliferate, Modified Creatures, Power Matters, Power, Stompy, Toughness Matters, "
            "Defenders, Experience Counters, Hydras, Modular, Enrage, Heroic, Level Up, Training, Bloodthirst, Mutate, Explore, "
            "Big Mana, Eldrazi, Annihilator, Vanilla, Slime Against Humanity, Rat Colony, Relentless Rats, Spore Counters, "
            "Counters Matter, Monstrosity, Lhurgoyfs, Charge Counters, -1/-1 Counters, Power-up, Increment, Craft, Devoid",
    "voltron": "Voltron, Equipment, Auras, Commander Matters, Stoneblade, Sunforger, Cheerios, Exalted, Dethrone, Mounts, "
               "Unblockable, Landwalk, Skulk, Menace, Horsemanship, Flying, Reach, Indestructible, Deathtouch, First Strike, Keywords",
    "combat": "Aggro, Extra Combats, Extra Turns, Attack Triggers, Double Strike, Haste, Vehicles, Spacecraft, Tap / Untap, "
              "Glass Cannon, Zoo, Ninjutsu, Freerunning, Dash, Banding, Speed, Battles, Mayhem, Web-slinging, Sneak",
    "poison": "Infect, Phyrexians, Oil Counters, Toxic, Corrupted",
    "mill": "Mill, Persistent Petitioners, Rad Counters, Islands Matter",
    "burn": "Burn, Group Slug, Lifedrain, Pingers, Self-Damage, X Spells, Wheels, Curses, Devotion, Dragon's Approach, "
            "Fling, Firebending, Life Exchange, Hellbent, Second Draw, Extra Upkeeps, Shrines, Energy, Deserts, "
            "Mountains Matter, Swamps Matter",
    "aristocrats": "Aristocrats, Sacrifice, Food, Clues, Blood, Self-Destruct, LTB Effects, Exploit, Rube Goldberg",
    "lifegain": "Lifegain",
    "lands": "Landfall, Lands Matter, Ramp, Tron, Guildgates, Land Animation, Earthbending, Mana Dorks, Mana Rocks, Caves, "
             "Towns, Forests Matter, Plains Matter, Snow",
    "cheat": "Reanimator, Graveyard, Self-Mill, Dredge, Sneak Attack, Polymorph, Birthing Pod, Primal Surge, Shadowborn Apostles, "
             "Unnatural, Delirium, Descend, Flashback, Retrace, Madness, Self-Discard, Looting",
    "spells": "Spellslinger, Storm, Spell Copy, Prowess, Cantrips, Cascade, Discover, Arcane, All Spells, Lessons, "
              "Miracles, Foretell, Suspend, Plot, Kicker, Modal Spells, Adventures, Cycling, Flash, Convoke, Improvise, "
              "Affinity, Evoke, Warp, Prepared, Repartee, Paradigm, Impulse Draw, Topdeck, Delver, Opus, Summons, Airbending, "
              "Waterbending",
    "value": "Midrange, Good Stuff, Blink, ETB, Clones, Card Draw, Legends, Historic, Toolbox, Activated Abilities, "
             "Triggered Abilities, Planeswalkers, Sagas, Monarch, Scry, Surveil, Connive, Morph, Transform, Rooms, "
             "Dungeon, The Ring, Attractions, Stickers, Day / Night, Multicolor Matters, Color Hack, Type Hack, Exile, "
             "Ad Nauseam, Hand Size, Clash, Sunburst, Blight, Storied, Job Select, Bobbleheads, Phasing, Fight, Bounce, "
             "Empower Jace, Strange New Worlds, Villainous Choice, Crime, Outlaws, Voting, Die Roll, Coin Flip, Chaos, "
             "Time Counters, Federation, Tempest Hawk, Templar Knights, Books, Cid, Paradox, Lure, Saboteurs",
    "combo": "Combo, Doomsday, Turbo",
    "control": "Control, Stax, Prison, Pillow Fort, Hatebears, Counterspells, Tempo, Land Destruction, Blue Moon, Politics, "
               "Group Hug, Theft, Donate, Stun, Turbo Fog, Aikido, Forced Combat, Discard",
    "format": "Kaheera Companion, Lurrus Companion, Keruga Companion, Umori Companion, Obosh Companion, Jegantha Companion, "
              "Gyruda Companion, Yorion Companion, Zirda Companion, Old School, Premodern, European Highlander, Value Vintage, "
              "Custom Cards, Planechase, Creatureless, Rock",
}.items():
    for x in tags.split(","):
        T[x.strip()] = k

# routes the simulator does not play out, and why
NOT_MODELLED = {
    "Forced Combat": "Goad makes opponents attack each other; a goldfish has no opposing creatures, so only the deck's own damage counts.",
    "Theft": "Stealing needs opponents' cards; a goldfish has none, so only the deck's own threats count.",
    "Donate": "Giving opponents bad permanents (Hellkite Tyrant, Demonic Pact) doesn't happen in a goldfish.",
    "Dungeon": "The Undercity is played (taking the initiative: ventures on entering and every upkeep, best path for damage); the other dungeons aren't yet.",
    "The Ring": "Ring tempts aren't played out; the ring-bearer attacks like any creature.",
    "Attractions": "Attractions aren't played out.",
    "Coin Flip": "Coin flips aren't rolled; Chance Encounter counts through Spellbook combos only.",
    "Die Roll": "Die rolls aren't rolled.",
    "Voting": "Votes need opponents; not played out.",
    "Energy": "Energy isn't tracked; energy payoffs that just deal damage when they enter still count.",
    "Day / Night": "Day and night aren't tracked.",
    "Discard": "Making opponents discard doesn't damage them unless a payoff does (Waste Not isn't read).",
    "Land Animation": "Lands that become creatures by a static effect aren't read; earthbend is.",
    "Phasing": "Phasing isn't played out.",
}


def main(bench_path, out_path):
    bench = json.load(open(bench_path))
    tribal = set(json.load(open(sys.argv[3]))["tribal"]) if len(sys.argv) > 3 else set()
    rows = []
    for x in bench:
        route = T.get(x["tag"]) or ("type" if x["tag"] in tribal else "value")
        res = x.get("result")
        if res:
            bt = res["by_turn"]
            kits = sorted(res["by_kit"].items(), key=lambda kv: -kv[1])
            why = ", ".join(f"{k.replace('Spellbook: ', 'combo: ')} {v / res['games']:.0%}" for k, v in kits[:2] if v / res["games"] >= 0.01)
            rows.append((x["tag"], x.get("decks") or 0, route, x.get("commander", ""), bt[7], bt[min(11, len(bt) - 1)], why))
        else:
            rows.append((x["tag"], x.get("decks") or 0, route, x.get("commander", ""), None, None, ""))
    lines = ["# Strategies: how each one wins, and how the simulator plays it", "",
             "Every strategy on [EDHREC's tag list](https://edhrec.com/tags), grouped by how the deck actually takes "
             "players out. The **benchmark** columns are a check that the simulator sees those wins: for each tag, "
             "EDHREC's most popular commander for it, EDHREC's average deck for that commander and tag, 600 goldfish "
             "games against 3 opponents at 40 life, Commander Spellbook combos on (the page's defaults).", "",
             "Goldfish numbers are fast by design (no blockers, removal or counterspells) and an average deck isn't "
             "a tuned one, so read them as \"the route is played\", not as how fast the deck is in real games.", ""]
    for key, (title, how) in ROUTES.items():
        mine = sorted((r for r in rows if r[2] == key), key=lambda r: -r[1])
        if not mine:
            continue
        lines += [f"## {title}", "", f"**What the simulator plays:** {how}.", "",
                  "| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |",
                  "|---|---:|---|---:|---:|---|"]
        for tag, n, _, cmd, t8, t12, why in mine:
            note = f" ({NOT_MODELLED[tag]})" if tag in NOT_MODELLED else ""
            cell = lambda v: "–" if v is None else f"{v:.0%}"
            lines.append(f"| {tag}{note} | {n:,} | {cmd or '–'} | {cell(t8)} | {cell(t12)} | {why or '–'} |")
        lines.append("")
    open(out_path, "w").write("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
