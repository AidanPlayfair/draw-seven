"""Costs, mana payment, casting spells, activating abilities and playing lands (rules 601, 602, 605, 305)."""

from __future__ import annotations

import itertools
import re

from .core import Obj, Player, kw_has, COLORS
from .carddata import parse_mana_cost
from .effects import produced_units, choose_targets

COST_RX = re.compile(r"(\w+<[^>]*>|\S+)")


class Cost:
    __slots__ = ("mana", "tap", "untap", "parts", "raw", "x")

    def __init__(self, raw: str = ""):
        self.raw = raw or ""
        self.mana: list[str] = []
        self.tap = False
        self.untap = False
        self.parts: list[tuple] = []
        self.x = 0
        for tok in COST_RX.findall(self.raw):
            if tok == "T":
                self.tap = True
            elif tok == "Q":
                self.untap = True
            elif "<" in tok:
                kind, _, rest = tok.partition("<")
                rest = rest.rstrip(">")
                bits = rest.split("/")
                self.parts.append((kind, bits[0] if bits else "1", bits[1] if len(bits) > 1 else "", bits))
            elif re.fullmatch(r"\d+|[WUBRGCSX]|[WUBRG]{2}|[WUBRG]P|2[WUBRG]|[WUBRG]{2}P", tok):
                self.mana += parse_mana_cost(tok)
            elif tok in ("0", "or", "and"):
                continue
            else:
                self.parts.append(("?" + tok, "", "", []))

    def copy(self):
        c = Cost()
        c.raw, c.mana, c.tap, c.untap, c.parts, c.x = self.raw, list(self.mana), self.tap, self.untap, list(self.parts), self.x
        return c

    def mana_value(self) -> int:
        n = 0
        for s in self.mana:
            n += int(s) if s.isdigit() else (0 if s == "X" else 1)
        return n


# ============================================================================ mana sources
_CONVOKE_P = {"_kind": "AB", "_api": "Convoke"}


def mana_sources(g, me: Player, exclude=None, convoke=False):
    """Mana abilities the player could activate now: (obj, ability params, Cost, units, priority)."""
    out = []
    if convoke:                                        # tap creatures to pay (rule 702.51): their colour or generic
        for o in g.battlefield:
            if o.controller is me and not o.tapped and o is not exclude and "creature" in g.ch(o).types:
                cols = "".join(sorted(g.ch(o).colors)) or "C"
                out.append((o, _CONVOKE_P, Cost("T"), [cols + ("C" if cols != "C" else "")], 5, None))
    for o in list(g.battlefield) + list(me.hand):
        if o.controller is not me and o.zone == "Battlefield":
            continue
        if exclude is not None and o is exclude:
            continue
        if o.id in g._activating:                      # paying for its own activation further up
            continue
        c = g.ch(o)
        for ch in c.abilities:
            if not ch:
                continue
            p = ch[0]
            if p.get("_api") not in ("Mana", "ManaReflected") or p.get("_kind") != "AB":
                continue
            az = p.get("ActivationZone", "Battlefield")
            if o.zone != az:
                continue
            cost = Cost(p.get("Cost", ""))
            if cost.tap and (o.tapped or (o.sick and "creature" in c.types and not kw_has(c, "Haste") and o.zone == "Battlefield")):
                continue
            if cost.untap:
                continue
            ok = True
            pri = 0
            for kind, n, spec, bits in cost.parts:
                if kind == "Sac" and (spec in ("CARDNAME", "Self") or spec.startswith("CARDNAME")):
                    pri = max(pri, 3)
                elif kind == "PayLife":
                    pri = max(pri, 1)
                    if me.life <= 5:
                        ok = False
                elif kind == "SubCounter":
                    if o.counters.get(bits[1] if len(bits) > 1 else "", 0) < (int(n) if n.isdigit() else 1):
                        ok = False
                    pri = max(pri, 2)
                elif kind == "ExileFromHand" and az == "Hand":
                    pri = max(pri, 4)
                else:
                    ok = False                      # LED (discard hand), Ashnod's Altar (sac a creature): only on purpose
            if not ok:
                continue
            if p.get("ActivationLimit") and o.activations.get(("ab", id(p)), 0) >= int(p["ActivationLimit"]):
                continue
            ctx = {"src": o, "me": me, "svars": c.svars}
            if not g.check_conditions(p, ctx, ""):
                continue
            units = produced_units(g, p, ctx)
            if not units:
                continue
            if cost.mana:
                pri = max(pri, 1)
            if "land" not in c.types:
                pri += 0.5
            if "creature" in c.types:
                pri += 0.25
            out.append((o, p, cost, units, pri, ch))
    return out


def _can_pay_color(unit: str, shard: str) -> bool:
    """A mana unit (allowed colours) can pay one coloured shard."""
    if shard == "C":
        return unit == "C"
    return shard in unit


