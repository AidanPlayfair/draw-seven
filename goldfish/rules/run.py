"""Play goldfish games with the rules engine and summarise them."""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field

from .core import Game
from .ai import GoldfishAI
from .turn import take_turn
from . import carddata


@dataclass
class EngineResult:
    games: int
    turns: int
    wins_by_turn: list = field(default_factory=list)       # cumulative share of games won by each turn
    damage_by_turn: list = field(default_factory=list)     # average damage dealt to opponents by each turn
    progress_by_turn: list = field(default_factory=list)   # average share of the way to lethal
    how: Counter = field(default_factory=Counter)
    unsupported: dict = field(default_factory=dict)        # card -> reasons, with how many games it came up in
    losses: int = 0
    seconds: float = 0.0
    logs: list = field(default_factory=list)
    engine: str = "python"                                  # or "rust" (engine/, via fast.py)

    def to_dict(self):
        return {"games": self.games, "turns": self.turns, "wins_by_turn": self.wins_by_turn, "damage_by_turn": self.damage_by_turn,
                "progress_by_turn": self.progress_by_turn, "how": dict(self.how.most_common(8)),
                "unsupported": {k: sorted(v) for k, v in self.unsupported.items()}, "losses": self.losses,
                "seconds": round(self.seconds, 2), "engine": self.engine}


def _mulligan(g: Game, ai: GoldfishAI, commander: bool):
    me = g.me
    mulls = 0
    while True:
        for o in list(me.hand):
            me.hand.remove(o)
            o.zone = "Library"
            me.library.append(o)
        g.rng.shuffle(me.library)
        for _ in range(7):
            o = me.library.pop(0)
            o.zone = "Hand"
            me.hand.append(o)
        free = 1 if commander else 0
        bottom_n = max(0, mulls - free)
        if ai.keep(g, me.hand, bottom_n) or mulls >= 3:
            for o in ai.bottom(g, list(me.hand), bottom_n):
                me.hand.remove(o)
                o.zone = "Library"
                me.library.append(o)
            return mulls
        mulls += 1


def _leylines(g: Game):
    for o in list(g.me.hand):
        if any(k.startswith("MayEffectFromOpeningHand") for k in g._base_cached(o).keywords):
            c = g._base_cached(o)
            sv = next((k.split(":", 1)[1] for k in c.keywords if k.startswith("MayEffectFromOpeningHand")), "")
            if sv in c.svars:
                from ..forge import params
                g.run_chain(g._chain_of(params(c.svars[sv]), c.svars), {"src": o, "me": g.me, "svars": c.svars})
            elif "Leyline" in o.name:
                g.move(o, "Battlefield")


def play_game(deck, commanders=(), turns=8, seed=0, opponents=3, life=40, on_play=True, draw_first=False, combos=None,
              log=False, opp_library=None, cards=None, search=True, disruption=0.0, priors=None, game_seconds=None):
    ai = GoldfishAI(combos, search=search, priors=priors)
    g = Game(deck, commanders, opponents=opponents, life=life, seed=seed, ai=ai, on_play=on_play, draw_first=draw_first,
             max_turns=turns, cards=cards)
    g.opp_library = opp_library or (92 if commanders else 53)
    g.disruption = disruption
    g.deadline = time.time() + game_seconds if game_seconds else None
    g.extra_main_after_combat = False
    g.logging = log
    _mulligan(g, ai, bool(commanders))
    _leylines(g)
    dmg, prog = [], []
    t = 0
    while t < turns and not g.won and not g.lost:
        if g.deadline and time.time() > g.deadline:
            g.flag("(game)", "stopped: took too long")
            break
        take_turn(g)
        t = g.turn
        while g.extra_turns and not g.won and not g.lost and g.turn < turns:
            g.extra_turns -= 1
            dmg.append(g.total_damage)
            prog.append(_progress(g))
            take_turn(g)
        dmg.append(g.total_damage)
        prog.append(_progress(g))
    while len(dmg) < turns:
        dmg.append(dmg[-1] if dmg else 0)
        prog.append(1.0 if g.won else (prog[-1] if prog else 0))
    return g, dmg[:turns], prog[:turns]


def _progress(g: Game) -> float:
    if g.won:
        return 1.0
    tot = 0.0
    for p in g.opps:
        if p.lost:
            tot += 1
            continue
        a = 1 - max(0, p.life) / p.start_life
        b = p.poison / 10
        c = max(p.cmd_damage.values(), default=0) / 21
        tot += min(1.0, max(a, b, c))
    return tot / max(1, len(g.opps))


