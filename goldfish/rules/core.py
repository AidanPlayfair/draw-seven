"""Game state and the rules that aren't any one card's: zones, characteristics in layer order, filters,
counts, costs and mana, the stack, triggers, replacement effects, state-based actions, combat and turns."""

from __future__ import annotations

import random
import re

from . import carddata
from .carddata import CardDef, card_def, token_def, parse_mana_cost, cmc_of

ZONES = ("Library", "Hand", "Battlefield", "Graveyard", "Exile", "Stack", "Command")
COLORS = "WUBRG"
COLOR_NAMES = {"White": "W", "Blue": "U", "Black": "B", "Red": "R", "Green": "G"}
EVASION = set()                     # no blockers in a goldfish: evasion keywords don't matter


class RulesError(Exception):
    pass


class Unsupported(Exception):
    """Something in a card script the engine can't run; the card is recorded and the ability skipped."""


# ============================================================================ players and objects
class Player:
    def __init__(self, game, pid: int, life: int, is_me: bool):
        self.game, self.id, self.life, self.me = game, pid, life, is_me
        self.start_life = life
        self.poison = 0
        self.lost = False
        self.cmd_damage: dict[int, int] = {}          # commander object id -> damage dealt to this player
        self.library: list[Obj] = []
        self.hand: list[Obj] = []
        self.graveyard: list[Obj] = []
        self.exile: list[Obj] = []
        self.command: list[Obj] = []
        self.drew_from_empty = False
        self.energy = 0
        self.counters: dict[str, int] = {}
        self.life_gained_turn = 0
        self.life_lost_turn = 0
        self.damage_taken_turn = 0
        self.drawn_turn = 0

    def zone(self, z: str) -> list:
        return {"Library": self.library, "Hand": self.hand, "Graveyard": self.graveyard, "Exile": self.exile,
                "Command": self.command}[z]

    def __repr__(self):
        return "You" if self.me else f"Opponent{self.id}"


class Obj:
    """A card, token, copy or spell. Its characteristics come from Game.ch (layers applied)."""

    __slots__ = ("id", "cd", "owner", "controller", "zone", "tapped", "sick", "counters", "damage", "ts", "attached",
                 "token", "copy_of", "kicked", "xpaid", "cast_from", "entered_turn", "remembered", "imprinted",
                 "chosen", "exiled_with", "commander", "attacking", "defending", "lki", "cast_turn", "face",
                 "deathtouched", "temp", "was_cast", "paid_mana", "casts", "loyalty_used", "activations", "myriad",
                 "warped", "escaped", "flashback", "dashed", "evoked", "copied_spell", "face_down", "class_level",
                 "monstrous", "cast_by_me", "died_at", "last_counters")

    def __init__(self, game, cd: CardDef, owner: Player, zone: str, token: bool = False):
        self.id = game.next_id()
        self.cd, self.owner, self.controller, self.zone, self.token = cd, owner, owner, zone, token
        self.tapped = False
        self.sick = True
        self.counters: dict[str, int] = {}
        self.damage = 0
        self.ts = game.next_ts()
        self.attached = None
        self.copy_of: CardDef | None = None
        self.kicked = 0
        self.xpaid = 0
        self.cast_from = None
        self.entered_turn = -1
        self.remembered: list = []
        self.imprinted: list = []
        self.chosen: dict = {}
        self.exiled_with = None
        self.commander = False
        self.attacking = False
        self.defending = None
        self.lki = None
        self.cast_turn = -1
        self.face = 0
        self.deathtouched = False
        self.temp = None                 # 'sac' / 'exile' / 'hand' at the next end step
        self.was_cast = False
        self.cast_by_me = False
        self.paid_mana = 0
        self.casts = 0
        self.loyalty_used = False
        self.activations: dict = {}
        self.myriad = False
        self.warped = False
        self.escaped = False
        self.flashback = False
        self.dashed = False
        self.evoked = False
        self.copied_spell = False
        self.face_down = False
        self.class_level = 1
        self.monstrous = False
        self.died_at = -1
        self.last_counters = {}

    @property
    def name(self):
        return (self.copy_of or self.cd).name

    def __repr__(self):
        return f"<{self.name}#{self.id}@{self.zone}>"


class Chars:
    __slots__ = ("name", "types", "subtypes", "supertypes", "colors", "power", "toughness", "keywords", "abilities",
                 "triggers", "statics", "replacements", "svars", "cmc", "mana_cost", "loyalty", "no_abilities",
                 "all_creature_types", "hidden", "cant_attack", "may_play", "free_play")

    def __deepcopy__(self, memo):
        return self                  # snapshots (last known information) are never changed once taken

    def copy(self):
        c = Chars()
        for k in Chars.__slots__:
            v = getattr(self, k)
            setattr(c, k, v.copy() if isinstance(v, (set, list, dict)) else v)
        return c


def base_chars(o: Obj) -> Chars:
    cd = o.copy_of or o.cd
    c = Chars()
    c.name = cd.name
    c.types, c.subtypes, c.supertypes = set(cd.types), set(cd.subtypes), set(cd.supertypes)
    c.colors = set(cd.colors)
    if any(k.startswith("Devoid") for k in cd.keywords):
        c.colors = set()
    c.power, c.toughness = cd.power, cd.toughness
    c.keywords = list(cd.keywords)
    c.abilities = list(cd.abilities)
    c.triggers = list(cd.triggers)
    c.statics = list(cd.statics)
    c.replacements = list(cd.replacements)
    c.svars = dict(cd.svars)
    c.cmc, c.mana_cost, c.loyalty = cd.cmc, cd.mana_cost, cd.loyalty
    c.no_abilities = False
    c.all_creature_types = any(k == "Changeling" for k in cd.keywords)
    c.hidden = []
    c.cant_attack = False
    c.may_play = False
    c.free_play = []
    intrinsic_mana(c)
    if o.face_down:
        c.name, c.types, c.subtypes, c.supertypes, c.colors = "", {"creature"}, set(), set(), set()
        c.power = c.toughness = 2
        c.keywords, c.abilities, c.triggers, c.statics, c.replacements = [], [], [], [], []
        c.cmc, c.mana_cost = 0, []
    return c


_BASIC_MANA = {"plains": "W", "island": "U", "swamp": "B", "mountain": "R", "forest": "G"}
_INTRINSIC = {k: [{"_kind": "AB", "_api": "Mana", "Cost": "T", "Produced": v, "_intrinsic": True}] for k, v in _BASIC_MANA.items()}


def intrinsic_mana(c: "Chars"):
    """Basic land types give '{T}: Add {X}' (rule 305.6)."""
    c.abilities = [ch for ch in c.abilities if not (ch and ch[0].get("_intrinsic"))]
    if "land" in c.types:
        for t in ("plains", "island", "swamp", "mountain", "forest"):
            if t in c.subtypes:
                c.abilities.append(_INTRINSIC[t])


def split_kw(s: str) -> list[str]:
    return [x.strip() for x in s.split(" & ") if x.strip()]


def kw_has(ch: Chars, k: str) -> bool:
    k = k.lower()
    return any(x.split(":")[0].lower() == k for x in ch.keywords)