def plan_payment(g, me: Player, mana: list[str], restrict_for: Obj | None = None, life_ok=True, exclude=None,
                 max_sources=None, convoke=None):
    """Work out which pool mana and mana abilities pay `mana`. Returns a plan or None.

    plan = {'pool': [indices], 'acts': [(obj, p, cost, ch)], 'life': n}. Activation order matters only for
    filter sources (signets), which are fed by earlier activations."""
    colored = []
    generic = 0
    life = 0
    for s in mana:
        if s.isdigit():
            generic += int(s)
        elif s == "X":
            continue
        elif "/P" in s:
            col = s.split("/")[0]
            colored.append({col, "LIFE"})
        elif s.startswith("2/"):
            colored.append({s[2], "TWO"})
        elif "/" in s:
            colored.append(set(s.split("/")))
        elif s == "S":
            colored.append(set("WUBRGC"))
        else:
            colored.append({s})
    if any(True for _ in g.static_mode("ManaConvert", me)):
        colored = [{"W", "U", "B", "R", "G", "C"} | (sh - {"W", "U", "B", "R", "G", "C"}) for sh in colored]
    colored.sort(key=len)
    pool_by = {}
    for i, (u, r, _) in enumerate(g.pool):
        if r is None or (restrict_for is not None and g.match(restrict_for, r, {"src": restrict_for, "me": me})):
            pool_by.setdefault(u, []).append(i)
    if convoke is None and restrict_for is not None and restrict_for.zone in ("Hand", "Stack", "Command", "Graveyard"):
        convoke = any(k == "Convoke" for k in g._base_cached(restrict_for).keywords)
    srcs = mana_sources(g, me, exclude=exclude, convoke=bool(convoke))
    srcs.sort(key=lambda s: (s[4], len(set("".join(s[3])))))
    used_pool = set()
    acts = []
    float_units = []                      # units from activations not yet spent
    avail_srcs = list(srcs)

    def take_unit(pred):
        # from the pool first
        best = None
        for u, idxs in pool_by.items():
            if idxs and pred(u) and (best is None or len(u) < len(best)):
                best = u
        if best is not None:
            used_pool.add(pool_by[best].pop())
            return True
        for j, u in enumerate(float_units):
            if pred(u):
                float_units.pop(j)
                return True
        # activate the cheapest source that can make it
        for s in list(avail_srcs):
            o, p, cost, units, pri, ch = s
            if not any(pred(u) for u in units):
                continue
            if cost.mana:
                continue                  # filters handled below
            avail_srcs.remove(s)
            for a in list(avail_srcs):
                if a[0] is o and a[2].tap:
                    avail_srcs.remove(a)          # one tap per permanent
            acts.append(s)
            us = list(units)
            k = next(i for i, u in enumerate(us) if pred(u))
            us.pop(k)
            float_units.extend(us)
            return True
        # a filter source (Signet: {1},{T}: add two) paid by other mana
        for s in list(avail_srcs):
            o, p, cost, units, pri, ch = s
            if not cost.mana or not any(pred(u) for u in units):
                continue
            avail_srcs.remove(s)
            for a in list(avail_srcs):
                if a[0] is o and a[2].tap:
                    avail_srcs.remove(a)
            need = sum(int(x) if x.isdigit() else 1 for x in cost.mana)
            ok = True
            for _ in range(need):
                if not take_unit(lambda u: True):
                    ok = False
                    break
            if not ok:
                return False
            acts.append(s)
            us = list(units)
            k = next(i for i, u in enumerate(us) if pred(u))
            us.pop(k)
            float_units.extend(us)
            return True
        return False

    for shard in colored:
        cols = {c for c in shard if c in "WUBRGC"}
        if take_unit(lambda u, cols=cols: any(_can_pay_color(u, c) for c in cols)):
            continue
        if "LIFE" in shard and life_ok and me.life - life > 2:
            life += 2
            continue
        if "TWO" in shard:
            generic += 2
            continue
        return None
    for _ in range(generic):
        if not take_unit(lambda u: True):
            return None
    return {"pool": sorted(used_pool), "acts": acts, "life": life, "float": float_units}


def execute_plan(g, me: Player, plan: dict) -> bool:
    """Activate the planned mana abilities (they resolve at once, rule 605.3), then spend pool mana."""
    # activate filter sources after the plain ones that feed them
    for (o, p, cost, units, pri, ch) in sorted(plan["acts"], key=lambda a: bool(a[2].mana)):
        if not activate_mana(g, me, o, p, cost, ch):
            return False
    # now pay from the pool: recompute which units to spend, since activations added them
    return True


def activate_mana(g, me, o, p, cost: Cost, ch) -> bool:
    if p is _CONVOKE_P:
        o.tapped = True
        cols = "".join(sorted(g.ch(o).colors)) or "C"
        g.add_mana(cols + ("C" if cols != "C" else ""), 1, None, o)
        return True
    if cost.mana:
        g._activating.add(o.id)                        # filter sources can't pay for each other forever
        try:
            sub = plan_payment(g, me, cost.mana, exclude=o)
            if sub is None:
                return False
            execute_plan(g, me, sub)
        finally:
            g._activating.discard(o.id)
        if not spend_pool(g, me, cost.mana, None):
            return False
    if cost.tap:
        o.tapped = True
    for kind, n, spec, bits in cost.parts:
        if kind == "Sac":
            g.sacrifice(o)
        elif kind == "PayLife":
            g.lose_life(me, int(n) if n.isdigit() else 1)
        elif kind == "SubCounter":
            k = bits[1] if len(bits) > 1 else ""
            o.counters[k] = o.counters.get(k, 0) - (int(n) if n.isdigit() else 1)
        elif kind == "ExileFromHand":
            g.move(o, "Exile")
    ctx = {"src": o, "me": me, "svars": g.ch(o).svars if o.zone == "Battlefield" else g._base_cached(o).svars}
    o.activations[("ab", id(p))] = o.activations.get(("ab", id(p)), 0) + 1
    from .effects import run_ability
    run_ability(g, ch, ctx)
    g.fire("TapsForMana", Card=o)
    g.bump()
    return True


def spend_pool(g, me, mana: list[str], restrict_for) -> bool:
    """Remove mana from the pool to pay these shards (after the plan's activations)."""
    need_col = []
    generic = 0
    for s in mana:
        if s.isdigit():
            generic += int(s)
        elif s == "X":
            continue
        elif "/P" in s:
            need_col.append({s[0], "LIFE"})
        elif s.startswith("2/"):
            need_col.append({s[2], "TWO"})
        elif "/" in s:
            need_col.append(set(s.split("/")))
        else:
            need_col.append({s})
    if any(True for _ in g.static_mode("ManaConvert", me)):
        need_col = [{"W", "U", "B", "R", "G", "C"} | (sh - {"W", "U", "B", "R", "G", "C"}) for sh in need_col]
    need_col.sort(key=len)
    pool = g.pool
    by = {}
    for i, (u, r, _) in enumerate(pool):
        if r is None or (restrict_for is not None and g.match(restrict_for, r, {"src": restrict_for, "me": me})):
            by.setdefault(u, []).append(i)
    used = set()
    for shard in need_col:
        cols = {c for c in shard if c in "WUBRGC"}
        best = None
        for u, idxs in by.items():
            if idxs and any(_can_pay_color(u, c) for c in cols) and (best is None or len(u) < len(best)):
                best = u
        if best is not None:
            used.add(by[best].pop())
            continue
        if "LIFE" in shard:
            g.lose_life(me, 2)
            continue
        if "TWO" in shard:
            generic += 2
            continue
        return False
    # generic: spend colourless first, then the least flexible
    rest = sorted((i for idxs in by.values() for i in idxs), key=lambda i: (pool[i][0] != "C", len(pool[i][0])))
    if len(rest) < generic:
        return False
    used |= set(rest[:generic])
    g.pool = [x for i, x in enumerate(pool) if i not in used]
    g.bump()
    return True