def run_games(deck, commanders=(), games=100, turns=8, seed=1, opponents=3, life=40, on_play=True, draw_first=False,
              combos=None, time_limit=None, logs=0, cards=None, search=True, progress=None, disruption=0.0, priors=None, game_seconds=None) -> EngineResult:
    t0 = time.time()
    res = EngineResult(games=0, turns=turns)
    wins = [0] * turns
    dmg = [0.0] * turns
    prog = [0.0] * turns
    seen = {}
    for i in range(games):
        if time_limit and time.time() - t0 > time_limit and i >= 10:
            break
        g, d, pg = play_game(deck, commanders, turns, seed * 100003 + i, opponents, life, on_play, draw_first, combos,
                             log=i < logs, cards=cards, search=search, disruption=disruption, priors=priors, game_seconds=game_seconds)
        if progress:
            progress(i + 1, games)
        res.games += 1
        if g.won and g.win_turn is not None and g.win_turn <= turns:
            for t in range(g.win_turn - 1, turns):
                wins[t] += 1
            res.how[getattr(g, "win_why", "win")] += 1
        if g.lost:
            res.losses += 1
        for t in range(turns):
            dmg[t] += d[t]
            prog[t] += pg[t]
        for k, v in g.unsupported.items():
            seen.setdefault(k, set()).update(v)
        if i < logs:
            res.logs.append(g.log)
    n = max(1, res.games)
    res.wins_by_turn = [w / n for w in wins]
    res.damage_by_turn = [x / n for x in dmg]
    res.progress_by_turn = [x / n for x in prog]
    res.unsupported = seen
    res.seconds = time.time() - t0
    return res


# ============================================================================ static coverage
def coverage(names) -> dict:
    """Which of these cards the engine can run in full, from their scripts alone."""
    from .effects import HANDLERS, NOOP, NEED_OPPONENT
    ok, partial, missing = [], {}, []
    for n in names:
        cd = carddata.card_def(n)
        if cd is None:
            missing.append(n)
            continue
        why = script_gaps(cd)
        if why:
            partial[n] = sorted(why)
        else:
            ok.append(n)
    return {"ok": ok, "partial": partial, "missing": missing}


TRIGGER_MODES = {"ChangesZone", "ChangesZoneAll", "Phase", "SpellCast", "SpellCastOrCopy", "Attacks", "AttackersDeclared",
                 "AttackersDeclaredOneTarget", "DamageDone", "DamageDoneOnce", "Drawn", "LifeGained", "LifeLost", "Sacrificed",
                 "Discarded", "TapsForMana", "Taps", "Untaps", "TokenCreated", "Cycled", "LandPlayed", "CounterAdded",
                 "CounterAddedOnce", "AbilityCast", "SearchedLibrary", "Transformed", "Always", "Milled", "TurnFaceUp",
                 "DiscardedAll", "DamageDealtOnce", "Scry", "Surveil", "ClassLevelGained", "Exiled", "RolledDie",
                 "RolledDieOnce", "FlippedCoin", "LifeLostAll", "TokenCreatedOnce"}
# modes that need an opponent to do something: never fire in a goldfish, so they're not a gap
TRIGGER_NEVER = {"Blocks", "AttackerBlocked", "AttackerBlockedByCreature", "AttackerUnblocked", "AttackerUnblockedOnce",
                 "BecomesTarget", "BecomesTargetOnce", "Countered", "Destroyed", "Exploited", "ChangesController",
                 "DamageAll", "LosesGame", "FacesDilemma", "BecomesMonarch", "Championed", "Fight", "Vote",
                 "SpellAbilityCast", "TurnBegin", "NewGame", "PlaneswalkedTo", "ChaosEnsues", "SetInMotion",
                 "PlanarDice", "Abandoned", "BecomeMonstrous", "CommitCrime", "RingTemptsYou", "UnlockDoor", "FullyUnlock",
                 "Mutates", "CounterPlayerAddedAll", "MilledAll", "ManaExpend", "AbilityTriggered", "ManaAdded", "SpellCopy", "CounterRemoved", "Connives",
                 "Unattached", "AbilityResolves", "Explores"}
STATIC_OK = {"OptionalAttackCost", "CantAttack,CantBlock,CantBeActivated", "AssignCombatDamageAsUnblocked",
             "NumLoyaltyAct", "Continuous", "ReduceCost", "Panharmonicon", "IgnoreLegendRule", "UnspentMana", "CastWithFlash",
             "CantBlockBy", "CantBlock", "CantAttack", "CantBeCast", "CantBeActivated", "RaiseCost", "MustAttack",
             "CantTarget", "CantAttack,CantBlock", "MinMaxBlocker", "CantGainLife", "CantDraw", "UntapOtherPlayer",
             "CantAttackUnless", "AttackRestrict", "BlockRestrict", "MustBlock", "CantBlockUnless", "CantPreventDamage",
             "IgnoreHexproof", "CantSacrifice", "CantPutCounter", "CantBeCopied", "CanAttackDefender", "CantPayLife",
             "DisableTriggers", "CantPlayLand", "MaxHandSize", "ActivateAbilityAsIfHaste", "CantExile", "CantDiscard",
             "AlternativeCost", "OptionalCost", "ManaConvert", "CombatDamageToughness", "Activations"}