# ============================================================================ the game
class Game:
    def __init__(self, deck: list[str], commanders: list[str] = (), opponents: int = 3, life: int = 40,
                 seed: int = 0, ai=None, on_play: bool = True, draw_first: bool = False, max_turns: int = 10,
                 cards: dict | None = None):
        self.rng = random.Random(seed)
        self._id = 0
        self._ts = 0
        self.ver = 0
        self._chcache: dict = {}
        self._chver = -1
        self.me = Player(self, 0, life, True)
        self.opps = [Player(self, i + 1, life, False) for i in range(opponents)]
        self.players = [self.me] + self.opps
        self.battlefield: list[Obj] = []
        self.stack: list[dict] = []
        self.pending: list[dict] = []          # triggered abilities waiting to go on the stack
        self.effects: list[dict] = []          # continuous effects from resolved spells and abilities
        self.delayed: list[dict] = []
        self.turn = 0
        self.phase = ""
        self.active = self.me
        self.pool: list[tuple] = []            # (symbol, restriction filter or None, source id)
        self.lands_played = 0
        self.land_drops = 1
        self.spells_cast_turn = 0
        self.free_used: dict = {}          # (source id, turn) -> free casts used
        self.storm = 0
        self.cast_log: list[Obj] = []
        self.entered_log: list[Obj] = []
        self.died_log: list[Obj] = []
        self.extra_combats = 0
        self.extra_turns = 0
        self.won = False
        self.lost = False
        self.win_turn = None
        self.on_play, self.draw_first, self.max_turns = on_play, draw_first, max_turns
        self.unsupported: dict[str, set] = {}   # card name -> reasons
        self.log: list[str] = []
        self.logging = False
        self.ai = ai
        self.dmg_dealt_turn = 0
        self.total_damage = 0
        self.attackers_declared = 0
        self.resolving = None
        self.depth = 0
        self.card_names = set(deck) | set(commanders)
        self.cmd_tax: dict[int, int] = {}
        self.cmd_ids: set = set()
        self.combat_damage_done = False
        self.ver_action = 0
        self._once = set()
        self._active_effects = None
        self._computing = {}
        self._basecache = {}
        self.monarch = False
        self.disruption = 0.0                 # chance per opponent per turn to draw an answer
        self.answers = {}                     # opponent id -> ["counter"|"removal", ...] held (max 2)
        self._activating = set()              # mana sources being activated (their costs can't use them again)
        for n in deck:
            cd = card_def(n)
            if cd is None:
                self.flag(n, "no Forge script")
                c = (cards or {}).get(n)
                cd = carddata.from_card(c) if c is not None else _vanilla(n)
            o = Obj(self, cd, self.me, "Library")
            self.me.library.append(o)
        for n in commanders:
            cd = card_def(n)
            if cd is None:
                self.flag(n, "no Forge script")
                c = (cards or {}).get(n)
                cd = carddata.from_card(c) if c is not None else _vanilla(n)
            o = Obj(self, cd, self.me, "Command")
            o.commander = True
            self.cmd_ids.add(o.id)
            self.cmd_tax[o.id] = 0
            self.me.command.append(o)
        self.rng.shuffle(self.me.library)

    # ------------------------------------------------------------------ bookkeeping
    def next_id(self):
        self._id += 1
        return self._id

    def next_ts(self):
        self._ts += 1
        return self._ts

    def bump(self):
        self.ver += 1

    def flag(self, name: str, why: str):
        self.unsupported.setdefault(name, set()).add(why)

    def say(self, *a):
        if self.logging:
            self.log.append(f"T{self.turn} {self.phase}: " + " ".join(str(x) for x in a))

    def zone_list(self, o: Obj) -> list:
        if o.zone == "Battlefield":
            return self.battlefield
        if o.zone == "Stack":
            return [s["obj"] for s in self.stack if s.get("obj") is not None]
        return o.owner.zone(o.zone)

    def objects(self, zones=("Battlefield",), player: Player | None = None):
        for z in zones:
            if z == "Battlefield":
                for o in self.battlefield:
                    if player is None or o.controller is player:
                        yield o
            elif z == "Stack":
                for s in self.stack:
                    if s.get("obj") is not None and (player is None or s["obj"].controller is player):
                        yield s["obj"]
            else:
                for p in ([player] if player else self.players):
                    yield from p.zone(z)

    def alive_opps(self):
        return [p for p in self.opps if not p.lost]

    # ------------------------------------------------------------------ characteristics (rule 613)
    def ch(self, o: Obj) -> Chars:
        if self._chver != self.ver:
            self._chcache = {}
            self._chver = self.ver
            self._active_effects = None
        c = self._chcache.get(o.id)
        if c is None:
            if o.id in self._computing:
                # a layer dependency loop (an effect counting objects it also changes): use what's known so far
                return self._computing[o.id]
            self._computing[o.id] = base_chars(o)
            try:
                c = self._compute(o)
            finally:
                self._computing.pop(o.id, None)
            self._chcache[o.id] = c
        return c

    def _effects_now(self) -> list[dict]:
        if self._active_effects is not None:
            return self._active_effects
        self._active_effects = []         # guard against recursion while building
        effs = []
        for src in list(self.battlefield) + list(self.me.command) + list(self.me.graveyard) + list(self.me.hand) + list(self.me.exile):
            c = self._base_cached(src)
            for st in c.statics:
                if st.get("Mode") != "Continuous":
                    continue
                zone = st.get("EffectZone", "Battlefield")
                if zone != "All" and src.zone not in zone.split(","):
                    continue
                if not self.static_condition(st, src):
                    continue
                effs.append({"p": st, "src": src, "ts": src.ts, "svars": c.svars})
        for e in self.effects:
            for st in e.get("statics", ()):
                effs.append({"p": st, "src": e["src"], "ts": e["ts"], "svars": e.get("svars", {}), "eff": e})
        for pm in self.pumps_list():
            effs.append(pm)
        effs.sort(key=lambda e: e["ts"])
        self._active_effects = effs
        return effs

    def pumps_list(self):
        return [e for e in self.effects if e.get("pump")]

    def _base_cached(self, o: Obj) -> Chars:
        """Printed characteristics: depend only on the card, copy and face-down state, so kept across changes."""
        key = (o.id, id(o.cd), id(o.copy_of), o.face_down)
        c = self._basecache.get(key)
        if c is None:
            c = base_chars(o)
            self._basecache[key] = c
        return c

    def __deepcopy__(self, memo):
        """Copies for the combo search: caches aren't copied, card definitions and the AI are shared."""
        import copy as _copy
        new = self.__class__.__new__(self.__class__)
        memo[id(self)] = new
        skip = ("_chcache", "_computing", "_active_effects", "log", "_basecache", "ai")
        for k, v in self.__dict__.items():
            if k not in skip:
                setattr(new, k, _copy.deepcopy(v, memo))
        new._chcache, new._chver, new._active_effects, new._computing = {}, -1, None, {}
        new.log, new._basecache, new.ai = [], dict(self._basecache), self.ai
        return new

    def _affects(self, e: dict, o: Obj, c: Chars) -> bool:
        p = e["p"]
        if e.get("pump"):
            return o.id in e["ids"] and o.zone == "Battlefield"
        zone = p.get("AffectedZone", "Battlefield")
        if o.zone not in zone.split(","):
            return False
        src = e["src"]
        ad = p.get("AffectedDefined")
        if ad:
            if ad == "Self":
                if o is not src:
                    return False
            elif ad in ("Equipped", "Enchanted", "AttachedTo"):
                if src.attached != o.id:
                    return False
            elif ad in ("Remembered", "DirectRemembered"):
                rem = (e.get("eff") or {}).get("remembered") or src.remembered
                if o not in rem and o.id not in rem:
                    return False
            elif ad == "Imprinted":
                if o not in src.imprinted:
                    return False
            else:
                return False
        aff = p.get("Affected")
        if aff:
            if aff.startswith(("You", "Player", "Opponent")) and not ad:
                return False
            ctx = {"src": src, "me": src.controller, "svars": e.get("svars", {}), "eff": e.get("eff")}
            if not self.match(o, aff, ctx, c):
                return False
        elif not ad:
            return False
        return True

    def _compute(self, o: Obj) -> Chars:
        base = self._base_cached(o)
        effs = self._effects_now() if self._active_effects is None or self._active_effects else self._active_effects
        mine = [e for e in effs if self._affects_quick(e, o)] if effs else []
        if not mine:
            if o.zone == "Battlefield" and base.power is not None and o.counters:
                c = base.copy()
                self._counters_pt(o, c)
                return c
            return base                                     # nothing changes it: share the printed characteristics
        c = base.copy()
        # layer 1 copy effects are applied as copy_of; 4 types, 5 colours, 6 abilities, 7a-7c P/T
        for layer in (4, 5, 6, 7.1, 7.2, 7.3):
            for e in mine:
                p = e["p"]
                lay = e.get("_layers")
                if lay is None:
                    lay = e["_layers"] = {x for x in (4, 5, 6, 7.1, 7.2, 7.3) if _has_layer(p, x, e)}
                if layer not in lay:
                    continue
                if not self._affects(e, o, c):
                    continue
                self._apply(e, layer, o, c)
            if layer == 4:
                intrinsic_mana(c)
            if layer == 7.3 and o.zone == "Battlefield":
                self._counters_pt(o, c)
        return c

    def _affects_quick(self, e, o):
        if e.get("pump"):
            return o.id in e["ids"]
        z = e["p"].get("AffectedZone", "Battlefield")
        return o.zone in z.split(",")

    def _counters_pt(self, o: Obj, c: Chars):
        if c.power is None:
            return
        n = o.counters.get("P1P1", 0) - o.counters.get("M1M1", 0)
        c.power += n
        c.toughness += n
        for k, v in o.counters.items():           # +1/+2, -0/-1 style counters
            m = re.fullmatch(r"([PM])(\d)([PM])(\d)", k)
            if m and k not in ("P1P1", "M1M1"):
                c.power += (1 if m.group(1) == "P" else -1) * int(m.group(2)) * v
                c.toughness += (1 if m.group(3) == "P" else -1) * int(m.group(4)) * v

    def _apply(self, e: dict, layer, o: Obj, c: Chars):
        p = e["p"]
        src = e["src"]
        ctx = {"src": src, "me": src.controller, "svars": e.get("svars", {}), "subject": o, "eff": e.get("eff")}
        if e.get("pump"):
            if layer == 6:
                c.keywords += e.get("kws", [])
                if e.get("cant_attack"):
                    c.cant_attack = True
            elif layer == 7.2 and e.get("set_pt"):
                c.power, c.toughness = e["set_pt"]
                if e.get("types"):
                    c.types |= set(e["types"])
            elif layer == 4 and e.get("types"):
                c.types |= set(t for t in e["types"] if t in carddata.CARD_TYPES)
                c.subtypes |= set(t for t in e["types"] if t not in carddata.CARD_TYPES)
                if e.get("remove_types"):
                    c.types -= set(e["remove_types"])
            elif layer == 7.3 and c.power is not None:
                c.power += e.get("p", 0)
                c.toughness += e.get("t", 0)
            return
        if layer == 4:
            for t in (p.get("AddType") or "").split(" & "):
                t = t.strip()
                if not t:
                    continue
                tl = t.lower()
                if tl == "allcreaturetypes" or t == "AllCreatureTypes":
                    c.all_creature_types = True
                elif tl in carddata.CARD_TYPES:
                    c.types.add(tl)
                elif tl in carddata.SUPERTYPES:
                    c.supertypes.add(tl)
                else:
                    c.subtypes.add(tl)
            if p.get("AddAllCreatureTypes"):
                c.all_creature_types = True
            for t in (p.get("RemoveType") or "").split(" & "):
                tl = t.strip().lower()
                c.types.discard(tl)
                c.subtypes.discard(tl)
                c.supertypes.discard(tl)
            if p.get("RemoveCardTypes"):
                c.types = {t for t in c.types if t in ("land",)} if "land" in (p.get("AddType") or "").lower() else set()
                for t in (p.get("AddType") or "").split(" & "):
                    if t.strip().lower() in carddata.CARD_TYPES:
                        c.types.add(t.strip().lower())
            if p.get("RemoveSubTypes") or p.get("RemoveCreatureTypes") or p.get("RemoveLandTypes"):
                keep = {t.strip().lower() for t in (p.get("AddType") or "").split(" & ")}
                c.subtypes = {t for t in c.subtypes if t in keep}
        elif layer == 5:
            if p.get("SetColor"):
                c.colors = {COLOR_NAMES.get(x.strip(), "") for x in p["SetColor"].split(",")} - {""}
                if p["SetColor"] == "Colorless":
                    c.colors = set()
            if p.get("AddColor"):
                c.colors |= {COLOR_NAMES.get(x.strip(), "") for x in p["AddColor"].split(",")} - {""}
        elif layer == 6:
            if p.get("RemoveAllAbilities"):
                c.keywords, c.abilities, c.triggers, c.statics, c.replacements = [], [], [], [], []
                c.no_abilities = True
            for k in split_kw(p.get("RemoveKeyword") or ""):
                c.keywords = [x for x in c.keywords if x.split(":")[0] != k.split(":")[0]]
            kws = split_kw(p.get("AddKeyword") or "")
            c.keywords += [k for k in kws]
            for k in split_kw(p.get("AddHiddenKeyword") or ""):
                c.hidden.append(k)
                if "can't attack" in k.lower():
                    c.cant_attack = True
            sv = e.get("svars") or {}
            from ..forge import params
            for n in (p.get("AddAbility") or "").split(" & "):
                n = n.strip()
                if n and n in sv:
                    c.abilities.append(self._chain_of(params(sv[n]), sv))
            for n in (p.get("AddTrigger") or "").split(" & "):
                n = n.strip()
                if n and n in sv:
                    t = params(sv[n])
                    ex = t.get("Execute")
                    t["exec"] = self._chain_of(params(sv[ex]), sv) if ex and ex in sv else []
                    t["_svars"] = sv
                    c.triggers.append(t)
            for n in (p.get("AddStaticAbility") or "").split(" & "):
                n = n.strip()
                if n and n in sv:
                    c.statics.append(params(sv[n]))
            for n in (p.get("AddSVar") or "").split(" & "):
                n = n.strip()
                if n and n in sv:
                    c.svars[n] = sv[n]
            if p.get("MayPlay"):
                # "pay {0} rather than pay the mana cost" (Dragon's Smile, Warped Space, Darksteel Monolith):
                # an alternative cost, limited per source per turn. With DontGrantZonePermissions it only
                # applies to cards you could already cast from that zone (warped, impulse, hand).
                if p.get("MayPlayAltManaCost") is not None or p.get("MayPlayWithoutManaCost"):
                    c.free_play = c.free_play + [(src.id, p)]
                if not p.get("MayPlayDontGrantZonePermissions"):
                    c.may_play = p
        elif layer == 7.1:
            if p.get("CharacteristicDefining") and c.power is not None:
                if p.get("SetPower"):
                    c.power = self.amount(p["SetPower"], ctx)
                if p.get("SetToughness"):
                    c.toughness = self.amount(p["SetToughness"], ctx)
        elif layer == 7.2:
            if not p.get("CharacteristicDefining") and (p.get("SetPower") or p.get("SetToughness")):
                if c.power is None:
                    c.power = c.toughness = 0
                if p.get("SetPower"):
                    c.power = self.amount(p["SetPower"], ctx)
                if p.get("SetToughness"):
                    c.toughness = self.amount(p["SetToughness"], ctx)
        elif layer == 7.3:
            if c.power is not None:
                if p.get("AddPower"):
                    c.power += self.amount(p["AddPower"], ctx)
                if p.get("AddToughness"):
                    c.toughness += self.amount(p["AddToughness"], ctx)

    def _chain_of(self, p: dict, sv: dict, depth=0):
        from ..forge import params
        out = [p]
        if depth > 8:
            return out
        for key in ("SubAbility",):
            n = p.get(key)
            if n and n in sv:
                out += self._chain_of(params(sv[n]), sv, depth + 1)
        return out

    def static_condition(self, st: dict, src: Obj) -> bool:
        ctx = {"src": src, "me": src.controller, "svars": self._base_cached(src).svars}
        return self.check_conditions(st, ctx, prefix="")

    # ------------------------------------------------------------------ conditions
    def check_conditions(self, p: dict, ctx: dict, prefix: str = "") -> bool:
        """IsPresent/PresentCompare, CheckSVar/SVarCompare, Condition*, as used by statics, triggers and abilities."""
        me = ctx["me"]
        for pre in (prefix, "Condition") if prefix == "" else (prefix,):
            pres = p.get(pre + "IsPresent") if pre != "Condition" else p.get("ConditionPresent")
            if pres:
                zone = p.get(pre + "PresentZone" if pre != "Condition" else "ConditionZone", "Battlefield")
                who = p.get(pre + "PresentPlayer" if pre != "Condition" else "ConditionPlayer")
                if p.get("PresentDefined" if pre != "Condition" else "ConditionDefined"):
                    objs = self.defined(p.get("PresentDefined" if pre != "Condition" else "ConditionDefined"), ctx)
                    n = sum(1 for x in objs if isinstance(x, Obj) and self.match(x, pres, ctx))
                else:
                    n = sum(1 for x in self.objects(zone.split(","), me if who == "You" else None) if self.match(x, pres, ctx))
                cmp_ = p.get(pre + "PresentCompare" if pre != "Condition" else "ConditionCompare", "GE1")
                if not compare(n, cmp_, self, ctx):
                    return False
            sv = p.get(pre + "CheckSVar") if pre != "Condition" else p.get("ConditionCheckSVar")
            if sv:
                v = self.amount(sv, ctx)
                cmp_ = p.get(pre + "SVarCompare" if pre != "Condition" else "ConditionSVarCompare", "GE1")
                if not compare(v, cmp_, self, ctx):
                    return False
        cond = p.get("Condition")
        if cond:
            for c in cond.split(","):
                if c == "PlayerTurn" and self.active is not me:
                    return False
                if c == "NotPlayerTurn" and self.active is me:
                    return False
                if c == "Kicked" and not (ctx.get("host") or ctx["src"]).kicked:
                    return False
                if c in _CONDS and c not in ("Kicked",) and not _CONDS[c](self, ctx):
                    return False
                if c == "Threshold" and len(me.graveyard) < 7:
                    return False
                if c == "Metalcraft" and sum(1 for o in self.objects(player=me) if "artifact" in self.ch(o).types) < 3:
                    return False
                if c == "Delirium" and len({t for o in me.graveyard for t in self.ch(o).types}) < 4:
                    return False
                if c == "Hellbent" and me.hand:
                    return False
                if c == "Ferocious" and not any((self.ch(o).power or 0) >= 4 for o in self.objects(player=me) if "creature" in self.ch(o).types):
                    return False
                if c == "Revolt" and not getattr(self, "revolt", False):
                    return False
                if c in ("Adamant", "Bargain", "Blitz", "Surge", "Spectacle", "Prowl", "Raid", "Morbid", "Desert",
                         "Gift", "Corrupted", "Descend4", "Descend8", "Coven", "Domain", "Formidable", "Max speed", "Celebration"):
                    if c == "Raid" and not self.attackers_declared:
                        return False
                    if c == "Morbid" and not self.died_turn:
                        return False
        if p.get("ConditionZone") and not p.get("ConditionPresent"):
            pass
        if p.get("ActivationLimit") and ctx.get("ab_key"):
            if (ctx["src"].activations.get(ctx["ab_key"], 0)) >= int(p["ActivationLimit"]):
                return False
        return True

    @property
    def died_turn(self):
        return any(d.died_at == self.turn for d in self.died_log)

    # ------------------------------------------------------------------ filters
    def match(self, x, spec: str, ctx: dict, chx: Chars | None = None) -> bool:
        """Forge 'Valid' syntax: 'Creature.YouCtrl+Other,Artifact.nonToken'."""
        if not spec:
            return False
        for alt in _split_alts(spec):
            if self._match1(x, alt.strip(), ctx, chx):
                return True
        return False

    def _match1(self, x, spec: str, ctx: dict, chx) -> bool:
        neg = spec.startswith("!")
        if neg:
            spec = spec[1:]
        if "." in spec:
            head, props = spec.split(".", 1)
        else:
            head, props = spec, ""
        me = ctx["me"]
        if isinstance(x, Player):
            r = self._match_player(x, head, props, ctx)
            return r != neg
        if not isinstance(x, Obj):
            return False
        c = chx if chx is not None else self.ch(x)
        if not self._head_ok(x, c, head):
            return neg
        for q in _split_props(props):
            if not q:
                continue
            ok = self._prop(x, c, q, ctx)
            if not ok:
                return neg
        return not neg

    def _head_ok(self, x: Obj, c: Chars, head: str) -> bool:
        h = head.lower()
        if h in ("card", "any", ""):
            return True
        if h == "permanent":
            return x.zone == "Battlefield" or bool(c.types & {"artifact", "creature", "enchantment", "land", "planeswalker", "battle"})
        if h == "spell":
            return x.zone == "Stack" or not ("land" in c.types)
        if h == "historic":
            return "legendary" in c.supertypes or "artifact" in c.types or "saga" in c.subtypes
        if h == "emblem" or h == "effect":
            return False
        if h in carddata.CARD_TYPES:
            return h in c.types
        if h in carddata.SUPERTYPES:
            return h in c.supertypes
        if h.startswith("non"):
            return not self._head_ok(x, c, h[3:])
        if h in ("white", "blue", "black", "red", "green"):
            return COLOR_NAMES[h.capitalize()] in c.colors
        if h == "colorless":
            return not c.colors
        if h == "multicolor":
            return len(c.colors) > 1
        if h == "token":
            return x.token
        return h in c.subtypes or (c.all_creature_types and "creature" in c.types and h not in LAND_TYPES)

    def _match_player(self, p: Player, head: str, props: str, ctx) -> bool:
        me = ctx["me"]
        h = head
        if h in ("You",) and p is not me:
            return False
        if h in ("Opponent",) and (p is me):
            return False
        if h not in ("Player", "You", "Opponent", "Any"):
            return False
        for q in _split_props(props):
            if q in ("Opponent", "OppCtrl") and p is me:
                return False
            if q in ("You", "YouCtrl") and p is not me:
                return False
            if q == "Other" and p is me:
                return False
            if q == "NonActive" and p is self.active:
                return False
            if q == "Active" and p is not self.active:
                return False
            if q.startswith("withMost") or q.startswith("withLeast") or q.startswith("withHighest"):
                continue
            if q == "IsRemembered":
                src = ctx.get("src")
                if src is None or p not in src.remembered:
                    return False
            if q in ("EnchantedController", "EnchantedBy"):
                continue
        return True

    def _prop(self, x: Obj, c: Chars, q: str, ctx: dict) -> bool:
        me = ctx["me"]
        src = ctx.get("src")
        if q.startswith("!") and len(q) > 1:
            return not self._prop(x, c, q[1:], ctx)
        if q in ("greatestPower", "greatestCMC"):
            key = (lambda o: self.ch(o).power or 0) if q == "greatestPower" else (lambda o: self.ch(o).cmc)
            pool = [o for o in self.battlefield if "creature" in self.ch(o).types] if q == "greatestPower" else list(self.battlefield)
            return bool(pool) and key(x) >= max(key(o) for o in pool)
        if q in ("attackedThisTurn", "attackedOrBlockedThisTurn"):
            return x.attacking or x.chosen.get("attacked") == self.turn
        if q == "faceDown":
            return x.face_down
        if q == "faceUp":
            return not x.face_down
        if q == "attackingAlone":
            return x.attacking and self.attackers_declared == 1
        if q == "wasCastFromYourGraveyard":
            return x.was_cast and x.cast_from == "Graveyard"
        if q == "wasCastFromTheirHand":
            return x.was_cast and x.cast_from == "Hand"
        if q == "doesNotShareNameWith":
            return True
        if " " in q and not q.startswith("named"):
            head, _, rest = q.partition(" ")
            if head in ("AttachedTo", "Attached"):
                return any(o.id == x.attached and self.match(o, rest, ctx) for o in self.battlefield) if x.attached else False
            if head in ("attacking", "attackingYou"):
                return x.attacking and head == "attacking"
            if head in ("ControlledBy", "OwnedBy"):
                return (x.controller if head == "ControlledBy" else x.owner) is me if "You" in rest else (x.controller is not me)
            if head.startswith("sharesCreatureTypeWith") or head.startswith("sharesColorWith") or head.startswith("SharesColorWith"):
                return True
            q = head
        if "$" in q:
            q = q.split("$", 1)[0]
        if q in ("Self", "StrictlySelf", "CorrectedSelf"):
            return src is not None and x.id == src.id
        if q in ("Other", "StrictlyOther"):
            return src is None or x.id != src.id
        if q in ("YouCtrl",):
            return x.controller is me
        if q in ("YouOwn",):
            return x.owner is me
        if q in ("OppCtrl", "YouDontCtrl"):
            return x.controller is not me
        if q in ("OppOwn", "YouDontOwn"):
            return x.owner is not me
        if q in ("token",):
            return x.token
        if q in ("nonToken", "!token"):
            return not x.token
        if q == "IsRemembered":
            rem = ctx.get("remembered") if ctx.get("remembered") is not None else (src.remembered if src else [])
            return x in rem or (ctx.get("eff") and x in ctx["eff"].get("remembered", []))
        if q == "!IsRemembered" or q == "IsNotRemembered":
            return not self._prop(x, c, "IsRemembered", ctx)
        if q == "IsImprinted":
            return src is not None and x in src.imprinted
        if q in ("IsCommander",):
            return x.commander
        if q == "IsTriggerRemembered":
            return x in (ctx.get("trig_remembered") or [])
        if q == "attacking":
            return x.attacking
        if q in ("blocking", "blocked", "blockedByCreature"):
            return False
        if q in ("unblocked",):
            return x.attacking
        if q == "tapped":
            return x.tapped
        if q == "untapped":
            return not x.tapped
        if q in ("Basic",):
            return "basic" in c.supertypes
        if q in ("nonBasic",):
            return "basic" not in c.supertypes
        if q in ("Legendary",):
            return "legendary" in c.supertypes
        if q == "nonLegendary":
            return "legendary" not in c.supertypes
        if q == "Snow":
            return "snow" in c.supertypes
        if q == "Historic":
            return "legendary" in c.supertypes or "artifact" in c.types or "saga" in c.subtypes
        if q == "Colorless":
            return not c.colors
        if q == "nonColorless":
            return bool(c.colors)
        if q in ("MultiColor", "Multicolor"):
            return len(c.colors) > 1
        if q in ("MonoColor",):
            return len(c.colors) == 1
        if q in COLOR_NAMES:
            return COLOR_NAMES[q] in c.colors
        if q.startswith("non") and q[3:] in COLOR_NAMES:
            return COLOR_NAMES[q[3:]] not in c.colors
        if q in ("inZoneBattlefield", "OnBattlefield"):
            return x.zone == "Battlefield"
        if q.startswith("inZone"):
            return x.zone == q[6:]
        if q in ("EquippedBy", "EnchantedBy", "AttachedBy"):
            return src is not None and src.attached == x.id
        if q in ("equipped",):
            return any(o.attached == x.id and "equipment" in self.ch(o).subtypes for o in self.battlefield)
        if q in ("enchanted",):
            return any(o.attached == x.id and "aura" in self.ch(o).subtypes for o in self.battlefield)
        if q in ("modified",):
            return bool(x.counters) or any(o.attached == x.id for o in self.battlefield)
        if q == "HasCounters":
            return any(v > 0 for v in x.counters.values())
        if q == "ThisTurnEntered":
            return x.entered_turn == self.turn
        if q in ("wasCast", "wasCastByYou"):
            return x.was_cast
        if q == "wasCastFromYourHand" or q == "wasCastFromYourHandByYou" or q == "wasCastFromHand":
            return x.was_cast and x.cast_from == "Hand"
        if q == "!wasCastFromYourHand":
            return not (x.was_cast and x.cast_from == "Hand")
        if q == "wasCastFromExile":
            return x.was_cast and x.cast_from == "Exile"
        if q == "wasCastFromGraveyard":
            return x.was_cast and x.cast_from == "Graveyard"
        if q in ("kicked",):
            return x.kicked > 0
        if q == "TopLibrary":
            return x.zone == "Library" and x.owner.library and x.owner.library[0] is x
        if q == "BottomLibrary":
            return x.zone == "Library" and x.owner.library and x.owner.library[-1] is x
        if q in ("ChosenType", "IsNotChosenType"):
            t = (src.chosen.get("type") if src else None) or ""
            r = t.lower() in c.subtypes or (c.all_creature_types and "creature" in c.types)
            return r if q == "ChosenType" else not r
        if q == "NamedCard":
            return src is not None and x.name == src.chosen.get("name")
        if q.startswith("named"):
            return x.name == q[5:]
        if q.startswith("notnamed"):
            return x.name != q[8:]
        if q == "hasABasicLandType":
            return bool(c.subtypes & {"plains", "island", "swamp", "mountain", "forest"})
        if q in ("sharesNameWith", "nonChosenCard", "ExiledWithSource", "ExiledWithSourceLKI", "Imprinted"):
            if q == "ExiledWithSource" or q == "ExiledWithSourceLKI":
                return src is not None and x.exiled_with == src.id
            return True
        if q in ("DefenderCtrl", "Defending"):
            return False
        if q.startswith("with") and not q.startswith("without"):
            return kw_has(c, q[4:]) or q[4:] in ("Flying",) and False
        if q.startswith("without"):
            return not kw_has(c, q[7:])
        m = re.fullmatch(r"(cmc|power|toughness|powerOrToughness|loyalty)(LT|LE|EQ|NE|GE|GT)(.+)", q)
        if m:
            what, op, val = m.groups()
            if what == "cmc":
                v = c.cmc
            elif what == "power":
                v = c.power or 0
            elif what == "toughness":
                v = c.toughness or 0
            elif what == "loyalty":
                v = x.counters.get("LOYALTY", 0)
            else:
                v = max(c.power or 0, c.toughness or 0)
            return _cmp(v, op, self.amount(val, ctx))
        m = re.fullmatch(r"counters_(LT|LE|EQ|NE|GE|GT)(\d+|X)_(\w+)", q)
        if m:
            op, val, kind = m.groups()
            n = x.counters.get(kind, 0) if kind != "ANY" else sum(x.counters.values())
            return _cmp(n, op, self.amount(val, ctx))
        h = q.lower()
        if h.startswith("non"):
            return not self._head_ok(x, c, h[3:])
        if h in carddata.CARD_TYPES or h in carddata.SUPERTYPES or h in ("permanent", "historic"):
            return self._head_ok(x, c, h)
        if q[:1].isupper() and re.fullmatch(r"[A-Z][a-zA-Z'\-]*", q):
            return self._head_ok(x, c, h)
        if q in ("sameName", "Attached", "AttachedTo", "notTriggeredCard", "OwnedBy", "ControlledBy", "TriggeredCard",
                 "Enchanted", "Equipped"):
            return True
        if q.startswith("ControlledBy") or q.startswith("OwnedBy"):
            return x.controller is me if "You" in q else x.controller is not me
        if q.startswith("SharesColorWith") or q.startswith("sharesCreatureTypeWith") or q.startswith("SharesCreatureTypeWith"):
            return True
        if q.startswith("NotDefined") or q.startswith("Defined"):
            return True
        self.flag((src.name if src else "?"), f"filter {q}")
        return False

    # ------------------------------------------------------------------ amounts
    def amount(self, v, ctx: dict) -> int:
        if v is None:
            return 0
        if isinstance(v, int):
            return v
        v = str(v).strip()
        sign = 1
        if v.startswith("+"):
            v = v[1:]
        elif v.startswith("-") and not re.fullmatch(r"-\d+", v):
            v, sign = v[1:], -1
        if re.fullmatch(r"-?\d+", v):
            return sign * int(v)
        svars = ctx.get("svars") or {}
        if v in svars:
            return sign * self.count(svars[v], ctx)
        if v == "X":
            return sign * (ctx.get("x") or 0)
        if "$" in v:
            return sign * self.count(v, ctx)
        return 0

    def count(self, expr: str, ctx: dict, depth=0) -> int:
        """Evaluate a Forge count SVar: 'Count$Valid Creature.YouCtrl/Plus.1', 'Number$3', 'Count$xPaid'."""
        if depth > 6:
            return 0
        mod = None
        m = re.match(r"^(.*?)(/(Plus|Minus|Times|Twice|HalfDown|HalfUp|LimitMax|LimitMin|Negative|DivideEvenlyDown|Mod)(\.[^/]+)?)+$", expr)
        mods = []
        if m and "/" in expr:
            base = expr
            parts = expr.split("/")
            head = parts[0]
            rest = parts[1:]
            # 'Count$Valid Creature.YouCtrl' contains no '/', but filters may: keep only math tails
            while rest and re.match(r"(Plus|Minus|Times|Twice|HalfDown|HalfUp|LimitMax|LimitMin|Negative|DivideEvenlyDown|Mod)(\.|$)", rest[-1]):
                mods.insert(0, rest.pop())
            head = "/".join([head] + rest)
            expr = head
        v = self._count_base(expr, ctx, depth)
        for md in mods:
            name, _, arg = md.partition(".")
            a = self.amount(arg, ctx) if arg else 0
            if name == "Plus":
                v += a
            elif name == "Minus":
                v -= a
            elif name == "Times":
                v *= a
            elif name == "Twice":
                v *= 2
            elif name == "HalfDown" or name == "DivideEvenlyDown":
                v = v // (a or 2) if name == "DivideEvenlyDown" else v // 2
            elif name == "HalfUp":
                v = (v + 1) // 2
            elif name == "LimitMax":
                v = min(v, a)
            elif name == "LimitMin":
                v = max(v, a)
            elif name == "Negative":
                v = -v
            elif name == "Mod":
                v = v % (a or 1)
        return int(v)

    def _count_base(self, expr: str, ctx: dict, depth: int) -> int:
        me = ctx["me"]
        src = ctx.get("host") or ctx.get("src")
        kind, _, rest = expr.partition("$")
        trig = ctx.get("trig") or {}
        if kind == "Number":
            try:
                return int(rest)
            except ValueError:
                return 0
        if kind == "SVar":
            return self.amount(rest, ctx)
        if kind in ("TriggerCount",):
            return int(trig.get(rest, 0) or 0)
        if kind in ("ReplaceCount",):
            return int((ctx.get("repl") or {}).get(rest, 0) or 0)
        if kind in ("PlayerCountOpponents", "PlayerCountPlayers", "PlayerCountDefinedYou", "PlayerCountRemembered",
                    "PlayerCountPropertyYou"):
            players = self.alive_opps() if kind == "PlayerCountOpponents" else ([me] if "You" in kind else self.players)
            if rest == "Amount":
                return len(players)
            if rest.startswith("HighestValid") or rest.startswith("LowestValid"):
                return 0 if kind == "PlayerCountOpponents" else 0
            if rest.startswith("HighestLifeTotal"):
                return max(p.life for p in players)
            if rest.startswith("LifeTotal"):
                return players[0].life if players else 0
            if rest.startswith("CardsInHand"):
                return sum(len(p.hand) for p in players) if kind != "PlayerCountOpponents" else 0
            if rest.startswith("DamageThisTurn") or rest.startswith("LifeLostThisTurn"):
                return sum(p.life_lost_turn for p in players)
            return 0
        if kind in ("Targeted", "TargetedPlayer", "TriggeredCard", "TriggeredObject", "Remembered", "RememberedLKI",
                    "Sacrificed", "ParentTargeted", "Discarded", "Imprinted", "Exiled", "TriggeredSpellAbility",
                    "TriggeredAttacker", "Enchanted", "Equipped", "Defined", "Milled", "Revealed", "TriggeredPlayer",
                    "TriggeredTarget", "TriggeredCardLKICopy", "Tapped", "ChosenCard", "Returned", "Cloned",
                    "Created", "Destroyed"):
            objs = self._lookup(kind, ctx)
            return self._obj_prop_sum(objs, rest, ctx)
        if kind in ("SacCost", "DiscardCost", "ExiledCost", "TappedCost"):
            return len(ctx.get("sac_cost") or ()) if "Sac" in kind else len(ctx.get(kind) or ())
        if kind != "Count":
            return 0
        r = rest
        if r == "xPaid" or r == "xColorPaid":
            return ctx.get("x") or (src.xpaid if src else 0)
        if r.startswith("CardCounters."):
            kind_ = r.split(".", 1)[1]
            o = src
            return o.counters.get(kind_, 0) if o else 0
        m = re.match(r"Valid((?:Hand|Graveyard|Library|Exile|Stack|Command|Battlefield)(?:,(?:Hand|Graveyard|Library|Exile|Stack|Command|Battlefield))*)? (.+)", r)
        if m:
            zones = tuple((m.group(1) or "Battlefield").split(","))
            spec = m.group(2)
            agg = None
            if "$" in spec:
                spec, agg = spec.split("$", 1)
            objs = [o for o in self.objects(zones) if self.match(o, spec, ctx, None if o.zone in ("Battlefield", "Stack") else self._base_cached(o))]
            if not agg:
                return len(objs)
            chs = [self.ch(o) if o.zone in ("Battlefield", "Stack") else self._base_cached(o) for o in objs]
            if agg in ("GreatestCardPower", "GreatestPower"):
                return max((c.power or 0 for c in chs), default=0)
            if agg in ("GreatestCardToughness",):
                return max((c.toughness or 0 for c in chs), default=0)
            if agg in ("GreatestCMC", "GreatestCardManaCost"):
                return max((c.cmc for c in chs), default=0)
            if agg in ("CardPower", "SumPower"):
                return sum(c.power or 0 for c in chs)
            if agg in ("CardToughness", "SumToughness"):
                return sum(c.toughness or 0 for c in chs)
            if agg in ("CardManaCost", "SumCMC"):
                return sum(c.cmc for c in chs)
            if agg == "Colors":
                return len(set().union(*[c.colors for c in chs])) if chs else 0
            if agg == "DifferentCardNames":
                return len({c.name for c in chs})
            if agg.startswith("CardCounters"):
                k = agg.split(".", 1)[1] if "." in agg else "P1P1"
                return sum(o.counters.get(k, 0) for o in objs)
            if agg == "CreatureType" or agg == "DifferentCreatureTypes":
                return len(set().union(*[c.subtypes for c in chs])) if chs else 0
            return len(objs)
        mc = re.fullmatch(r"(\w+)\.(-?\w+)\.(-?\w+)", r)
        if mc and mc.group(1) in _CONDS:
            ok = _CONDS[mc.group(1)](self, ctx)
            return self.amount(mc.group(2) if ok else mc.group(3), ctx)
        if r.startswith("TypeYouCtrl.") or r.startswith("TypeOnBattlefield."):
            spec = r.split(".", 1)[1]
            return sum(1 for o in self.battlefield if (o.controller is me or "OnBattlefield" in r) and self.match(o, spec, ctx))
        if r in ("YourLifeTotal",):
            return me.life
        if r == "YourStartingLife":
            return me.start_life
        if r == "OppLifeTotal" or r == "OppGreatestLifeTotal":
            return max((p.life for p in self.alive_opps()), default=0)
        if r in ("InYourHand", "CardsInYourHand"):
            return len(me.hand)
        if r in ("InYourYard", "InYourGraveyard"):
            return len(me.graveyard)
        if r in ("InYourLibrary",):
            return len(me.library)
        if r.startswith("Devotion"):
            cols = r.split(".", 1)[1] if "." in r else ""
            want = {COLOR_NAMES.get(x, x) for x in re.split(r"[.,]", cols) if x} if not r.startswith("DevotionDual") else \
                {COLOR_NAMES.get(x, x) for x in cols.split(".")}
            n = 0
            for o in self.battlefield:
                if o.controller is me:
                    for s in self.ch(o).mana_cost:
                        if any(ch in want for ch in s if ch in COLORS):
                            n += 1
            return n
        if r.startswith("CardPower"):
            return (self.ch(src).power or 0) if src else 0
        if r.startswith("CardToughness"):
            return (self.ch(src).toughness or 0) if src else 0
        if r.startswith("CardManaCost"):
            return self.ch(src).cmc if src else 0
        if r in ("YouCastThisTurn", "ThisTurnCast_Card.YouCtrl", "SpellsCastThisTurn"):
            return self.spells_cast_turn
        if r.startswith("ThisTurnCast_"):
            spec = r.split("_", 1)[1]
            return sum(1 for o in self.cast_log if self.match(o, spec, ctx, self._base_cached(o)))
        if r.startswith("ThisTurnEntered_"):
            parts = r.split("_")
            spec = parts[-1]
            if parts[1] == "Battlefield":
                return sum(1 for o in self.entered_log if self.match(o, spec, ctx, self._base_cached(o)))
            if parts[1] == "Graveyard":
                return sum(1 for o in self.died_log if o.died_at == self.turn and self.match(o, spec, ctx, self._base_cached(o)))
            return 0
        if r == "Kicked" or r == "TimesKicked":
            return (src.kicked if src else 0)
        if r == "LifeYouGainedThisTurn":
            return me.life_gained_turn
        if r == "AttackersDeclared":
            return self.attackers_declared
        if r == "ColorsColorIdentity" or r == "ColorsCtrl":
            return len(self.color_identity())
        if r == "Domain":
            return len({t for o in self.battlefield if o.controller is me for t in self.ch(o).subtypes} &
                       {"plains", "island", "swamp", "mountain", "forest"})
        if r == "RememberedSize":
            return len(src.remembered) if src else 0
        if r == "ChosenNumber":
            return int((src.chosen.get("number") if src else 0) or 0)
        if r.startswith("Compare "):
            # 'Compare X GE3.1.0'
            mm = re.match(r"Compare (\S+) (LT|LE|EQ|NE|GE|GT)([^.]+)\.(\d+)\.(\d+)", r)
            if mm:
                a = self.amount(mm.group(1), ctx)
                b = self.amount(mm.group(3), ctx)
                return int(mm.group(4)) if _cmp(a, mm.group(2), b) else int(mm.group(5))
            return 0
        if r == "Monarch":
            return 0
        if r == "TotalOppPoisonCounters":
            return sum(p.poison for p in self.opps)
        if r in ("LifeOppsLostThisTurn", "MaxOppDamageThisTurn", "OppLifeLostThisTurn"):
            vals = [p.life_lost_turn for p in self.opps]
            return max(vals, default=0) if r.startswith("Max") else sum(vals)
        if r == "YouDrewThisTurn":
            return me.drawn_turn
        if r == "TotalCommanderCastFromCommandZone":
            return sum(self.cmd_tax.values())
        if r == "YourCountersExperience" or r.startswith("YourCounters"):
            return me.counters.get(r.replace("YourCounters", "").upper(), 0)
        if r == "ResolvedThisTurn":
            return 1
        if r == "CastTotalManaSpent":
            return src.paid_mana if src else 0
        if r.startswith("TotalDamageThisTurn") or r == "YourDamageThisTurn":
            return self.dmg_dealt_turn
        if r == "Commander" or r == "CommanderCastFromCommandZone":
            return 0
        if r == "StormCount":
            return max(0, self.spells_cast_turn - 1)
        if r.startswith("SumPower_") or r.startswith("SumCMC"):
            spec = r.split("_", 1)[1] if "_" in r else "Creature.YouCtrl"
            return sum((self.ch(o).power or 0) if "Power" in r else self.ch(o).cmc for o in self.battlefield if self.match(o, spec, ctx))
        if r.startswith("GreatestPower_") or r.startswith("HighestPower"):
            spec = r.split("_", 1)[1] if "_" in r else "Creature.YouCtrl"
            return max(((self.ch(o).power or 0) for o in self.battlefield if self.match(o, spec, ctx)), default=0)
        if r.startswith("DifferentCardNames_"):
            spec = r.split("_", 1)[1]
            return len({o.name for o in self.battlefield if self.match(o, spec, ctx)})
        if r == "TotalManaSpent":
            return src.paid_mana if src else 0
        self.flag(src.name if src else "?", f"count {r.split(' ')[0]}")
        return 0

    def _lookup(self, kind: str, ctx: dict) -> list:
        trig = ctx.get("trig") or {}
        if kind in ("Targeted", "ParentTargeted"):
            return [t for t in (ctx.get("targets") or []) if isinstance(t, Obj)] or [t for t in (ctx.get("parent_targets") or []) if isinstance(t, Obj)]
        if kind == "TargetedPlayer":
            return [t for t in (ctx.get("targets") or []) if isinstance(t, Player)]
        if kind in ("TriggeredCard", "TriggeredObject", "TriggeredCardLKICopy", "TriggeredAttacker", "TriggeredSpellAbility"):
            t = trig.get("Card") or trig.get("Attacker")
            return [t] if t is not None else []
        if kind in ("Remembered", "RememberedLKI"):
            src = ctx.get("src")
            return list(src.remembered) if src else []
        if kind == "Imprinted":
            src = ctx.get("src")
            return list(src.imprinted) if src else []
        if kind in ("Sacrificed",):
            return list(ctx.get("sacrificed") or ()) + list(ctx.get("sac_cost") or ())
        if kind in ("Discarded",):
            return list(ctx.get("discarded") or ())
        if kind in ("Enchanted", "Equipped"):
            src = ctx.get("src")
            return [o for o in self.battlefield if src and o.id == src.attached]
        return []

    def _obj_prop_sum(self, objs, prop: str, ctx) -> int:
        n = 0
        for o in objs:
            if isinstance(o, Player):
                if prop in ("LifeTotal",):
                    n += o.life
                elif prop == "CardsInHand":
                    n += len(o.hand)
                continue
            if not isinstance(o, Obj):
                continue
            c = self.ch(o) if o.zone in ("Battlefield", "Stack") else self._base_cached(o)
            if prop.startswith("CardPower"):
                n += c.power or 0
            elif prop.startswith("CardToughness"):
                n += c.toughness or 0
            elif prop.startswith("CardManaCost"):
                n += c.cmc
            elif prop.startswith("CardCounters"):
                n += o.counters.get(prop.split(".", 1)[1] if "." in prop else "P1P1", 0)
            elif prop == "Amount":
                n += 1
            elif prop.startswith("Valid"):
                spec = prop.split(" ", 1)[1] if " " in prop else "Card"
                n += 1 if self.match(o, spec, ctx, c) else 0
            elif prop.startswith("CardNumColors"):
                n += len(c.colors)
            elif prop.startswith("CardNumTypes"):
                n += len(c.types)
        return n

    def color_identity(self) -> set:
        ci = set()
        for o in self.me.command:
            if o.commander:
                cd = o.cd
                ci |= set(cd.colors)
                for s in cd.oracle:
                    pass
        return ci or set(COLORS)

    # ------------------------------------------------------------------ defined objects and players
    def defined(self, spec: str | None, ctx: dict) -> list:
        me = ctx["me"]
        src = ctx.get("src")
        trig = ctx.get("trig") or {}
        if not spec:
            return []
        out = []
        for d in spec.split(" & "):
            d = d.strip()
            if d in ("Self", "CorrectedSelf", "OriginalHost", "Self.YouCtrl"):
                out += [src] if src is not None else []
            elif d in ("You", "Player.You"):
                out.append(me)
            elif d in ("Opponent", "Player.Opponent", "Player.OpponentOf You", "OppNonTeam"):
                out += self.alive_opps()
            elif d in ("Player",):
                out += [p for p in self.players if not p.lost]
            elif d in ("Targeted", "ThisTargetedCard", "ParentTarget", "TargetedCard", "TargetedLKICopy"):
                out += [t for t in (ctx.get("targets") or ctx.get("parent_targets") or []) if isinstance(t, Obj)]
            elif d in ("TargetedPlayer", "ParentTargetedPlayer"):
                out += [t for t in (ctx.get("targets") or ctx.get("parent_targets") or []) if isinstance(t, Player)]
            elif d in ("TargetedController", "TargetedOwner"):
                out += [t.controller if d.endswith("Controller") else t.owner for t in (ctx.get("targets") or ctx.get("parent_targets") or [])
                        if isinstance(t, Obj)]
            elif d in ("Enchanted", "Equipped", "AttachedTo"):
                out += [o for o in self.battlefield if src is not None and o.id == src.attached]
            elif d in ("EnchantedController", "EquippedController"):
                out += [o.controller for o in self.battlefield if src is not None and o.id == src.attached]
            elif d in ("Remembered", "DirectRemembered", "RememberedLKI", "RememberedCard"):
                out += list((ctx.get("remembered") if ctx.get("remembered") is not None else (src.remembered if src else [])))
            elif d == "Imprinted":
                out += list(src.imprinted) if src else []
            elif d in ("TriggeredCard", "TriggeredCardLKICopy", "TriggeredObject", "TriggeredAttacker", "TriggeredNewCardLKICopy",
                       "TriggeredSource", "TriggeredSourceLKICopy", "TriggeredCardController"):
                t = trig.get("Card") or trig.get("Attacker") or trig.get("Source")
                if d == "TriggeredCardController":
                    out += [t.controller] if t is not None else []
                else:
                    out += [t] if t is not None else []
            elif d in ("TriggeredPlayer", "TriggeredActivator", "TriggeredTarget", "TriggeredDefendingPlayer", "TriggeredAttackingPlayer"):
                t = trig.get("Player") or trig.get("Activator") or trig.get("Target") or trig.get("Defending")
                out += [t] if t is not None else []
            elif d in ("Sacrificed", "SacrificedCards"):
                out += list(ctx.get("sacrificed") or ()) + list(ctx.get("sac_cost") or ())
            elif d == "Discarded":
                out += list(ctx.get("discarded") or ())
            elif d == "TopOfLibrary":
                out += me.library[:1]
            elif d == "ChosenCard":
                c = (src.chosen.get("card") if src else None)
                out += [c] if c is not None else []
            elif d.startswith("Valid "):
                spec2 = d[6:]
                out += [o for o in self.battlefield if self.match(o, spec2, ctx)]
            elif d.startswith("ValidGraveyard ") or d.startswith("ValidHand ") or d.startswith("ValidExile "):
                z, spec2 = d.split(" ", 1)
                out += [o for o in self.objects((z[5:],)) if self.match(o, spec2, ctx)]
            elif d == "Spawner" or d == "Creator":
                out += [me]
            elif d == "ReplacedCard":
                r = (ctx.get("repl") or {}).get("Card")
                out += [r] if r is not None else []
            elif d in ("TriggeredAttackerLKICopy", "TriggeredSources", "TriggeredSourcesLKICopy", "TriggeredObjectLKICopy"):
                t = trig.get("Attacker") or trig.get("Source") or trig.get("Card")
                out += [t] if t is not None else []
            elif d in ("TargetedAndYou",):
                out += [t for t in (ctx.get("targets") or []) if isinstance(t, (Obj, Player))] + [me]
            elif d in ("ThisTargetedPlayer",):
                out += [t for t in (ctx.get("targets") or []) if isinstance(t, Player)]
            elif d.startswith("Targeted.") or d.startswith("Remembered."):
                base, spec2 = d.split(".", 1)
                out += [o for o in self.defined(base, ctx) if isinstance(o, Obj) and self.match(o, spec2, ctx)]
            elif d in ("DelayTriggerRememberedLKI", "DelayTriggerRemembered"):
                out += list(ctx.get("remembered") or [])
            elif d in ("Player.attackedBySourceThisCombat", "DefendingPlayer", "Player.DefendingPlayer"):
                out += [src.defending] if src is not None and src.defending is not None else self.alive_opps()[:1]
            elif d in ("ExiledWith",):
                out += [o for o in self.objects(("Exile",)) if src is not None and o.exiled_with == src.id]
            elif d in ("Player.IsRemembered", "Player.Opponent+IsRemembered"):
                rem = list((ctx.get("remembered") if ctx.get("remembered") is not None else (src.remembered if src else [])))
                out += [p for p in rem if isinstance(p, Player) and (d == "Player.IsRemembered" or not p.me)]
            elif d == "TriggeredSourceController":
                t = trig.get("Source") or trig.get("Card")
                out += [t.controller] if t is not None else []
            elif d == "Parent":
                out += [src] if src is not None else []
            elif d in ("Player.Other", "Player.NonActive"):
                out += [p for p in self.players if p is not me and not p.lost]
            else:
                self.flag(src.name if src else "?", f"defined {d}")
        return out

    # ------------------------------------------------------------------ moving cards (with replacements and triggers)
    def move(self, o: Obj, dest: str, ctx: dict | None = None, tapped=False, position=0, attacking=False, cause=None,
             quiet=False, gain_control=None) -> Obj | None:
        """Move an object to a zone. Tokens leaving the battlefield cease to exist. Returns the object in its new zone."""
        origin = o.zone
        if o.commander and dest in ("Graveyard", "Exile") and origin != "Command" and \
                not (dest == "Exile" and ctx is not None and ctx.get("src") is o):   # it exiles itself to come back
            dest = "Command"                              # rule 903.9a: the owner may move it to the command zone
        if origin == "Battlefield" and dest != "Battlefield":
            o.lki = self.ch(o).copy()
        # replacement: 'Moved' effects (ETB tapped, etb counters, exile instead, Rest in Peace)
        rctx = {"tapped": tapped, "counters": {}, "dest": dest}
        if not quiet:
            dest = self._replace_move(o, origin, dest, rctx)
        self._remove(o, origin)
        if o.token and dest != "Battlefield":
            self._after_leave(o, origin, dest)
            self.bump()
            if not quiet:
                self.fire("ChangesZone", Card=o, Origin=origin, Destination=dest, cause=cause)
            return None
        o.zone = dest
        self.bump()
        if dest == "Battlefield":
            o.controller = gain_control or o.owner
            o.tapped = rctx["tapped"]
            o.sick = True
            o.entered_turn = self.turn
            o.ts = self.next_ts()
            o.damage = 0
            o.attacking = attacking
            self.battlefield.append(o)
            self.entered_log.append(o)
            for k, v in rctx["counters"].items():
                o.counters[k] = o.counters.get(k, 0) + v
            c = self.ch(o)
            if "planeswalker" in c.types and c.loyalty is not None and "LOYALTY" not in o.counters:
                o.counters["LOYALTY"] = c.loyalty
            if "battle" in c.types and "DEFENSE" not in o.counters:
                o.counters["DEFENSE"] = int(o.cd.raw_face.get("defense") or 0)
            if "saga" in c.subtypes:
                self.add_counters(o, "LORE", 1, None)
            if not quiet:
                from .keywords import on_etb
                on_etb(self, o)
        elif dest == "Library":
            lib = o.owner.library
            if position == -1 or position >= len(lib):
                lib.append(o)
            else:
                lib.insert(position, o)
        elif dest == "Stack":
            pass
        elif dest == "None":
            pass
        else:
            o.owner.zone(dest).append(o)
        if origin == "Battlefield":
            self._after_leave(o, origin, dest)
        if dest != "Battlefield":
            o.tapped = False
            if origin == "Battlefield":
                o.last_counters = dict(o.counters)
            o.counters = {} if dest != "Stack" else o.counters
            o.attacking = False
            if dest not in ("Stack",):
                o.attached = None
        if dest == "Graveyard" and origin == "Battlefield":
            o.died_at = self.turn
            self.died_log.append(o)
            lki = o.lki
            if lki is not None and any(k.split(":")[0] in ("Persist", "Undying", "Modular", "Afterlife") for k in lki.keywords):
                from .keywords import on_dies
                self.pending.append({"py": (lambda o=o, lki=lki: on_dies(self, o, lki)), "src": o, "me": o.owner,
                                     "svars": {}, "chain": [], "desc": "dies keyword"})
        self.say("moved", o.name, origin, "->", dest)
        if dest == "Exile" and not quiet:
            self.fire("Exiled", Card=o)
        if not quiet:
            self.fire("ChangesZone", Card=o, Origin=origin, Destination=dest, cause=cause)
        return o

    def _remove(self, o: Obj, origin: str):
        if origin == "Battlefield":
            if o in self.battlefield:
                self.battlefield.remove(o)
        elif origin == "Stack":
            self.stack[:] = [s for s in self.stack if s.get("obj") is not o]
        elif origin in ("Library", "Hand", "Graveyard", "Exile", "Command"):
            z = o.owner.zone(origin)
            if o in z:
                z.remove(o)

    def _after_leave(self, o: Obj, origin: str, dest: str):
        for x in self.battlefield:
            if x.attached == o.id:
                x.attached = None
        o.attached = None
        self.effects = [e for e in self.effects if not (e.get("pump") and o.id in e["ids"] and len(e["ids"]) == 1)
                        and not (e.get("until") == "leaves" and e["src"] is o)]

    def _replace_move(self, o: Obj, origin: str, dest: str, rctx: dict) -> str:
        c = self.ch(o) if origin == "Battlefield" else self._base_cached(o)
        # the entering object's own ETB replacements and keywords
        if dest == "Battlefield":
            for k in c.keywords:
                if k.startswith("etbCounter:"):
                    parts = k.split(":")
                    kind = parts[1]
                    n = parts[2] if len(parts) > 2 else "1"
                    ctx = {"src": o, "me": o.owner, "svars": c.svars, "x": o.xpaid}
                    cond = parts[3] if len(parts) > 3 else ""
                    if cond and "ValidCard" in cond:
                        pass
                    amt = self.amount(n, ctx)
                    amt = self._replace_counter(o, kind, amt)
                    rctx["counters"][kind] = rctx["counters"].get(kind, 0) + amt
                elif k.startswith("ETBReplacement:"):
                    parts = k.split(":")
                    sv = parts[2] if len(parts) > 2 else ""
                    if sv in c.svars:
                        from ..forge import params
                        ch = self._chain_of(params(c.svars[sv]), c.svars)
                        self.run_chain(ch, {"src": o, "me": o.owner, "svars": c.svars, "etb": rctx, "x": o.xpaid})
            for r in c.replacements:
                if r.get("Event") == "Moved" and "Battlefield" in (r.get("Destination") or "") and \
                        (r.get("ValidCard") or "").startswith("Card.Self"):
                    ex = r.get("exec") or []
                    ctx = {"src": o, "me": o.owner, "svars": c.svars, "etb": rctx, "x": o.xpaid}
                    if self.check_conditions(r, ctx, ""):
                        self.run_chain(ex, ctx)
        # other permanents' replacements (Rest in Peace, lands enter tapped for opponents, Leyline of the Void...)
        for src in list(self.battlefield):
            if src is o:
                continue
            sc = self.ch(src)
            for r in sc.replacements:
                if r.get("Event") != "Moved":
                    continue
                if r.get("Destination") and dest not in r["Destination"].split(",") and r["Destination"] != "Any":
                    continue
                if r.get("Origin") and origin not in r["Origin"].split(",") and r["Origin"] != "Any":
                    continue
                ctx = {"src": src, "me": src.controller, "svars": sc.svars, "etb": rctx}
                vc = r.get("ValidCard") or r.get("ValidLKI")
                if vc and not self.match(o, vc, ctx, c):
                    continue
                ex = r.get("exec") or []
                for p in ex:
                    api = p.get("_api")
                    if api == "ChangeZone" and p.get("Destination"):
                        dest = p["Destination"]
                    elif api == "Tap" and p.get("ETB"):
                        rctx["tapped"] = True
                    elif api == "PutCounter" and p.get("ETB"):
                        kind = p.get("CounterType", "P1P1")
                        rctx["counters"][kind] = rctx["counters"].get(kind, 0) + self.amount(p.get("CounterNum", "1"), ctx)
        return dest

    def _replace_counter(self, o: Obj, kind: str, n: int) -> int:
        for src in list(self.battlefield):
            sc = self.ch(src)
            for r in sc.replacements:
                if r.get("Event") != "AddCounter":
                    continue
                ctx = {"src": src, "me": src.controller, "svars": sc.svars, "repl": {"CounterNum": n}}
                vc = r.get("ValidCard") or "Card"
                if not self.match(o, vc.replace("+inZoneBattlefield", ""), ctx):
                    continue
                if r.get("ValidCounterType") and r["ValidCounterType"] != kind:
                    continue
                for p in r.get("exec") or []:
                    if p.get("_api") == "ReplaceCounter":
                        n = self.amount(p.get("Amount", "0"), dict(ctx, repl={"CounterNum": n}))
        return n

    # ------------------------------------------------------------------ simple game actions
    def draw(self, p: Player, n: int = 1, ctx=None):
        for _ in range(n):
            # replacement: Laboratory Maniac / Jace, Wielder of Mysteries
            if not p.library:
                if p.me and self._win_on_empty_draw():
                    self.win("drew from an empty library with a win replacement")
                    return
                p.drew_from_empty = True
                return
            o = p.library.pop(0)
            o.zone = "Hand"
            p.hand.append(o)
            p.drawn_turn += 1
            self.bump()
            self.fire("Drawn", Card=o, Player=p, Number=p.drawn_turn)
            if p.me and any(k.startswith("Miracle") for k in self._base_cached(o).keywords):
                from .keywords import on_draw
                on_draw(self, o, p.drawn_turn == 1)

    def _win_on_empty_draw(self) -> bool:
        for src in self.battlefield:
            for r in self.ch(src).replacements:
                if r.get("Event") == "Draw" and any(x.get("_api") == "WinsGame" for x in r.get("exec") or []):
                    return True
        return False

    def win(self, why: str):
        if not self.won and not self.lost:
            self.won = True
            self.win_turn = self.turn
            self.win_why = why
            self.say("WIN:", why)

    def lose_life(self, p: Player, n: int, src: Obj | None = None):
        if n <= 0:
            return
        p.life -= n
        p.life_lost_turn += n
        self.bump()
        self.fire("LifeLost", Player=p, LifeAmount=n)

    def gain_life(self, p: Player, n: int, src: Obj | None = None):
        if n <= 0:
            return
        for s in list(self.battlefield):
            for r in self.ch(s).replacements:
                if r.get("Event") == "GainLife" and p.me == (r.get("ValidPlayer", "You") in ("You",)):
                    for x in r.get("exec") or []:
                        if x.get("_api") == "ReplaceEffect" and "Twice" in (self.ch(s).svars.get(x.get("VarValue", ""), "")):
                            n *= 2
        p.life += n
        p.life_gained_turn += n
        self.bump()
        self.fire("LifeGained", Player=p, LifeAmount=n)

    def damage(self, src: Obj, target, n: int, combat=False, ctx=None):
        """Deal damage (rule 120): to players it's life loss (or poison with infect), to creatures marked damage."""
        if n <= 0 or target is None:
            return 0
        sc = self.ch(src) if src.zone in ("Battlefield", "Stack") else (src.lki or self._base_cached(src))
        n = self._replace_damage(src, target, n, combat)
        if n <= 0:
            return 0
        infect = kw_has(sc, "Infect")
        if isinstance(target, Player):
            if infect:
                target.poison += n
            else:
                target.life -= n
                target.life_lost_turn += n
            target.damage_taken_turn += n
            if combat and src.commander:
                target.cmd_damage[src.id] = target.cmd_damage.get(src.id, 0) + n
            if not target.me:
                self.dmg_dealt_turn += n
                self.total_damage += n
            for k in sc.keywords:
                if k.startswith("Toxic:") and combat:
                    target.poison += int(k.split(":")[1])
        elif isinstance(target, Obj):
            if "planeswalker" in self.ch(target).types:
                target.counters["LOYALTY"] = target.counters.get("LOYALTY", 0) - n
            elif "battle" in self.ch(target).types:
                target.counters["DEFENSE"] = target.counters.get("DEFENSE", 0) - n
            elif infect or kw_has(sc, "Wither"):
                target.counters["M1M1"] = target.counters.get("M1M1", 0) + n
            else:
                target.damage += n
            if kw_has(sc, "Deathtouch"):
                target.deathtouched = True
        if kw_has(sc, "Lifelink"):
            self.gain_life(src.controller, n, src)
        self.bump()
        self.fire("DamageDone", Source=src, Target=target, DamageAmount=n, combat=combat)
        return n

    def _replace_damage(self, src, target, n, combat):
        for s in list(self.battlefield):
            sc = self.ch(s)
            for r in sc.replacements:
                if r.get("Event") != "DamageDone":
                    continue
                ctx = {"src": s, "me": s.controller, "svars": sc.svars, "repl": {"DamageAmount": n}}
                if r.get("ValidSource") and not self.match(src, r["ValidSource"], ctx):
                    continue
                if r.get("ValidTarget") and not self.match(target, r["ValidTarget"], ctx):
                    continue
                if r.get("IsCombat") == "True" and not combat:
                    continue
                if r.get("Prevent") == "True" or r.get("PreventionEffect"):
                    continue
                for x in r.get("exec") or []:
                    if x.get("_api") == "ReplaceEffect" and x.get("VarName") == "DamageAmount":
                        n = self.amount(x.get("VarValue"), ctx)
                    elif x.get("_api") == "ReplaceDamage":
                        n = self.amount(x.get("Amount", "0"), ctx)
        return n

    def add_counters(self, o: Obj, kind: str, n: int, ctx, etb=False):
        if n <= 0:
            return
        n = self._replace_counter(o, kind, n)
        if n <= 0:
            return
        o.counters[kind] = o.counters.get(kind, 0) + n
        if kind in ("P1P1", "M1M1") and o.counters.get("P1P1") and o.counters.get("M1M1"):
            m = min(o.counters["P1P1"], o.counters["M1M1"])
            o.counters["P1P1"] -= m
            o.counters["M1M1"] -= m
        self.bump()
        self.fire("CounterAdded", Card=o, CounterType=kind, Amount=n)

    def create_tokens(self, script: str, n: int, ctx: dict, tapped=False, attacking=False, owner=None,
                      pump_kws=None, counters=None) -> list[Obj]:
        td = token_def(script)
        if td is None:
            self.flag(ctx["src"].name if ctx.get("src") else "?", f"token {script}")
            return []
        owner = owner or ctx["me"]
        n = self._replace_tokens(n, owner, td)
        if len(self.battlefield) + n > 300:                 # a runaway loop: a real game would have been won long ago
            n = max(0, 300 - len(self.battlefield))
            self.flag(ctx["src"].name if ctx.get("src") else "?", "token cap")
        out = []
        for _ in range(n):
            o = Obj(self, td, owner, "None", token=True)
            self.move(o, "Battlefield", ctx, tapped=tapped, attacking=attacking)
            if counters:
                for k, v in counters.items():
                    self.add_counters(o, k, v, ctx)
            if pump_kws:
                self.effects.append({"pump": True, "ids": {o.id}, "kws": pump_kws, "ts": self.next_ts(), "src": o,
                                     "until": "perm", "p": 0, "t": 0})
            out.append(o)
            self.fire("TokenCreated", Card=o)
        return out

    def _replace_tokens(self, n: int, owner: Player, td: CardDef) -> int:
        for s in list(self.battlefield):
            sc = self.ch(s)
            for r in sc.replacements:
                if r.get("Event") != "CreateToken":
                    continue
                if s.controller is not owner:
                    continue
                vt = r.get("ValidToken", "Card.YouCtrl")
                if "Creature" in vt.split(".")[0] and "creature" not in td.types:
                    continue
                for x in r.get("exec") or []:
                    if x.get("_api") == "ReplaceToken":
                        t = x.get("Type", "Amount")
                        if t == "Amount":
                            amt = x.get("Amount")
                            n = n * 2 if not amt else self.amount(amt, {"src": s, "me": s.controller, "svars": sc.svars,
                                                                           "repl": {"TokenNum": n}})
        return n

    def sacrifice(self, o: Obj, ctx=None):
        if o.zone != "Battlefield":
            return
        self.fire("Sacrificed", Card=o)
        self.move(o, "Graveyard", ctx, cause="sacrifice")

    def destroy(self, o: Obj, ctx=None):
        if o.zone != "Battlefield" or kw_has(self.ch(o), "Indestructible"):
            return
        self.move(o, "Graveyard", ctx, cause="destroy")

    # ------------------------------------------------------------------ triggers
    def fire(self, mode: str, **data):
        """Check every trigger for an event and queue the ones that fire (rule 603)."""
        if self.won:
            return
        dl = getattr(self, "deadline", None)
        if dl is not None:
            import time as _t
            if _t.time() > dl:
                return                                     # out of time: the game is being stopped
        data["Mode"] = mode
        cands = list(self.battlefield)
        mover = data.get("Card")
        if mode == "ChangesZone" and mover is not None and mover not in cands:
            cands.append(mover)                           # leaves-the-battlefield triggers look back (rule 603.10)
        for z in (self.me.graveyard, self.me.hand, self.me.command, self.me.exile):
            for o in z:
                if o not in cands:
                    cands.append(o)
        for e in self.effects:
            for t in e.get("triggers", ()):
                self._try_trigger(t, e["src"], data, e)
        for src in cands:
            c = (src.lki if (src is mover and src.zone != "Battlefield" and src.lki is not None and data.get("Origin") == "Battlefield")
                 else self.ch(src) if src.zone == "Battlefield" else self._base_cached(src))
            for t in c.triggers:
                if not isinstance(t, dict):
                    continue
                tz = t.get("TriggerZones", "Battlefield")
                if src is mover and mode == "ChangesZone":
                    # a card's own zone-change triggers work from where it went (ETB) or came from (dies)
                    zone_ok = src.zone in tz.split(",") or data.get("Origin") in tz.split(",") or \
                        (t.get("ValidCard", "").startswith("Card.Self") and (data.get("Destination") == src.zone or data.get("Origin") == "Battlefield"))
                else:
                    zone_ok = src.zone in tz.split(",")
                if not zone_ok:
                    continue
                self._try_trigger(t, src, data, None, c)
        for dl in list(self.delayed):
            t = dl["t"]
            if t.get("Mode", "Phase") != mode:
                continue
            if self._trigger_matches(t, dl["src"], data, {"src": dl["src"], "me": dl["me"], "svars": dl["svars"],
                                                           "remembered": dl.get("remembered")}):
                self.pending.append({"chain": dl["chain"], "src": dl["src"], "me": dl["me"], "svars": dl["svars"],
                                     "trig": dict(data), "remembered": dl.get("remembered"), "desc": "delayed"})
                if not dl.get("persist"):
                    self.delayed.remove(dl)

    def _try_trigger(self, t: dict, src: Obj, data: dict, eff, c=None):
        mode = data["Mode"]
        tm = t.get("Mode")
        if tm != mode and not (tm == "SpellCastOrCopy" and mode == "SpellCast") and \
                not (tm == "DamageDoneOnce" and mode == "DamageDone") and not (tm == "ChangesZoneAll" and mode == "ChangesZone") \
                and not (tm == "CounterAddedOnce" and mode == "CounterAdded") and not (tm == "AttackersDeclaredOneTarget" and mode == "AttackersDeclared") \
                and not (tm == "DiscardedAll" and mode == "Discarded") and not (tm == "DamageDealtOnce" and mode == "DamageDone") \
                and not (tm == "LifeLostAll" and mode == "LifeLost") and not (tm == "TokenCreatedOnce" and mode == "TokenCreated") and not (tm == "RolledDieOnce" and mode == "RolledDie"):
            return
        svars = (eff or {}).get("svars") or t.get("_svars") or (c.svars if c else self._base_cached(src).svars)
        ctx = {"src": src, "me": src.controller, "svars": svars, "trig": data,
               "remembered": (eff or {}).get("remembered") if eff else None}
        if not self._trigger_matches(t, src, data, ctx):
            return
        if tm in ("ChangesZoneAll", "DamageDoneOnce", "CounterAddedOnce", "DiscardedAll", "DamageDealtOnce", "LifeLostAll", "RolledDieOnce", "TokenCreatedOnce"):
            key = (id(t), src.id, self.ver_action)
            if key in self._once:
                return
            self._once.add(key)
        chain = t.get("exec") or []
        if not chain:
            if t.get("Execute"):
                self.flag(src.name, f"trigger body {t.get('Execute')}")
            return
        item = {"chain": chain, "src": src, "me": src.controller, "svars": svars, "trig": dict(data),
                "t": t, "remembered": ctx.get("remembered"), "desc": t.get("Mode")}
        if t.get("Static") == "True":
            self.run_chain(chain, self._ctx_of(item))
        else:
            self.pending.append(item)

    def _trigger_matches(self, t: dict, src: Obj, data: dict, ctx: dict) -> bool:
        m = data["Mode"]
        me = ctx["me"]
        vc = t.get("ValidCard")
        card = data.get("Card")
        if m == "ChangesZone":
            if t.get("Origin") and t["Origin"] != "Any" and data.get("Origin") not in t["Origin"].split(","):
                return False
            if t.get("Destination") and t["Destination"] != "Any" and data.get("Destination") not in t["Destination"].split(","):
                return False
            if t.get("ExcludedDestinations") and data.get("Destination") in t["ExcludedDestinations"].split(","):
                return False
            if vc or t.get("ValidCards"):
                cc = card.lki if (card is not None and card.lki is not None and data.get("Origin") == "Battlefield") else None
                if not self.match(card, vc or t.get("ValidCards"), ctx, cc):
                    return False
        elif m == "Phase":
            ph = t.get("Phase", "")
            if self.phase not in ph.split(","):
                return False
            vp = t.get("ValidPlayer")
            if vp and not self.match(self.active, vp, ctx):
                return False
        elif m in ("SpellCast", "SpellCastOrCopy", "AbilityCast"):
            if vc and not self.match(card, vc, ctx):
                return False
            vap = t.get("ValidActivatingPlayer")
            if vap and not self.match(data.get("Activator"), vap, ctx):
                return False
            if t.get("ValidSA"):
                sa = t["ValidSA"]
                if "Spell" in sa and data.get("ability"):
                    return False
                mm = re.search(r"cmc(GE|LE|EQ)(\d+)", sa)
                if mm and not _cmp(self._base_cached(card).cmc, mm.group(1), int(mm.group(2))):
                    return False
            if t.get("ActivatorThisTurnCast"):
                n = self.spells_cast_turn
                if not compare(n, t["ActivatorThisTurnCast"], self, ctx):
                    return False
        elif m in ("Attacks",):
            if vc and not self.match(data.get("Attacker"), vc, ctx):
                return False
            if t.get("Alone") == "True" and self.attackers_declared != 1:
                return False
        elif m in ("AttackersDeclared", "AttackersDeclaredOneTarget"):
            ap = t.get("AttackingPlayer")
            if ap and not self.match(me, ap, ctx):
                return False
        elif m in ("DamageDone", "DamageDoneOnce"):
            vs = t.get("ValidSource")
            if vs and not self.match(data.get("Source"), vs, ctx):
                return False
            vt = t.get("ValidTarget")
            if vt and not self.match(data.get("Target"), vt, ctx):
                return False
            if t.get("CombatDamage") == "True" and not data.get("combat"):
                return False
            if t.get("CombatDamage") == "False" and data.get("combat"):
                return False
        elif m == "Drawn":
            if vc and not self.match(card, vc, ctx):
                return False
            if t.get("Number") and str(data.get("Number")) != t["Number"]:
                return False
        elif m in ("LifeGained", "LifeLost", "LifeLostAll"):
            vp = t.get("ValidPlayer")
            if vp and not self.match(data.get("Player"), vp, ctx):
                return False
        elif m in ("TurnFaceUp", "Scry", "Surveil", "ClassLevelGained", "Exiled", "RolledDie", "FlippedCoin"):
            if vc and card is not None and not self.match(card, vc, ctx):
                return False
        elif m in ("Sacrificed", "Discarded", "TapsForMana", "Taps", "Untaps", "TokenCreated", "TokenCreatedOnce", "Cycled", "LandPlayed",
                   "CounterAdded", "CounterAddedOnce", "Exploited", "SearchedLibrary", "Transformed", "Milled"):
            if vc and card is not None and not self.match(card, vc, ctx):
                return False
            if m.startswith("CounterAdded") and t.get("CounterType") and t["CounterType"] != data.get("CounterType"):
                return False
            if m == "SearchedLibrary" and t.get("ValidPlayer") and not self.match(me, t["ValidPlayer"], ctx):
                return False
        elif m == "Always":
            pass
        else:
            return False
        if not self.check_conditions(t, ctx, ""):
            return False
        if t.get("PlayerTurn") == "True" and self.active is not me:
            return False
        if t.get("OpponentTurn") == "True" and self.active is me:
            return False
        lim = t.get("ActivationLimit")
        if lim:
            key = ("trig", id(t))
            if src.activations.get(key, 0) >= int(lim):
                return False
            src.activations[key] = src.activations.get(key, 0) + 1
        return True

    def _ctx_of(self, item: dict) -> dict:
        c = {"src": item["src"], "me": item["me"], "svars": item["svars"], "trig": item.get("trig") or {},
             "remembered": item.get("remembered"), "x": item.get("x", 0)}
        for k in ("sac_cost", "discarded", "ExiledCost", "TappedCost"):
            if k in item:
                c[k] = item[k]
        return c

    # ------------------------------------------------------------------ the stack
    def flush_triggers(self):
        """Put waiting triggers on the stack, then resolve everything: opponents always pass priority."""
        guard = 0
        import time as _t
        while (self.pending or self.stack) and not self.won and guard < 3000:
            guard += 1
            if guard % 100 == 0 and getattr(self, "deadline", None) and _t.time() > self.deadline:
                break
            while self.pending:
                it = self.pending.pop(0)
                t = it.get("t") or {}
                if t.get("OptionalDecider") and self.ai and not self.ai.want_trigger(self, it):
                    continue
                self.stack.append({"kind": "ability", "item": it})
            if self.stack:
                self.resolve_top()
            self.sba()
        if guard >= 3000:
            self.flag("(loop)", "stack did not settle")
            self.stack.clear()
            self.pending.clear()

    def resolve_top(self):
        s = self.stack.pop()
        self.ver_action += 1
        if len(self._once) > 64:
            self._once = set()                  # "once per batch" keys only matter for the current action
        if s["kind"] == "ability":
            it = s["item"]
            if it.get("py"):
                it["py"]()
                self.bump()
                return
            ctx = self._ctx_of(it)
            ctx["targets"] = it.get("targets")
            self.run_chain(it["chain"], ctx)
            if it.get("after"):
                it["after"]()
        elif s["kind"] == "spell":
            self._resolve_spell(s)
        self.bump()

    def _resolve_spell(self, s: dict):
        o: Obj = s["obj"]
        c = self.ch(o)
        ctx = s["ctx"]
        if c.types & {"artifact", "creature", "enchantment", "land", "planeswalker", "battle"} and not s.get("adventure"):
            self._remove_from_stack(o)
            o.zone = "Stack"
            if "aura" in c.subtypes:
                tg = (ctx.get("targets") or [None])[0]
                if tg is None or (isinstance(tg, Obj) and tg.zone != "Battlefield"):
                    self.move(o, "Graveyard")
                    return
            new = self.move(o, "Battlefield", ctx)
            if new is not None and "aura" in c.subtypes:
                tg = (ctx.get("targets") or [None])[0]
                if isinstance(tg, Obj):
                    new.attached = tg.id
            if new is not None and s.get("dash"):
                new.temp = "hand"
                new.dashed = True
            if new is not None and s.get("warp"):
                new.temp = "exile_warp"
                new.warped = True
            return
        if s.get("copy"):
            self.run_chain(s["chain"], ctx)
            self._remove_from_stack(o)
            return
        self.run_chain(s["chain"], ctx)
        self._remove_from_stack(o)
        if o.zone == "Stack":
            if s.get("adventure"):
                o.zone = "Stack"
                self.move(o, "Exile", quiet=True)
                o.chosen["adventure"] = True
            elif o.flashback or o.escaped or s.get("exile_after"):
                self.move(o, "Exile")
            elif o.chosen.get("buyback"):
                o.chosen.pop("buyback")
                self.move(o, "Hand")
            elif any(k == "Rebound" for k in c.keywords) and o.cast_from == "Hand":
                self.move(o, "Exile")
                self.delayed.append({"t": {"Mode": "Phase", "Phase": "Upkeep", "ValidPlayer": "You"}, "src": o, "me": o.controller,
                                     "svars": c.svars, "chain": [{"_api": "Play", "Defined": "Self", "WithoutManaCost": "True",
                                                                  "Optional": "True"}]})
            else:
                self.move(o, "Graveyard")

    def _remove_from_stack(self, o):
        self.stack[:] = [x for x in self.stack if x.get("obj") is not o]

    def run_chain(self, chain: list[dict], ctx: dict):
        from .effects import run_ability
        run_ability(self, chain, ctx)

    # ------------------------------------------------------------------ state-based actions (rule 704)
    def sba(self):
        changed = True
        n = 0
        while changed and n < 50:
            n += 1
            changed = False
            for p in self.players:
                if p.lost:
                    continue
                if p.me and self._cant_lose():
                    continue
                if p.life <= 0 or p.poison >= 10 or any(v >= 21 for v in p.cmd_damage.values()) or (p.me and p.drew_from_empty):
                    p.lost = True
                    changed = True
                    if p.me:
                        self.lost = True
            if not self.won and self.opps and all(p.lost for p in self.opps):
                self.win("all opponents lost")
                return
            if self.lost:
                return
            for o in list(self.battlefield):
                c = self.ch(o)
                if "creature" in c.types and c.toughness is not None:
                    if c.toughness <= 0:
                        self.move(o, "Graveyard", cause="sba")
                        changed = True
                        continue
                    if (o.damage >= c.toughness and o.damage > 0 or o.deathtouched and o.damage > 0) and not kw_has(c, "Indestructible"):
                        self.move(o, "Graveyard", cause="sba")
                        changed = True
                        continue
                if "planeswalker" in c.types and o.counters.get("LOYALTY", 0) <= 0:
                    self.move(o, "Graveyard", cause="sba")
                    changed = True
                    continue
                if "aura" in c.subtypes and (o.attached is None or not any(x.id == o.attached for x in self.battlefield)):
                    self.move(o, "Graveyard", cause="sba")
                    changed = True
                    continue
                if o.attached is not None and "equipment" in c.subtypes and not any(
                        x.id == o.attached and "creature" in self.ch(x).types for x in self.battlefield):
                    o.attached = None
                    self.bump()
                if "saga" in c.subtypes and not self.stack and not self.pending:
                    chapters = [k for k in c.keywords if k.startswith("Chapter:")]
                    final = int(chapters[0].split(":")[1]) if chapters else 3
                    if o.counters.get("LORE", 0) >= final:
                        self.move(o, "Graveyard", cause="sba")
                        changed = True
                        continue
            # legend rule
            seen = {}
            for o in list(self.battlefield):
                c = self.ch(o)
                if "legendary" in c.supertypes and o.controller is self.me and not any("IgnoreLegendRule" == st.get("Mode") for x in self.battlefield for st in self.ch(x).statics):
                    if c.name in seen:
                        keep = seen[c.name]
                        drop = o if (self.ai.legend_keep(self, keep, o) if self.ai else True) else keep
                        seen[c.name] = keep if drop is o else o
                        self.move(drop, "Graveyard", cause="legend rule")
                        changed = True
                    else:
                        seen[c.name] = o
            if changed:
                self.bump()

    def _cant_lose(self) -> bool:
        """Platinum Angel and friends: 'You can't lose the game.'"""
        for o in self.battlefield:
            if o.controller is self.me:
                for r in self.ch(o).replacements:
                    if r.get("Event") == "GameLoss" and r.get("Layer") == "CantHappen" and "You" in r.get("ValidPlayer", "You"):
                        return True
        return False

    def static_mode(self, mode: str, me=None):
        for o in self.battlefield:
            if me is None or o.controller is me:
                for st in self.ch(o).statics:
                    if st.get("Mode") == mode:
                        yield o, st

    # ------------------------------------------------------------------ mana
    def add_mana(self, sym: str, n: int = 1, restrict=None, src=None):
        for _ in range(n):
            self.pool.append((sym, restrict, src.id if src else None))
        self.bump()

    def empty_pool(self):
        if self.pool and any(r.get("Event") == "LoseMana" for o in self.battlefield if o.controller is self.me
                             for r in self.ch(o).replacements):
            return                                          # Omnath, Kruphix, Upwelling: mana doesn't empty
        if self.pool and not any(st.get("Mode") == "UnspentMana" for o in self.battlefield for st in self.ch(o).statics):
            self.pool = []