def available_mana(g, me) -> int:
    """How much mana could be made right now (a planning estimate)."""
    n = len(g.pool)
    seen = set()
    for o, p, cost, units, pri, ch in mana_sources(g, me):
        if o.id in seen:
            continue
        seen.add(o.id)
        n += len(units) - (cost.mana_value() if cost.mana else 0)
    return n


def pay_mana(g, me, mana: list[str], restrict_for=None) -> bool:
    if not mana:
        return True
    plan = plan_payment(g, me, mana, restrict_for)
    if plan is None:
        return False
    if not execute_plan(g, me, plan):
        return False
    return spend_pool(g, me, mana, restrict_for)


# ============================================================================ non-mana costs
def can_pay_parts(g, me, cost: Cost, src: Obj, ctx) -> bool:
    if cost.tap and (src.tapped or (src.zone == "Battlefield" and src.sick and "creature" in g.ch(src).types and not kw_has(g.ch(src), "Haste"))):
        return False
    if cost.untap and not src.tapped:
        return False
    for kind, n, spec, bits in cost.parts:
        k = g.amount(n, ctx) if n not in ("X", "") else (ctx.get("x") or 0)
        if kind.startswith("?"):
            return False
        if kind == "Sac":
            if spec in ("CARDNAME", "Self") or spec.startswith("CARDNAME"):
                if src.zone != "Battlefield":
                    return False
            else:
                pool = [o for o in g.battlefield if o.controller is me and g.match(o, spec.replace(";", ","), ctx)]
                if len(pool) < k:
                    return False
        elif kind == "Discard":
            if spec == "Hand":
                continue
            if spec == "CARDNAME":
                if src.zone != "Hand":
                    return False
                continue
            pool = [o for o in me.hand if o is not src and (spec in ("Card", "Random", "") or g.match(o, spec, ctx, g._base_cached(o)))]
            if len(pool) < k:
                return False
        elif kind == "PayLife":
            if me.life < k:
                return False
        elif kind == "SubCounter":
            t = bits[1] if len(bits) > 1 else "P1P1"
            if n == "X":
                continue
            if src.counters.get(t, 0) < k:
                return False
        elif kind == "AddCounter":
            continue
        elif kind in ("tapXType", "TapType"):
            pool = [o for o in g.battlefield if o.controller is me and not o.tapped and o is not src and g.match(o, spec, ctx)]
            if len(pool) < k:
                return False
        elif kind in ("ExileFromGrave", "ExileFromHand", "Exile", "ExileFromTop"):
            zone = {"ExileFromGrave": me.graveyard, "ExileFromHand": me.hand, "Exile": g.battlefield}.get(kind, me.library)
            if spec in ("CARDNAME", "Self"):
                continue
            pool = [o for o in zone if o is not src and g.match(o, spec or "Card", ctx, g._base_cached(o))]
            if len(pool) < k:
                return False
        elif kind == "Return":
            if spec in ("CARDNAME",):
                continue
            pool = [o for o in g.battlefield if o.controller is me and g.match(o, spec, ctx)]
            if len(pool) < k:
                return False
        elif kind in ("Draw", "Mill", "Reveal", "Exert", "PutCardToLib", "RemoveAnyCounter", "Untap", "UnattachCost",
                      "CollectEvidence", "Forage", "Behold", "Waterbend", "Blight"):
            if kind == "Mill" and len(me.library) < k:
                return False
            if kind in ("CollectEvidence", "Forage", "Behold", "Waterbend", "Blight", "RemoveAnyCounter"):
                return False
        elif kind == "PayEnergy":
            if me.energy < k:
                return False
        else:
            return False
    return True


def pay_parts(g, me, cost: Cost, src: Obj, ctx):
    if cost.tap:
        src.tapped = True
        g.fire("Taps", Card=src)
    if cost.untap:
        src.tapped = False
    ctx.setdefault("sac_cost", [])
    for kind, n, spec, bits in cost.parts:
        k = g.amount(n, ctx) if n not in ("X", "") else (ctx.get("x") or 0)
        if kind == "Sac":
            if spec in ("CARDNAME", "Self") or spec.startswith("CARDNAME"):
                ctx["sac_cost"].append(src)
                g.sacrifice(src, ctx)
            else:
                pool = [o for o in g.battlefield if o.controller is me and g.match(o, spec.replace(";", ","), ctx)]
                pick = g.ai.choose_sacrifice(g, pool, k, ctx) if g.ai else pool[:k]
                for o in pick:
                    ctx["sac_cost"].append(o)
                    g.sacrifice(o, ctx)
        elif kind == "Discard":
            if spec == "Hand":
                pick = list(me.hand)
            elif spec == "CARDNAME":
                pick = [src]
            else:
                pool = [o for o in me.hand if o is not src and (spec in ("Card", "Random", "") or g.match(o, spec, ctx, g._base_cached(o)))]
                pick = g.ai.choose_discard(g, pool, k) if g.ai else pool[:k]
            ctx["discarded"] = list(pick)
            for o in pick:
                g.move(o, "Graveyard", ctx)
                g.fire("Discarded", Card=o)
        elif kind == "PayLife":
            g.lose_life(me, k)
        elif kind == "SubCounter":
            t = bits[1] if len(bits) > 1 else "P1P1"
            if n == "X":
                k = ctx.get("x") or 0
            src.counters[t] = src.counters.get(t, 0) - k
            g.bump()
        elif kind == "AddCounter":
            t = bits[1] if len(bits) > 1 else "P1P1"
            g.add_counters(src, t, k, ctx)
        elif kind in ("tapXType", "TapType"):
            pool = [o for o in g.battlefield if o.controller is me and not o.tapped and o is not src and g.match(o, spec, ctx)]
            pool.sort(key=lambda o: (g.ch(o).power or 0))
            for o in pool[:k]:
                o.tapped = True
            ctx["TappedCost"] = pool[:k]
        elif kind in ("ExileFromGrave", "ExileFromHand", "Exile", "ExileFromTop"):
            if spec in ("CARDNAME", "Self"):
                g.move(src, "Exile", ctx)
                continue
            zone = {"ExileFromGrave": me.graveyard, "ExileFromHand": me.hand, "Exile": g.battlefield}.get(kind, me.library)
            pool = [o for o in zone if o is not src and g.match(o, spec or "Card", ctx, g._base_cached(o))]
            pick = g.ai.choose_exile_cost(g, pool, k) if g.ai else pool[:k]
            ctx["ExiledCost"] = pick
            for o in pick:
                g.move(o, "Exile", ctx)
        elif kind == "Return":
            if spec == "CARDNAME":
                g.move(src, "Hand", ctx)
                continue
            pool = [o for o in g.battlefield if o.controller is me and g.match(o, spec, ctx)]
            for o in (g.ai.choose_sacrifice(g, pool, k, ctx) if g.ai else pool[:k]):
                g.move(o, "Hand", ctx)
        elif kind == "Draw":
            g.draw(me, k)
        elif kind == "Mill":
            for _ in range(k):
                if me.library:
                    g.move(me.library[0], "Graveyard", ctx)
        elif kind == "PayEnergy":
            me.energy -= k
        elif kind == "Exert":
            src.chosen["exerted"] = True
    g.bump()


