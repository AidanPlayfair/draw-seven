"""The goldfish player: mulligans, land drops, what to cast and activate, targets, attacks.

It plays to win as fast as it can against opponents who never interact. Card values come from the card's
script (what its abilities do), plus known combos passed in by the caller (Commander Spellbook or a profile)."""

from __future__ import annotations

import re

from .core import Obj, Player, kw_has
from . import actions as A

BASICS = {"plains": "W", "island": "U", "swamp": "B", "mountain": "R", "forest": "G"}


class GoldfishAI:
    def __init__(self, combos=None, keep_cards: set | None = None, max_actions: int = 160, search=True, priors=None):
        # a combo is a list of slots, each a set of cards that can fill it (or a plain list of card names)
        self.combos = []
        for c in combos or []:
            if not c:
                continue
            slots = [set(x) if isinstance(x, (set, list, tuple)) else {x} for x in c]
            self.combos.append(slots)
        self.key = set(keep_cards or ())
        self.max_actions = max_actions
        self.search = search
        self._vcache = {}
        self._searched = set()
        self.priors = priors or {}          # card -> keep-or-cut model score (z-scored within the deck)

    def __deepcopy__(self, memo):
        return self

    # ------------------------------------------------------------------ values
    def value(self, g, o: Obj) -> float:
        """How much casting or having this card helps a goldfish win, from its script."""
        key = (o.name, g.turn <= 4)
        if key in self._vcache:
            return self._vcache[key] + self._combo_bonus(g, o) + (self._tutor_bonus(g, o) if o.zone != "Battlefield" else 0)
        c = g._base_cached(o)
        early = g.turn <= 4
        v = 0.0
        if "land" in c.types:
            v = 1.0
        if "creature" in c.types:
            v += 1.0 + 1.2 * (c.power or 0) + 0.2 * (c.toughness or 0)
            if kw_has(c, "Haste"):
                v += 0.6 * (c.power or 0)
            if kw_has(c, "Double Strike"):
                v += c.power or 0
            if kw_has(c, "Infect"):
                v += 1.5 * (c.power or 0)
            if kw_has(c, "Defender"):
                v -= 1.2 * (c.power or 0)
        if "planeswalker" in c.types:
            v += 3.0
        chains = [ch for ch in c.abilities] + [t.get("exec") or [] for t in c.triggers]
        for ch in chains:
            for p in ch:
                v += self._ability_value(g, p, c, early, o)
        for st in c.statics:
            if st.get("Mode") == "Continuous":
                aff = st.get("Affected", "")
                if "YouCtrl" in aff and ("Creature" in aff or aff.split(".")[0] not in ("Land", "Artifact", "Enchantment")):
                    if st.get("AddPower"):
                        v += 2.0
                    if "Haste" in (st.get("AddKeyword") or ""):
                        v += 1.5
                    if "Double Strike" in (st.get("AddKeyword") or ""):
                        v += 3.0
            elif st.get("Mode") == "ReduceCost":
                v += 1.5 if early else 0.5
            elif st.get("Mode") == "Panharmonicon":
                v += 1.5
        for r in c.replacements:
            ev = r.get("Event")
            if ev in ("CreateToken", "AddCounter"):
                v += 2.0
            elif ev == "DamageDone" and "Opponent" in (r.get("ValidTarget") or ""):
                v += 3.0
        for k in c.keywords:
            if k in ("Storm", "Cascade"):
                v += 2.0
        if "instant" in c.types or "sorcery" in c.types:
            v -= 0.3
        v += 0.8 * self.priors.get(o.name, 0.0)
        self._vcache[key] = v
        return v + self._combo_bonus(g, o) + (self._tutor_bonus(g, o) if o.zone != "Battlefield" else 0)

    def _ability_value(self, g, p, c, early, o) -> float:
        api = p.get("_api")
        sv = c.svars
        ctx = {"src": o, "me": g.me, "svars": sv, "x": 0}

        def amt(k, d="1"):
            try:
                return max(0, g.amount(p.get(k, d), ctx))
            except Exception:                          # noqa: BLE001
                return 1
        if api in ("Mana",):
            n = len(p.get("Produced", "C").split()) if not p.get("Produced", "").startswith("Combo") else 1
            n = max(n, amt("Amount"))
            if p.get("_kind") == "SP":
                return 0.4 * n
            cost = A.Cost(p.get("Cost", ""))
            if any(k == "Sac" for k, *_ in cost.parts):
                return 0.6
            return (3.0 if early else 0.8) * n if "land" not in c.types else 0
        if api == "ChangeZone":
            o_, d_ = p.get("Origin", ""), p.get("Destination", "")
            ct = p.get("ChangeType", "")
            if "Library" in o_ and d_ == "Battlefield" and "Land" in ct:
                return (3.0 if early else 1.0) * max(1, amt("ChangeNum"))
            if "Library" in o_ and d_ in ("Hand", "Library"):
                return 2.5 if "Land" not in ct else 1.2
            if "Library" in o_ and d_ == "Battlefield":
                return 4.0
            if o_ == "Graveyard" and d_ in ("Battlefield",):
                return 3.0 if any("creature" in g._base_cached(x).types for x in g.me.graveyard) else 0.2
            if o_ == "Hand" and d_ == "Battlefield":
                return 3.0
            if o_ == "Battlefield" and p.get("ValidTgts"):
                return 0.0
            return 0.3
        if api == "Draw":
            return 1.2 * amt("NumCards")
        if api in ("Dig",):
            return 1.0
        if api == "Token":
            n = amt("TokenAmount")
            n = n if n else 2
            from .carddata import token_def
            td = token_def((p.get("TokenScript") or "").split(",")[0])
            pw = (td.power or 0) if td else 0
            if td and "creature" not in td.types:
                return 0.5 * n
            return n * (1.0 + 0.8 * pw)
        if api in ("DealDamage",):
            if "Player" in (p.get("ValidTgts") or "") or "Any" in (p.get("ValidTgts") or "") or "Opponent" in (p.get("Defined") or ""):
                return 0.8 * amt("NumDmg")
            return 0
        if api == "LoseLife" and "Opponent" in (p.get("Defined") or ""):
            return 0.8 * amt("LifeAmount") * max(1, len(g.alive_opps()))
        if api == "PumpAll":
            return 1.0 + 0.6 * amt("NumAtt", "0") * max(1, sum(1 for x in g.battlefield if "creature" in g.ch(x).types))
        if api in ("WinsGame",):
            return 30.0
        if api in ("AddPhase", "AddTurn"):
            return 4.0
        if api == "CopyPermanent":
            return 3.0
        if api == "PutCounter":
            return 0.6 * amt("CounterNum")
        if api in ("DestroyAll", "ChangeZoneAll") and p.get("Origin", "Battlefield") == "Battlefield":
            mine = sum(1 for x in g.battlefield if x.controller is g.me and g.match(x, p.get("ValidCards") or p.get("ChangeType") or "Card", ctx))
            return -2.0 * mine
        if api == "Play":
            return 2.0
        if api in ("UntapAll", "Untap"):
            return 0.5
        return 0.0

    def _tutor_bonus(self, g, o) -> float:
        """A tutor or dig that can find a combo piece we're missing is worth a lot more."""
        if not self.combos:
            return 0.0
        miss = self._missing_pieces(g)
        if not miss:
            return 0.0
        lib = [x for x in g.me.library if x.name in miss]
        if not lib:
            return 0.0
        c = g._base_cached(o)
        ctx = {"src": o, "me": g.me, "svars": c.svars, "x": 20}
        best = 0.0
        for ch in c.abilities + [t.get("exec") or [] for t in c.triggers]:
            for p in ch:
                api = p.get("_api")
                if api == "ChangeZone" and "Library" in (p.get("Origin") or "") and p.get("Destination") in ("Hand", "Battlefield", "Library"):
                    ct = p.get("ChangeType") or "Card"
                    if any(g.match(x, ct.replace("cmcLEX", "cmcLE20").replace("cmcEQX", "cmcLE20"), ctx, g._base_cached(x)) for x in lib):
                        best = max(best, 15.0)
                elif api in ("Dig", "DigUntil"):
                    cv = p.get("ChangeValid") or p.get("Valid") or "Card"
                    if any(g.match(x, cv, ctx, g._base_cached(x)) for x in lib):
                        best = max(best, 6.0)
        return best

    def _have(self, g):
        return {x.name for x in g.battlefield if x.controller is g.me} | {x.name for x in g.me.hand} | \
            {x.name for x in g.me.command}

    def _combo_bonus(self, g, o) -> float:
        if not self.combos:
            return 0.0
        have = self._have(g)
        best = 0.0
        for cb in self.combos:
            if not any(o.name in sl for sl in cb):
                continue
            missing = sum(1 for sl in cb if not (sl & (have | {o.name})))
            if missing == 0:
                best = max(best, 40.0)
            elif missing == 1:
                best = max(best, 6.0)
            else:
                best = max(best, 1.0)
        return best

    def assembled(self, g):
        """Combos whose every piece is on the battlefield, in hand or in the command zone."""
        have = self._have(g)
        out = []
        for cb in self.combos:
            if all(sl & have for sl in cb):
                out.append(set().union(*[sl & have for sl in cb]))
        return out

    # ------------------------------------------------------------------ mulligans
    def keep(self, g, hand: list[Obj], mulls: int) -> bool:
        lands = sum(1 for o in hand if "land" in g._base_cached(o).types)
        n = len(hand)
        if mulls >= 2:
            return True
        cheap = sum(1 for o in hand if "land" not in g._base_cached(o).types and g._base_cached(o).cmc <= 3)
        if n - mulls >= 7:
            return 2 <= lands <= 5 and cheap >= 1
        return 1 <= lands <= 5

    def bottom(self, g, hand: list[Obj], k: int) -> list[Obj]:
        lands = [o for o in hand if "land" in g._base_cached(o).types]
        spells = sorted([o for o in hand if o not in lands], key=lambda o: -g._base_cached(o).cmc)
        out = []
        while len(out) < k:
            if len(lands) > 3:
                out.append(lands.pop())
            elif spells:
                out.append(spells.pop(0))
            elif lands:
                out.append(lands.pop())
        return out

    # ------------------------------------------------------------------ main phase
    def try_combos(self, g):
        if not self.search or not self.combos:
            return False
        from .combo import run_line
        for pieces in self.assembled(g):
            on_bf = frozenset(o.name for o in g.battlefield if o.name in pieces)
            key = (g.turn, frozenset(pieces), on_bf, len(g.pool) > 0)
            if key in self._searched:
                continue
            # every piece must already be out, or castable now
            ok = True
            for n in pieces - on_bf:
                cands = [o for o in list(g.me.hand) + list(g.me.command) if o.name == n]
                if not any(A.can_cast(g, o, h, x=self.choose_x(g, o, h)) is not None for o in cands for h in A.castable_zones(g, g.me, o)):
                    ok = False
                    break
            if not ok:
                continue
            self._searched.add(key)
            if run_line(g, pieces):
                return True
        return False

    def main_phase(self, g, name):
        me = g.me
        acts = 0
        tried = set()
        import time as _t
        while acts < self.max_actions and not g.won and not g.lost:
            acts += 1
            if getattr(g, "deadline", None) and _t.time() > g.deadline:
                break
            if self.try_combos(g):
                continue
            if g.lands_played < g.land_drops:
                land = self.pick_land(g)
                if land is not None:
                    A.play_land(g, land)
                    g.flush_triggers()
                    g.sba()
                    continue
            best = None
            for o in list(me.hand) + list(me.command) + list(me.graveyard) + list(me.exile) + me.library[:1]:
                if o.zone == "Library" and not g.ch(o).may_play:
                    continue
                hows = A.castable_zones(g, me, o)
                for how in hows:
                    x = self.choose_x(g, o, how)
                    if x == 0 and self._has_x(g, o):
                        continue
                    if A.can_cast(g, o, how, x=x) is None:
                        continue
                    v = self.value(g, o)
                    c = g._base_cached(o)
                    if ("instant" in c.types or "sorcery" in c.types) and v < 0.5 and not self._worth_spell(g, o):
                        continue
                    if how in ("warp",) and "creature" not in c.types:
                        v -= 0.2
                    if how == "warp":
                        # later on, warp only when the full cost can't be paid (Tannuk: every fatty for 3)
                        v += 0.3 if g.turn <= 3 else (-0.5 if A.can_cast(g, o, "hand", x=x) is not None else -0.1)
                    if how == "alt0":
                        v += 0.4                            # free (Dragon's Smile, Warped Space, Monolith)
                    if v > 0.2 and (best is None or v > best[0]):
                        best = (v, "cast", o, how)
            for (o, ch, cost, key) in A.activatable(g, me):
                k2 = (o.id, key)
                if tried and k2 in tried and self._used(o, key) > 25:
                    continue
                v = self.ability_value(g, o, ch, cost)
                if v <= 0.2:
                    continue
                if best is not None and v <= best[0]:
                    continue
                x = self.choose_ab_x(g, o, ch, cost, key)
                if not A.can_activate(g, me, o, ch, cost, key, x):
                    continue
                best = (v, "act", o, (ch, cost, key, x))
            if best is None:
                break
            _, kind, o, arg = best
            if kind == "cast":
                ok = A.cast(g, o, arg, x=self.choose_x(g, o, arg))
            else:
                ch, cost, key, x = arg
                ok = A.activate(g, me, o, ch, cost, key, x)
                tried.add((o.id, key))
            if not ok:
                break
            g.flush_triggers()
            g.sba()

    def _used(self, o, key):
        return o.activations.get(key, 0)

    def _worth_spell(self, g, o) -> bool:
        c = g._base_cached(o)
        for ch in c.abilities:
            for p in ch:
                if p.get("_api") in ("Draw", "Token", "ChangeZone", "Mana", "PumpAll", "AddPhase", "WinsGame", "Dig", "Play"):
                    return True
        return False

    def ability_value(self, g, o, ch, cost) -> float:
        me = g.me
        c = g.ch(o) if o.zone == "Battlefield" else g._base_cached(o)
        p = ch[0]
        if p.get("_equip"):
            best = max((g.ch(x).power or 0) for x in g.battlefield if x.controller is me and "creature" in g.ch(x).types) if any(
                "creature" in g.ch(x).types and x.controller is me for x in g.battlefield) else 0
            eq_pow = 0
            for st in c.statics:
                eq_pow += g.amount(st.get("AddPower", "0"), {"src": o, "me": me, "svars": c.svars}) if st.get("AddPower") else 0
                if "Double Strike" in (st.get("AddKeyword") or "") or "Haste" in (st.get("AddKeyword") or ""):
                    eq_pow += 2
            if o.attached is not None:
                return 0
            return 1.0 + eq_pow if g.phase == "Main1" and best > 0 else 0.1
        if p.get("_crew"):
            return 0.0
        if p.get("_cycle"):
            return 0.3 if len(me.hand) < 3 or "land" in c.types and sum(1 for x in g.battlefield if x.controller is me and "land" in g.ch(x).types) > 5 else 0.0
        v = 0.0
        for q in ch:
            v += self._ability_value(g, q, c, g.turn <= 4, o)
            if q.get("_api") == "Pump" and g.phase == "Main1":
                v += 0.3 * g.amount(q.get("NumAtt", "0"), {"src": o, "me": me, "svars": c.svars})
        for kind, n, spec, bits in cost.parts:
            if kind == "Sac":
                if spec.startswith("CARDNAME") or spec == "Self":
                    v -= 0.5 * max(0.5, self.value(g, o)) if "land" not in c.types else 0.2
                else:
                    v -= 1.5
            elif kind == "PayLife":
                v -= 0.2 * (int(n) if n.isdigit() else 2)
            elif kind == "Discard":
                v -= 1.0
            elif kind == "SubCounter" and (bits[1] if len(bits) > 1 else "") == "LOYALTY":
                v += 0.5
            elif kind == "AddCounter" and (bits[1] if len(bits) > 1 else "") == "M1M1" and "creature" in c.types:
                k = int(n) if n.isdigit() else 1
                k = g._replace_counter(o, "M1M1", k)
                if (c.toughness or 0) - k <= 0:
                    v -= 10
                else:
                    v -= 0.7 * k
        for q in ch:
            if q.get("_api") == "Untap" and q.get("Defined", "Self") == "Self" and not o.tapped:
                v -= 0.5
        if cost.tap and "creature" in c.types and o.zone == "Battlefield" and g.phase == "Main1" and (c.power or 0) >= 2 and not o.sick:
            v -= 0.4 * (c.power or 0)
        if p.get("Planeswalker") == "True":
            v += 1.0
        return v

    def choose_ab_x(self, g, o, ch, cost, key):
        if "X" not in cost.mana:
            return 0
        lo, hi = 0, A.available_mana(g, g.me)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if A.can_activate(g, g.me, o, ch, cost, key, mid):
                lo = mid
            else:
                hi = mid - 1
        return lo

    def _has_x(self, g, o) -> bool:
        c = g._base_cached(o)
        chain = A.spell_chain(g, o)
        return "X" in c.mana_cost or bool(chain and "X" in (chain[0].get("Cost") or ""))

    def choose_x(self, g, o, how):
        c = g._base_cached(o)
        chain = A.spell_chain(g, o)
        has_x = "X" in c.mana_cost or (chain and "X" in (chain[0].get("Cost") or ""))
        if not has_x:
            return 0
        me = g.me
        total = A.available_mana(g, me)

        def ok(x):
            cost = A.total_cost(g, me, o, how if how != "free" else "hand", x=x)
            return cost is not None and A.plan_payment(g, me, cost.mana, o) is not None
        lo, hi = 0, total
        while lo < hi:                                   # the biggest X that can be paid
            mid = (lo + hi + 1) // 2
            if ok(mid):
                lo = mid
            else:
                hi = mid - 1
        return lo

    def want_kick(self, g, o, how, x):
        return True

    def pick_land(self, g):
        me = g.me
        lands = [o for o in me.hand if "land" in g._base_cached(o).types or
                 (len(o.cd.faces) > 1 and o.cd.alternate == "Modal" and "land" in o.cd.faces[1]["types"].lower()
                  and sum(1 for x in me.hand if "land" in g._base_cached(x).types) == 0)]
        if not lands:
            return None
        have = set()
        for x in g.battlefield:
            if x.controller is me:
                for ch in g.ch(x).abilities:
                    if ch and ch[0].get("_api") == "Mana":
                        for u in A.produced_units(g, ch[0], {"src": x, "me": me, "svars": g.ch(x).svars}):
                            have |= set(u)
        need = set()
        for o in me.hand:
            for s in g._base_cached(o).mana_cost:
                need |= {ch for ch in s if ch in "WUBRG"}

        def score(o):
            c = g._base_cached(o)
            s = 0.0
            cols = set()
            for ch in c.abilities:
                if ch and ch[0].get("_api") == "Mana":
                    for u in A.produced_units(g, ch[0], {"src": o, "me": me, "svars": c.svars}):
                        cols |= set(u)
            s += 2 * len((need - have) & cols) + 0.3 * len(cols & need)
            taps = any(r.get("Event") == "Moved" and any(x.get("_api") == "Tap" and not x.get("UnlessCost") and not x.get("ConditionPresent")
                                                         for x in r.get("exec") or []) for r in c.replacements)
            if taps:
                s += 0.5 if g.turn == 1 or not self._castable_after(g) else -1.0
            if any(ch and ch[0].get("_api") == "ChangeZone" for ch in c.abilities):
                s += 0.8
            if "basic" not in c.supertypes:
                s += 0.2
            return s
        return max(lands, key=score)

    def _castable_after(self, g) -> bool:
        return True

    # ------------------------------------------------------------------ choices
    def want_trigger(self, g, it):
        return True

    def want_optional(self, g, p, ctx):
        api = p.get("_api")
        if api in ("Sacrifice", "Discard", "LoseLife") and p.get("Defined", "You") in ("You",):
            return False
        return True

    def want_pay_unless(self, g, cost, ctx):
        # shock lands and the like: pay 2 life when something is worth casting; reflexive costs: pay if cheap
        me = g.me
        for kind, n, spec, bits in cost.parts:
            if kind == "PayLife":
                return me.life > 8
            if kind == "Sac" and not spec.startswith("CARDNAME"):
                return False
            if kind in ("ExileFromGrave",):
                return True
        return True

    def legend_keep(self, g, keep, new) -> bool:
        """True: put the new one into the graveyard."""
        return sum(keep.counters.values()) >= sum(new.counters.values())

    def choose_targets(self, g, p, cands, mn, mx, ctx, harmful):
        me = ctx["me"]
        if harmful:
            good = [c for c in cands if (isinstance(c, Player) and not c.me) or (isinstance(c, Obj) and c.controller is not me)]
            good.sort(key=lambda t: (t.life if isinstance(t, Player) else 0))
            if len(good) >= mn:
                k = max(mn, min(mx, len(good))) if mx else mn
                return good[:max(k, 1)] if good else good
            return None if not self.accept_self_target(g, p) else cands[:max(mn, 1)]
        own = [c for c in cands if (isinstance(c, Obj) and c.controller is me) or (isinstance(c, Player) and c.me)]
        rest = [c for c in cands if c not in own]
        api = p.get("_api")
        if api in ("ChangeZone",) and p.get("Origin") == "Graveyard":
            own.sort(key=lambda o: -self.value(g, o) if isinstance(o, Obj) else 0)
        else:
            own.sort(key=lambda o: -((g.ch(o).power or 0) + self.value(g, o) * 0.1 - (3 if o.sick and not kw_has(g.ch(o), "Haste") else 0)) if isinstance(o, Obj) else 0)
        order = own + rest
        k = max(mn, 1)
        return order[:k] if len(order) >= mn else None

    def accept_self_target(self, g, p):
        return False

    def choose_cards(self, g, pool, k, purpose="Hand", ctx=None, p=None, min_n=0):
        if k <= 0 or not pool:
            return []
        me = g.me
        if purpose == "ramp":
            have = set()
            for x in g.battlefield:
                if x.controller is me:
                    have |= {BASICS[s] for s in g.ch(x).subtypes if s in BASICS}
            need = set()
            for o in me.hand:
                for s in g._base_cached(o).mana_cost:
                    need |= {ch for ch in s if ch in "WUBRG"}
            ident = g.color_identity()
            pool = sorted(pool, key=lambda o: -(3 * len({BASICS[s] for s in g._base_cached(o).subtypes if s in BASICS} & (need - have))
                                                + len({BASICS[s] for s in g._base_cached(o).subtypes if s in BASICS} & ident)))
            out, seen = [], set()
            for o in pool:
                t = tuple(sorted(g._base_cached(o).subtypes))
                if t in seen and len(pool) > k:
                    continue
                seen.add(t)
                out.append(o)
                if len(out) == k:
                    break
            return out if len(out) == k else (out + [o for o in pool if o not in out])[:k]
        if purpose in ("Graveyard", "Exile") and ctx is not None and p is not None and p.get("Origin", "Library").startswith("Library") \
                and p.get("_api") == "ChangeZone":
            # Entomb/Buried Alive: the best thing to reanimate
            return sorted(pool, key=lambda o: -(g._base_cached(o).power or 0))[:k]
        if purpose in ("Graveyard", "Exile", "Library_bottom") or (purpose == "Library" and p is not None and
                                                                  p.get("Origin") == "Hand"):
            return sorted(pool, key=lambda o: self.value(g, o))[:k]
        if purpose == "Battlefield":
            miss = self._missing_pieces(g)
            return sorted(pool, key=lambda o: -(self.value(g, o) + (g._base_cached(o).power or 0) + (50 if o.name in miss else 0)))[:k]
        if purpose == "copy":
            return sorted(pool, key=lambda o: -(self.value(g, o)))[:k]
        # to hand (tutors, dig): combo pieces we're missing, then what we can cast soon
        missing = self._missing_pieces(g)
        mana = A.available_mana(g, me) + 1
        lands = sum(1 for x in g.battlefield if x.controller is me and "land" in g.ch(x).types) + \
            sum(1 for x in me.hand if "land" in g._base_cached(x).types)

        def score(o):
            c = g._base_cached(o)
            s = self.value(g, o)
            if o.name in missing:
                s += 50
            if "land" in c.types:
                s = 4.0 if lands < 4 else 0.5
            elif c.cmc > mana + 2:
                s -= 2
            return s
        return sorted(pool, key=lambda o: -score(o))[:k]

    def _missing_pieces(self, g) -> set:
        have = self._have(g)
        best, out = 99, set()
        for cb in self.combos:
            miss = [sl for sl in cb if not (sl & have)]
            m = len(miss)
            if 0 < m < best:
                best, out = m, set().union(*miss)
            elif m == best and m:
                out |= set().union(*miss)
        return out

    def choose_discard(self, g, pool, n):
        me = g.me
        lands_in_play = sum(1 for x in g.battlefield if x.controller is me and "land" in g.ch(x).types)

        def keep_score(o):
            c = g._base_cached(o)
            if "land" in c.types:
                return 0.5 if lands_in_play >= 5 else 5.0
            return self.value(g, o) - 0.3 * max(0, c.cmc - lands_in_play - 2)
        return sorted(pool, key=keep_score)[:n]

    def choose_sacrifice(self, g, pool, n, ctx):
        src = ctx.get("src") if ctx else None
        pool = [o for o in pool if o is not src] + ([src] if src in pool else [])
        return sorted(pool, key=lambda o: (not o.token, self.value(g, o)))[:n]

    def choose_exile_cost(self, g, pool, k):
        return sorted(pool, key=lambda o: self.value(g, o))[:k]

    def scry(self, g, top):
        me = g.me
        lands = sum(1 for x in g.battlefield if x.controller is me and "land" in g.ch(x).types) + \
            sum(1 for x in me.hand if "land" in g._base_cached(x).types)
        keep, away = [], []
        missing = self._missing_pieces(g)
        for o in top:
            c = g._base_cached(o)
            if o.name in missing:
                keep.append(o)
            elif "land" in c.types:
                (keep if lands < 5 else away).append(o)
                lands += 1
            elif c.cmc <= lands + 2:
                keep.append(o)
            else:
                away.append(o)
        return keep, away

    def choose_modes(self, g, opts, k, ctx):
        from .effects import choose_targets as ct

        def mv(opt):
            n, ch = opt
            p = ch[0]
            if (p.get("ValidTgts") or p.get("TargetType")) and A._targets_exist(g, p, ctx) is False:
                return -9
            c = g._base_cached(ctx["src"])
            return sum(self._ability_value(g, q, c, g.turn <= 4, ctx["src"]) for q in ch) + 0.01
        ranked = sorted(opts, key=lambda o: -mv(o))
        return [o for o in ranked if mv(o) > -9][:k] or ranked[:k]

    def value_of_chain(self, g, ch, ctx):
        c = g._base_cached(ctx["src"])
        return sum(self._ability_value(g, q, c, g.turn <= 4, ctx["src"]) for q in ch)

    def fabricate_counters(self, g, o, n):
        return g.ch(o).power and kw_has(g.ch(o), "Haste") or len([x for x in g.battlefield if x.controller is g.me]) > 8

    def name_card(self, g, p, ctx):
        me = g.me
        winners = [o for o in list(me.hand) + list(g.battlefield) if self._wins_on_empty(g, o)]
        if winners:
            return "__no such card__"
        missing = self._missing_pieces(g)
        for o in me.library:
            if o.name in missing:
                return o.name
        best = max(me.library, key=lambda o: self.value(g, o), default=None)
        return best.name if best else ""

    def _wins_on_empty(self, g, o) -> bool:
        c = g._base_cached(o)
        for t in c.triggers:
            if any(q.get("_api") == "WinsGame" for q in t.get("exec") or []):
                return True
        for r in c.replacements:
            if r.get("Event") == "Draw" and any(q.get("_api") == "WinsGame" for q in r.get("exec") or []):
                return True
        return False

    def choose_type(self, g, p, ctx):
        from collections import Counter
        cnt = Counter()
        for o in list(g.me.library) + list(g.me.hand) + list(g.battlefield):
            c = g._base_cached(o)
            if "creature" in c.types:
                cnt.update(c.subtypes)
        return (cnt.most_common(1)[0][0].capitalize() if cnt else "Human")

    def choose_color(self, g, p, ctx):
        from collections import Counter
        cnt = Counter()
        for o in list(g.me.library) + list(g.me.hand):
            for s in g._base_cached(o).mana_cost:
                cnt.update(ch for ch in s if ch in "WUBRG")
        return cnt.most_common(1)[0][0] if cnt else "G"

    def want_repeat(self, g, p, ctx, n):
        return g.me.life > 8 and len(g.me.library) > 5

    def order_play(self, g, cands):
        return sorted(cands, key=lambda o: -self.value(g, o))

    def want_free_cast(self, g, o):
        return self.value(g, o) > 0

    def want_extort(self, g):
        return True

    def pick_defender(self, g, o=None):
        alive = g.alive_opps()
        if not alive:
            return None
        if o is not None and o.commander:
            return max(alive, key=lambda p: (p.cmd_damage.get(o.id, 0), -p.life))
        return min(alive, key=lambda p: (p.life, p.id))

    # ------------------------------------------------------------------ combat
    def before_attacks(self, g):
        pass

    def choose_attackers(self, g):
        me = g.me
        out = []
        for o in g.battlefield:
            if o.controller is not me or o.tapped:
                continue
            c = g.ch(o)
            if "creature" not in c.types or c.cant_attack or kw_has(c, "Defender"):
                continue
            if o.sick and not kw_has(c, "Haste"):
                continue
            has_trig = any(t.get("Mode") == "Attacks" for t in c.triggers)
            if (c.power or 0) <= 0 and not has_trig:
                continue
            out.append(o)
        return out