# ============================================================================ helpers
LAND_TYPES = {"plains", "island", "swamp", "mountain", "forest", "desert", "gate", "locus", "urza's", "mine", "tower",
              "power-plant", "lair", "sphere", "cave", "town", "planet"}


def _vanilla(name: str) -> CardDef:
    face = {"name": name, "types": "Card", "mana_cost": "", "pt": None, "keywords": [], "abilities": [], "triggers": [],
            "statics": [], "replacements": [], "svars": {}, "oracle": ""}
    return CardDef(face)


def _cond_kicked(g, ctx):
    src = ctx.get("host") or ctx.get("src")
    return bool(src and src.kicked)


_CONDS = {
    "Threshold": lambda g, ctx: len(ctx["me"].graveyard) >= 7,
    "Delirium": lambda g, ctx: len({t for o in ctx["me"].graveyard for t in g._base_cached(o).types}) >= 4,
    "Metalcraft": lambda g, ctx: sum(1 for o in g.battlefield if o.controller is ctx["me"] and "artifact" in g.ch(o).types) >= 3,
    "Hellbent": lambda g, ctx: not ctx["me"].hand,
    "Kicked": _cond_kicked,
    "wasCastFromExile": lambda g, ctx: bool(ctx.get("src") and ctx["src"].cast_from == "Exile"),
    "wasCastFromHand": lambda g, ctx: bool(ctx.get("src") and ctx["src"].cast_from == "Hand"),
    "UrzaLands": lambda g, ctx: len({s for o in g.battlefield if o.controller is ctx["me"] for s in g.ch(o).subtypes
                                     if s in ("mine", "power-plant", "tower")}) >= 3,
    "PromisedGift": lambda g, ctx: bool(ctx.get("src") and ctx["src"].chosen.get("gift")),
    "OptionalGenericCostPaid": lambda g, ctx: False,
    "Raid": lambda g, ctx: g.attackers_declared > 0,
    "Morbid": lambda g, ctx: g.died_turn,
    "Revolt": lambda g, ctx: False,
    "Ferocious": lambda g, ctx: any((g.ch(o).power or 0) >= 4 for o in g.battlefield if o.controller is ctx["me"] and "creature" in g.ch(o).types),
    "Domain": lambda g, ctx: True,
    "Bargain": lambda g, ctx: bool(ctx.get("src") and ctx["src"].chosen.get("bargain")),
    "Adamant": lambda g, ctx: False,
    "Coven": lambda g, ctx: len({g.ch(o).power for o in g.battlefield if o.controller is ctx["me"] and "creature" in g.ch(o).types}) >= 3,
    "Descended": lambda g, ctx: False,
    "Celebration": lambda g, ctx: sum(1 for o in g.entered_log if o.controller is ctx["me"] and "land" not in g.ch(o).types) >= 2,
    "Blessing": lambda g, ctx: sum(1 for o in g.battlefield if o.controller is ctx["me"]) >= 10,
    "wasCastFromGraveyard": lambda g, ctx: bool(ctx.get("src") and ctx["src"].cast_from == "Graveyard"),
    "Landfall": lambda g, ctx: any("land" in g._base_cached(o).types for o in g.entered_log if o.controller is ctx["me"]),
}