def try_pay_unless(g, raw: str, ctx, optional=True) -> bool:
    """'Unless you pay X' and reflexive costs: the AI pays when it's cheap and worth it."""
    me = ctx["me"]
    cost = Cost(raw)
    if g.ai and not g.ai.want_pay_unless(g, cost, ctx):
        return False
    src = ctx["src"]
    if not can_pay_parts(g, me, cost, src, ctx):
        return False
    if cost.mana and plan_payment(g, me, cost.mana, src) is None:
        return False
    if cost.mana and not pay_mana(g, me, cost.mana, src):
        return False
    pay_parts(g, me, cost, src, ctx)
    return True


# ============================================================================ casting (rule 601)
def spell_chain(g, o: Obj):
    """The spell ability of a card: its first SP$ line, or nothing for permanents without one."""
    c = g._base_cached(o) if o.zone != "Battlefield" else g.ch(o)
    for ch in c.abilities:
        if ch and ch[0].get("_kind") == "SP":
            return ch
    return []


def cost_reduction(g, me, o: Obj, c) -> tuple[int, dict]:
    """Generic mana off from ReduceCost statics (Goblin Electromancer, Medallions, Urza's Incubator), and by colour."""
    red = 0
    by_col = {}
    for src in g.battlefield:
        if src.controller is not me:
            continue
        sc = g.ch(src)
        for st in sc.statics:
            if st.get("Mode") != "ReduceCost":
                continue
            ctx = {"src": src, "me": me, "svars": sc.svars}
            if st.get("Type") in ("Ability", "Foretell", "Crew", "Equip", "Ninjutsu"):
                continue
            if st.get("Activator") and st["Activator"] not in ("You",):
                continue
            vc = st.get("ValidCard")
            if vc and not g.match(o, vc, ctx, c):
                continue
            if st.get("ValidSpell") and not g.match(o, st["ValidSpell"].replace("Spell", "Card"), ctx, c):
                continue
            if not g.check_conditions(st, ctx, ""):
                continue
            amt = g.amount(st.get("Amount", "1"), ctx)
            if st.get("Color"):
                for col in st["Color"].split():
                    by_col[col] = by_col.get(col, 0) + amt
            else:
                red += amt
    return red, by_col


def total_cost(g, me, o: Obj, how: str, x: int = 0, kick: bool = False, free=False) -> Cost | None:
    c = g._base_cached(o)
    chain = spell_chain(g, o)
    base = None
    if free:
        base = Cost("")
    elif how == "alt0":
        fs = free_source(g, me, o)
        if fs is None:
            return None
        alt = fs[1].get("MayPlayAltManaCost", "0")
        base = Cost("" if str(alt) in ("0", "") else str(alt))
    elif how == "flashback":
        kw = next((k for k in g.ch(o).keywords if k.startswith("Flashback")), None)    # live: granted (Snapcaster)
        base = Cost(kw.split(":", 1)[1] if kw and ":" in kw else "")
        if not kw or ":" not in kw:
            base = Cost(" ".join(c.mana_cost))
    elif how == "escape":
        kw = next((k for k in g.ch(o).keywords if k.startswith("Escape:")), None)      # live: granted (Underworld Breach)
        if kw is None:
            return None
        raw = kw.split(":", 1)[1] if kw else ""
        raw = raw.replace("CardManaCost", " ".join(c.mana_cost))
        base = Cost(raw)
    elif how in ("plotted",):
        base = Cost("")
    elif how == "jumpstart":
        base = Cost(" ".join(c.mana_cost) + " Discard<1/Card>")
    elif how == "retrace":
        base = Cost(" ".join(c.mana_cost) + " Discard<1/Land>")
    elif how in ("warp", "dash", "evoke", "surge", "spectacle", "emerge", "prowl", "blitz", "madness", "overload", "plot",
                 "foretell", "harmonize", "miracle"):
        kws = g.ch(o).keywords if o.zone != "Battlefield" else c.keywords   # granted in hand (Tannuk's warp)
        kw = next((k for k in kws if k.lower().startswith(how + ":")), None)
        if not kw:
            return None
        base = Cost(kw.split(":")[1])
    else:
        if chain and chain[0].get("Cost"):
            base = Cost(chain[0]["Cost"])
            if not base.mana and c.mana_cost and not any(k == "?" for k, *_ in base.parts):
                base.mana = list(c.mana_cost)
        else:
            base = Cost(" ".join(c.mana_cost))
    cost = base.copy()
    if "X" in cost.mana:
        cost.mana = [s for s in cost.mana if s != "X"] + [str(x * cost.mana.count("X"))] if x else [s for s in cost.mana if s != "X"]
        cost.x = x
    if kick:
        kw = next((k for k in c.keywords if k.startswith("Kicker:")), None)
        if kw:
            k = Cost(kw.split(":", 1)[1])
            cost.mana += k.mana
            cost.parts += k.parts
    if o.commander and o.zone == "Command":
        tax = 2 * g.cmd_tax.get(o.id, 0)
        if tax:
            cost.mana.append(str(tax))
    if not free:
        red, by_col = cost_reduction(g, me, o, c)
        # affinity, improvise, convoke, delve are paid with permanents/cards: counted as reduction here
        if "Delve" in c.keywords:
            red += max(0, len([x for x in me.graveyard if x is not o]))
        if any(k.startswith("Undaunted") for k in c.keywords):
            red += len(g.alive_opps())
        if "Improvise" in c.keywords:
            red += sum(1 for p in g.battlefield if p.controller is me and not p.tapped and "artifact" in g.ch(p).types)
        for k in c.keywords:
            if k.startswith("Affinity:"):
                spec = k.split(":", 1)[1]
                red += sum(1 for p in g.battlefield if p.controller is me and g.match(p, spec + ".YouCtrl" if "." not in spec else spec, {"src": o, "me": me}))
        cost.mana = _reduce(cost.mana, red, by_col)
    return cost