REPL_OK = {"Moved", "CreateToken", "AddCounter", "DamageDone", "Untap", "GainLife", "Draw", "Counter", "BeginPhase",
           "GameLoss", "GameWin", "ProduceMana", "BeginTurn", "LifeReduced", "LoseMana", "Mill", "Proliferate",
           "RollDice", "TurnFaceUp"}
KW_OK = {"Flying", "Trample", "Vigilance", "Haste", "Lifelink", "Deathtouch", "Reach", "Menace", "Ward", "First Strike",
         "Double Strike", "Defender", "Indestructible", "Hexproof", "Shroud", "Flash", "Changeling", "Devoid", "Partner",
         "Partner with", "Choose a Background", "Friends forever", "Doctor's companion", "Protection", "Landwalk",
         "Fear", "Intimidate", "Shadow", "Horsemanship", "Skulk", "Split second", "Infect", "Toxic", "Wither", "Myriad",
         "Storm", "Cascade", "Prowess", "Exalted", "Extort", "Battle cry", "Mobilize", "Equip", "Enchant", "etbCounter",
         "ETBReplacement", "Cycling", "TypeCycling", "Flashback", "Kicker", "Escape", "Warp", "Dash", "Evoke", "Crew",
         "Affinity", "Chapter", "Rebound", "Annihilator", "Dethrone", "Melee", "MayEffectFromOpeningHand", "Living Weapon",
         "Haunt", "Ninjutsu", "Plainswalk", "Islandwalk", "Swampwalk", "Mountainwalk", "Forestwalk", "Banding",
         "Flanking", "Bushido", "Rampage", "Provoke", "Lure", "CARDNAME can't block.", "Hexproof:Card.Black",
         "Start your engines", "Umbra armor", "Totem armor", "Legend", "Backup", "Convoke",
         # keyword abilities done in keywords.py / actions.py
         "Overload", "Station", "Cumulative upkeep", "Class", "Gift", "AlternateAdditionalCost", "Hideaway", "Foretell",
         "Suspend", "Ascend", "Transmute", "Morph", "Megamorph", "Disguise", "Improvise", "Offspring", "Delve", "Multikicker",
         "Madness", "Unearth", "Evolve", "Encore", "Buyback", "Persist", "Undying", "Fabricate", "Eternalize", "Embalm",
         "Echo", "Modular", "Saddle", "Reconfigure", "Harmonize", "Plot", "Bargain", "Squad", "Vanishing", "Mentor",
         "Devour", "Outlast", "Miracle", "Job select", "Firebending", "Impending",
         # cast normally / never chosen in a goldfish (optional or needs another player), so nothing is lost
         "Companion", "Soulbond", "Daybound", "Nightbound", "Dredge", "Mutate", "Splice", "Cipher", "Bestow", "Sneak",
         "Mayhem", "Paradigm", "Spree", "Escalate", "Entwine", "Tiered", "Strive",
         "Graft", "Ravenous", "For Mirrodin", "Blitz", "Level up", "Jump-start", "Retrace", "Spectacle", "Undaunted",
         # deck-building or optional choices a goldfish never needs to make, or cast the normal way
         "DeckLimit", "A deck can have any number of cards named CARDNAME.", "CARDNAME can be your commander.",
         "You may choose not to untap CARDNAME during your untap step.", "Compleated", "Afflict", "Exploit",
         "Replicate", "Casualty", "Demonstrate", "Emerge", "Prototype", "Fuse", "Craft", "Disturb",
         "More Than Meets the Eye", "Read ahead", "Storied", "Web-slinging", "Freerunning", "Increment", "Teamwork",
         "MayFlashSac", "MayFlashCost", "Riot", "Sunburst", "Training", "Afterlife", "Beam me up", "Champion",
         "Prowl", "Offering", "All creatures able to block CARDNAME do so."}


def script_gaps(cd) -> set:
    from .effects import HANDLERS, NOOP, NEED_OPPONENT
    gaps = set()
    for ch in cd.abilities:
        for p in ch:
            api = p.get("_api")
            if api not in HANDLERS and api not in NOOP and api not in NEED_OPPONENT:
                gaps.add(f"ability {api}")
    for t in cd.triggers:
        m = t.get("Mode")
        if m not in TRIGGER_MODES and m not in TRIGGER_NEVER:
            gaps.add(f"trigger {m}")
        for p in t.get("exec") or []:
            api = p.get("_api")
            if api not in HANDLERS and api not in NOOP and api not in NEED_OPPONENT:
                gaps.add(f"ability {api}")
    for s in cd.statics:
        if s.get("Mode") not in STATIC_OK:
            gaps.add(f"static {s.get('Mode')}")
    for r in cd.replacements:
        if r.get("Event") not in REPL_OK:
            gaps.add(f"replacement {r.get('Event')}")
    for k in cd.keywords:
        base = k.split(":")[0]
        if base not in KW_OK and not base.endswith("walk") and not base.startswith("Protection") and not base.startswith("Hexproof"):
            gaps.add(f"keyword {base}")
    return gaps