def _split_alts(spec: str) -> list[str]:
    # commas split alternatives, except inside 'namedX, the Y'
    if "named" not in spec:
        return spec.split(",")
    out, cur = [], ""
    for part in spec.split(","):
        if cur and cur.rsplit(".", 1)[-1].startswith("named") and part.startswith(" "):
            cur += "," + part
        else:
            if cur:
                out.append(cur)
            cur = part
    if cur:
        out.append(cur)
    return out


def _split_props(props: str) -> list[str]:
    if not props:
        return []
    if "named" in props:
        parts = props.split("+")
        out, cur = [], None
        for p in parts:
            if cur is not None and cur.startswith("named") and p[:1] == " ":
                cur += "+" + p
                continue
            if cur is not None:
                out.append(cur)
            cur = p
        if cur is not None:
            out.append(cur)
        return out
    return props.split("+")


def _cmp(a, op, b) -> bool:
    return {"LT": a < b, "LE": a <= b, "EQ": a == b, "NE": a != b, "GE": a >= b, "GT": a > b}[op]


def compare(v, spec: str, game: Game, ctx: dict) -> bool:
    m = re.fullmatch(r"(LT|LE|EQ|NE|GE|GT)(.+)", spec or "GE1")
    if not m:
        return True
    return _cmp(v, m.group(1), game.amount(m.group(2), ctx))


def _has_layer(p: dict, layer, e: dict) -> bool:
    if e.get("pump"):
        return True
    if layer == 4:
        return bool(p.get("AddType") or p.get("RemoveType") or p.get("RemoveCardTypes") or p.get("AddAllCreatureTypes")
                    or p.get("RemoveSubTypes") or p.get("RemoveCreatureTypes") or p.get("RemoveLandTypes"))
    if layer == 5:
        return bool(p.get("SetColor") or p.get("AddColor"))
    if layer == 6:
        return bool(p.get("AddKeyword") or p.get("RemoveKeyword") or p.get("RemoveAllAbilities") or p.get("AddAbility")
                    or p.get("AddTrigger") or p.get("AddStaticAbility") or p.get("AddHiddenKeyword") or p.get("AddSVar")
                    or p.get("MayPlay"))
    if layer == 7.1:
        return bool(p.get("CharacteristicDefining"))
    if layer == 7.2:
        return bool((p.get("SetPower") or p.get("SetToughness")) and not p.get("CharacteristicDefining"))
    if layer == 7.3:
        return bool(p.get("AddPower") or p.get("AddToughness"))
    return False