def _reduce(mana: list[str], red: int, by_col: dict) -> list[str]:
    out = []
    gen = 0
    for s in mana:
        if s.isdigit():
            gen += int(s)
        else:
            out.append(s)
    for col, n in by_col.items():
        for _ in range(n):
            if col in out:
                out.remove(col)
            elif gen:
                gen -= 1
    gen = max(0, gen - red)
    return ([str(gen)] if gen else []) + out


def castable_zones(g, me, o: Obj) -> list[str]:
    """Ways this object could be cast right now: 'hand', 'command', 'flashback', 'escape', 'warp', 'dash', 'exile'."""
    c = g._base_cached(o)
    if "land" in c.types and not (len(o.cd.faces) > 1 and o.cd.alternate == "Modal"):
        return []
    hows = []
    if o.zone == "Hand":
        hows.append("hand")
        for k in g.ch(o).keywords:                  # live: keywords granted in hand count (Tannuk's warp)
            kl = k.lower()
            for h in ("warp", "dash", "evoke", "blitz"):
                if kl.startswith(h + ":"):
                    hows.append(h)
    elif o.zone == "Command" and o.commander:
        hows.append("command")
    elif o.zone == "Graveyard":
        if any(k.startswith("Flashback") for k in g.ch(o).keywords):
            hows.append("flashback")
        if any(k.startswith("Escape:") for k in g.ch(o).keywords):
            hows.append("escape")
        if g.ch(o).may_play:
            hows.append("mayplay")
    elif o.zone == "Exile":
        if o.warped and o.cast_turn < g.turn:
            hows.append("exile")
        if o.chosen.get("adventure"):
            hows.append("exile")
        if g.ch(o).may_play:
            hows.append("mayplay")
    elif o.zone == "Library" and o.owner.library and o.owner.library[0] is o and g.ch(o).may_play:
        hows.append("mayplay")
    from .keywords import extra_cast_hows
    hows += extra_cast_hows(g, o, c)
    if hows and free_source(g, me, o) is not None:
        hows.append("alt0")
    return hows


def free_source(g, me, o: Obj):
    """An unused 'pay {0} rather than pay the mana cost' permission for this card (Dragon's Smile,
    Warped Space, Darksteel Monolith): (source id, static) or None. Only on your own cards you control."""
    if o.owner is not me:
        return None
    for sid, p in g.ch(o).free_play:
        lim = int(p.get("MayPlayLimit", "99"))
        if g.free_used.get((sid, g.turn), 0) < lim:
            return sid, p
    return None


def sorcery_ok(g, me, c) -> bool:
    if "instant" in c.types or kw_has(c, "Flash"):
        return True
    return g.active is me and g.phase in ("Main1", "Main2") and not g.stack


def can_cast(g, o: Obj, how: str = "hand", x=0, kick=False, free=False) -> Cost | None:
    me = o.owner
    c = g._base_cached(o)
    if not free and not sorcery_ok(g, me, c):
        return None
    cost = total_cost(g, me, o, how, x=x, kick=kick, free=free)
    if cost is None:
        return None
    ctx = {"src": o, "me": me, "svars": c.svars, "x": x}
    chain = spell_chain(g, o)
    if chain:
        p = chain[0]
        if (p.get("ValidTgts") or p.get("TargetType")) and "aura" not in c.subtypes:
            if _targets_exist(g, p, ctx) is False:
                return None
        if p.get("_api") == "Counter" or p.get("_api") in ("ChangeTargets", "CopySpellAbility"):
            return None
    if "aura" in c.subtypes:
        p = chain[0] if chain else {}
        if p.get("ValidTgts") and not _targets_exist(g, p, ctx):
            return None
    if not can_pay_parts(g, me, cost, o, ctx):
        return None
    if cost.mana and plan_payment(g, me, cost.mana, o) is None:
        return None
    return cost


def _targets_exist(g, p, ctx) -> bool:
    saved = g.ai
    try:
        class _Any:
            def choose_targets(self, g, p, cands, mn, mx, ctx, harmful):
                if harmful:                                 # enemies first: harmful abilities want them
                    cands = sorted(cands, key=lambda x: (isinstance(x, Player) and x.me) or (isinstance(x, Obj) and x.controller.me))
                return cands[:max(mn, 1)]
        g.ai = _Any()
        t = choose_targets(g, p, ctx)
    finally:
        g.ai = saved
    if t is None:
        return False
    if _is_harmful(p) and all((isinstance(x, Player) and x.me) or (isinstance(x, Obj) and x.controller.me) for x in t):
        return bool(g.ai and g.ai.accept_self_target(g, p))
    return True


def _is_harmful(p):
    from .effects import _harmful
    return _harmful(p)


def cast(g, o: Obj, how: str | None = None, free=False, x: int | None = None, kick=None, from_effect=False) -> bool:
    """Cast a spell: announce, choose targets and X, pay, put it on the stack, trigger 'cast' (rule 601)."""
    me = o.owner
    c = g._base_cached(o)
    hows = castable_zones(g, me, o) if how is None else [how]
    if free and not hows:
        hows = ["free"]
    if not hows:
        return False
    how = hows[0]
    if x is None:
        x = g.ai.choose_x(g, o, how) if g.ai and ("X" in c.mana_cost or "X" in (spell_chain(g, o)[0].get("Cost", "") if spell_chain(g, o) else "")) else 0
    if kick is None:
        kick = bool(g.ai and any(k.startswith("Kicker:") for k in c.keywords) and g.ai.want_kick(g, o, how, x))
    if from_effect:
        pass
    elif not sorcery_ok(g, me, c):
        return False
    cost = total_cost(g, me, o, how if how != "free" else "hand", x=x, kick=kick, free=free)
    if cost is None:
        if kick:
            return cast(g, o, how, free, x, False, from_effect)
        return False
    ctx = {"src": o, "me": me, "svars": c.svars, "x": x}
    extra = _extra_costs(g, me, o, c, cost, how) if not free else {}
    chain = spell_chain(g, o)
    targets = None
    if chain and (chain[0].get("ValidTgts") or chain[0].get("TargetType")):
        if how == "overload":                              # overload: 'target' becomes 'each' (rule 702.96)
            from .effects import _harmful
            saved = g.ai
            class _All:
                def choose_targets(self, g, p, cands, mn, mx, ctx, harmful):
                    return [t for t in cands if not harmful or (isinstance(t, Player) and not t.me) or (isinstance(t, Obj) and not t.controller.me)] or cands
            g.ai = _All()
            try:
                targets = choose_targets(g, dict(chain[0], TargetMin="0", TargetMax="999"), ctx)
            finally:
                g.ai = saved
        else:
            targets = choose_targets(g, chain[0], ctx)
        if targets is None:
            return False
        if _is_harmful(chain[0]) and all((isinstance(t, Player) and t.me) or (isinstance(t, Obj) and t.controller is me) for t in targets) and \
                not (g.ai and g.ai.accept_self_target(g, chain[0])):
            return False
    if not can_pay_parts(g, me, cost, o, ctx):
        if kick:
            return cast(g, o, how, free, x, False, from_effect)
        return False
    if cost.mana and plan_payment(g, me, cost.mana, o) is None:
        if kick:
            return cast(g, o, how, free, x, False, from_effect)
        return False
    # move to the stack first (rule 601.2a), then pay
    origin = o.zone
    g._remove(o, origin)
    o.zone = "Stack"
    o.cast_from = {"hand": "Hand", "command": "Command", "flashback": "Graveyard", "escape": "Graveyard",
                   "exile": "Exile", "mayplay": origin, "alt0": origin}.get(how, origin)
    fsrc = free_source(g, me, o) if how == "alt0" else None
    paid_before = len(g.pool)
    if cost.mana and not pay_mana(g, me, cost.mana, o):
        o.zone = origin
        (me.zone(origin) if origin != "Battlefield" else g.battlefield).append(o)
        g.bump()
        return False
    pay_parts(g, me, cost, o, ctx)
    _pay_reductions(g, me, o, c, cost)
    for k, v in extra.items():
        o.chosen[k] = v
    o.paid_mana = cost.mana_value()
    o.xpaid = x
    o.kicked = (1 if kick else 0) + extra.get("multikicker", 0)
    o.was_cast = True
    o.cast_by_me = True
    o.cast_turn = g.turn
    o.flashback = how in ("flashback", "jumpstart")
    if how == "blitz":
        o.chosen["blitz"] = True
    o.escaped = how == "escape"
    o.casts += 1
    if fsrc is not None:
        g.free_used[(fsrc[0], g.turn)] = g.free_used.get((fsrc[0], g.turn), 0) + 1
    g.bump()
    live_kws = [k for k in g.ch(o).keywords if k in ("Cascade", "Storm") and k not in c.keywords]   # Wild-Magic Sorcerer
    if o.commander and origin == "Command":
        g.cmd_tax[o.id] = g.cmd_tax.get(o.id, 0) + 1
    item = {"kind": "spell", "obj": o, "chain": chain, "ctx": dict(ctx, targets=targets, host=o),
            "dash": how == "dash", "warp": how == "warp", "evoke": how == "evoke"}
    if how == "evoke":
        o.evoked = True
    g.stack.append(item)
    if g.disruption and not free and _opponent_counters(g, o, c):
        g.stack.remove(item)
        g.spells_cast_turn += 1
        g.cast_log.append(o)
        g.fire("SpellCast", Card=o, Activator=me)
        g.move(o, "Graveyard", cause="countered")
        g.say("opponent counters", o.name)
        return True
    g.spells_cast_turn += 1
    g.cast_log.append(o)
    g.bump()
    g.say("cast", o.name, "for", " ".join(cost.mana) or "0", f"({how})")
    g.fire("SpellCast", Card=o, Activator=me)
    _cast_keywords(g, o, c, item, live_kws)
    return True


def _opponent_counters(g, o, c) -> bool:
    """An opponent holding a counterspell uses it on a spell worth it, unless you counter their counter
    with a counterspell of your own from hand (paying its cost)."""
    if any(k in ("Split second",) for k in c.keywords) or any("can't be countered" in h.lower() for h in g.ch(o).hidden):
        return False
    worth = (g.ai.value(g, o) if g.ai else 0) >= 3 or o.commander or (g.ai and g.ai._combo_bonus(g, o) > 0)
    if not worth:
        return False
    for op in g.alive_opps():
        held = g.answers.get(op.id) or []
        if "counter" not in held:
            continue
        held.remove("counter")
        me = o.owner
        for x in list(me.hand):
            ch = spell_chain(g, x)
            if ch and ch[0].get("_api") == "Counter":
                cost = total_cost(g, me, x, "hand")
                if cost is not None and can_pay_parts(g, me, cost, x, {"src": x, "me": me}) and \
                        (not cost.mana or plan_payment(g, me, cost.mana, x) is not None):
                    if cost.mana:
                        pay_mana(g, me, cost.mana, x)
                    pay_parts(g, me, cost, x, {"src": x, "me": me})
                    g.move(x, "Graveyard", cause="counterspell")
                    g.say("you counter their counterspell with", x.name)
                    return False
        return True
    return False


def _extra_costs(g, me, o, c, cost: Cost, how) -> dict:
    """Optional and alternative additional costs the AI pays when it can: multikicker, buyback, bargain,
    squad, offspring, gift, 'as an additional cost, X or Y'. Adds them to `cost`; returns what was chosen."""
    out = {}
    def afford(extra_mana):
        return plan_payment(g, me, cost.mana + extra_mana, o) is not None
    for k in c.keywords:
        p = k.split(":")
        name = p[0]
        if name == "Gift":
            out["gift"] = True
        elif name == "AlternateAdditionalCost" and len(p) > 2:
            ctx = {"src": o, "me": me}
            for alt in p[1:]:
                ac = Cost(alt)
                if can_pay_parts(g, me, ac, o, ctx) and (not ac.mana or afford(ac.mana)):
                    cost.parts += ac.parts
                    cost.mana += ac.mana
                    break
        elif name == "Bargain":
            tok = [x for x in g.battlefield if x.controller is me and (x.token or g.ch(x).types & {"artifact", "enchantment"})
                   and (x.token or g.ai and g.ai.value(g, x) < 1)]
            if tok:
                cost.parts.append(("Sac", "1", "Card.token,Artifact,Enchantment", []))
                out["bargain"] = True
        elif name in ("Multikicker", "Squad") and len(p) > 1 and g.ai:
            add = Cost(p[1])
            n = 0
            while n < 4 and afford(add.mana * (n + 1)):
                n += 1
            if n:
                cost.mana += add.mana * n
                out["multikicker" if name == "Multikicker" else "squad"] = n
        elif name in ("Buyback", "Offspring") and len(p) > 1:
            add = Cost(p[1])
            if (not add.mana or afford(add.mana)) and can_pay_parts(g, me, add, o, {"src": o, "me": me}):
                cost.mana += add.mana
                cost.parts += add.parts
                out[name.lower()] = 1
    return out


def _pay_reductions(g, me, o, c, cost):
    """Delve and improvise pay with cards and artifacts: exile/tap as many as the reduction used."""
    if "Delve" in c.keywords:
        base_generic = sum(int(s) for s in c.mana_cost if s.isdigit())
        paid_generic = sum(int(s) for s in cost.mana if s.isdigit())
        n = max(0, base_generic - paid_generic)
        pool = sorted([x for x in me.graveyard if x is not o], key=lambda x: g.ai.value(g, x) if g.ai else 0)
        for x in pool[:n]:
            g.move(x, "Exile")
    if "Improvise" in c.keywords:
        base_generic = sum(int(s) for s in c.mana_cost if s.isdigit())
        paid_generic = sum(int(s) for s in cost.mana if s.isdigit())
        n = max(0, base_generic - paid_generic)
        for x in [x for x in g.battlefield if x.controller is me and not x.tapped and "artifact" in g.ch(x).types][:n]:
            x.tapped = True


def _cast_keywords(g, o, c, item, extra_kws=()):
    me = o.owner
    kws = list(c.keywords) + list(extra_kws)
    if any(k == "Storm" for k in kws):
        n = g.spells_cast_turn - 1
        for _ in range(n):
            g.stack.append({"kind": "spell", "obj": o, "chain": item["chain"], "ctx": dict(item["ctx"], targets=None), "copy": True})
    for k in kws:
        if k == "Cascade":
            _cascade(g, o, c)
    if "creature" not in c.types:
        for x in g.battlefield:
            if x.controller is me and kw_has(g.ch(x), "Prowess"):
                g.effects.append({"pump": True, "ids": {x.id}, "p": 1, "t": 1, "kws": [], "ts": g.next_ts(), "src": x, "until": "eot"})
        g.bump()
    for x in g.battlefield:
        xc = g.ch(x)
        if x.controller is me:
            for k in xc.keywords:
                if k == "Extort" and g.ai:
                    if plan_payment(g, me, ["W/B"]) is not None and g.ai.want_extort(g):
                        pay_mana(g, me, ["W/B"])
                        for op in g.alive_opps():
                            g.lose_life(op, 1)
                            g.dmg_dealt_turn += 1
                            g.total_damage += 1
                        g.gain_life(me, len(g.alive_opps()))


def _cascade(g, o, c):
    me = o.owner
    exiled = []
    while me.library:
        t = me.library.pop(0)
        t.zone = "Exile"
        me.exile.append(t)
        tc = g._base_cached(t)
        if "land" not in tc.types and tc.cmc < c.cmc:
            if not cast(g, t, free=True, from_effect=True, how="free"):
                exiled.append(t)
            break
        exiled.append(t)
    for t in exiled:
        if t in me.exile:
            me.exile.remove(t)
            t.zone = "Library"
            me.library.append(t)
    g.bump()


# ============================================================================ activated abilities (rule 602)
def activatable(g, me):
    """(obj, chain, Cost, key) for every non-mana activated ability the player could activate now, plus keyword abilities."""
    out = []
    for o in list(g.battlefield) + list(me.hand) + list(me.graveyard) + list(me.command):
        if o.zone == "Battlefield" and o.controller is not me:
            continue
        c = g.ch(o) if o.zone == "Battlefield" else g._base_cached(o)
        for i, ch in enumerate(c.abilities):
            if not ch:
                continue
            p = ch[0]
            if p.get("_kind") != "AB" or p.get("_api") in ("Mana", "ManaReflected"):
                continue
            az = p.get("ActivationZone", "Battlefield")
            if o.zone not in az.split(","):
                continue
            out.append((o, ch, Cost(p.get("Cost", "")), ("ab", i)))
        if o.zone == "Battlefield":
            for k in c.keywords:
                if k.startswith("Equip:") or k.startswith("Equip "):
                    raw = k.split(":", 1)[1].split(":")[0] if ":" in k else k[6:]
                    out.append((o, [{"_kind": "AB", "_api": "Attach", "ValidTgts": "Creature.YouCtrl", "SorcerySpeed": "True",
                                     "_equip": True}], Cost(raw), ("equip",)))
                elif k.startswith("Crew:"):
                    n = k.split(":")[1]
                    out.append((o, [{"_kind": "AB", "_api": "Animate", "Defined": "Self", "Types": "Creature,Artifact",
                                     "_crew": True}], Cost(f"tapXType<{n}/Creature.Other>"), ("crew",)))
        from .keywords import keyword_abilities
        for ch, raw, key in keyword_abilities(g, me, o, c):
            out.append((o, ch, Cost(raw), key))
        if o.zone == "Hand":
            for k in c.keywords:
                if k.startswith("Cycling:"):
                    out.append((o, [{"_kind": "AB", "_api": "Draw", "NumCards": "1", "ActivationZone": "Hand", "_cycle": True}],
                                Cost(k.split(":", 1)[1] + " Discard<1/CARDNAME>"), ("cycling",)))
                elif k.startswith("TypeCycling:"):
                    parts = k.split(":")
                    out.append((o, [{"_kind": "AB", "_api": "ChangeZone", "Origin": "Library", "Destination": "Hand",
                                     "ChangeType": parts[1], "ChangeNum": "1", "ActivationZone": "Hand", "_cycle": True}],
                                Cost(parts[2] + " Discard<1/CARDNAME>"), ("typecycling",)))
    return out


def can_activate(g, me, o, ch, cost: Cost, key, x=0) -> bool:
    p = ch[0]
    c = g.ch(o) if o.zone == "Battlefield" else g._base_cached(o)
    if p.get("SorcerySpeed") == "True" or p.get("Planeswalker") == "True" or p.get("_equip"):
        if not (g.active is me and g.phase in ("Main1", "Main2") and not g.stack):
            return False
    if p.get("Planeswalker") == "True" and o.loyalty_used:
        return False
    if p.get("PlayerTurn") == "True" and g.active is not me:
        return False
    lim = p.get("ActivationLimit")
    if lim and o.activations.get(key, 0) >= int(lim):
        return False
    if p.get("GameActivationLimit") and o.activations.get(("game",) + key, 0) >= int(p["GameActivationLimit"]):
        return False
    ctx = {"src": o, "me": me, "svars": c.svars, "x": x}
    if not g.check_conditions(p, ctx, ""):
        return False
    if p.get("ActivationCardsInHand") and len(me.hand) != int(p["ActivationCardsInHand"]):
        return False
    if (p.get("ValidTgts") or p.get("TargetType")) and not _targets_exist(g, p, ctx):
        return False
    if p.get("_equip") and not any(x for x in g.battlefield if x.controller is me and "creature" in g.ch(x).types and x.id != o.attached):
        return False
    cst = cost.copy()
    if "X" in cst.mana:
        cst.mana = [s for s in cst.mana if s != "X"] + ([str(x)] if x else [])
    if not can_pay_parts(g, me, cst, o, ctx):
        return False
    if cst.mana and plan_payment(g, me, cst.mana, o) is None:
        return False
    return True


def activate(g, me, o, ch, cost: Cost, key, x=0) -> bool:
    if not can_activate(g, me, o, ch, cost, key, x):
        return False
    p = ch[0]
    c = g.ch(o) if o.zone == "Battlefield" else g._base_cached(o)
    ctx = {"src": o, "me": me, "svars": c.svars, "x": x}
    targets = None
    if p.get("ValidTgts") or p.get("TargetType"):
        targets = choose_targets(g, p, ctx)
        if targets is None:
            return False
    cst = cost.copy()
    if "X" in cst.mana:
        cst.mana = [s for s in cst.mana if s != "X"] + ([str(x)] if x else [])
    if cst.mana and not pay_mana(g, me, cst.mana, o):
        return False
    pay_parts(g, me, cst, o, ctx)
    o.activations[key] = o.activations.get(key, 0) + 1
    if p.get("GameActivationLimit"):
        o.activations[("game",) + key] = o.activations.get(("game",) + key, 0) + 1
    if p.get("Planeswalker") == "True":
        o.loyalty_used = True
    g.say("activate", o.name, p.get("_api"))
    if p.get("_crew"):
        g.effects.append({"pump": True, "ids": {o.id}, "p": 0, "t": 0, "kws": [], "ts": g.next_ts(), "src": o, "until": "eot",
                          "types": ["creature"]})
        g.bump()
        return True
    if p.get("_equip"):
        if targets:
            o.attached = targets[0].id
        g.bump()
        return True
    item = {"chain": ch, "src": o, "me": me, "svars": ctx["svars"], "trig": {}, "targets": targets, "x": x,
            "remembered": None, "desc": "ability"}
    g.stack.append({"kind": "ability", "item": item})
    item_ctx = dict(ctx)
    for k in ("sac_cost", "discarded", "ExiledCost", "TappedCost"):
        if k in ctx:
            item[k] = ctx[k]
    g.fire("AbilityCast", Card=o, Activator=me, ability=True)
    if p.get("_cycle"):
        g.fire("Cycled", Card=o)
    g.bump()
    return True


# ============================================================================ lands (rule 305)
def play_land(g, o: Obj, free_drop=False) -> bool:
    me = o.owner
    if not free_drop and (g.lands_played >= g.land_drops or g.active is not me or g.phase not in ("Main1", "Main2") or g.stack):
        return False
    c = g._base_cached(o)
    if "land" not in c.types:
        if len(o.cd.faces) > 1 and o.cd.alternate == "Modal" and "land" in o.cd.faces[1]["types"].lower():
            from .carddata import face_def
            o.cd = face_def(o.cd, 1)
            o.face = 1
            g.bump()
        else:
            return False
    if not free_drop:
        g.lands_played += 1
    g.move(o, "Battlefield")
    g.fire("LandPlayed", Card=o)
    g.say("land", o.name)
    return True
