"""Keyword abilities Forge expands in Java rather than in the card scripts (rule 702), done here.

Hooks: on_etb, on_dies (after a permanent leaves), upkeep, on_attack, on_discard, on_draw; keyword_abilities
adds activated keyword abilities (unearth, transmute, level up, station, saddle, reconfigure, foretell, plot,
suspend, morph); extra_cast_hows adds alternative ways to cast (overload, foretell, plot, madness, harmonize)."""

from __future__ import annotations

from .core import Obj, kw_has


def kw_val(c, name):
    """'Fabricate:2' -> '2' for the first keyword with this name, or None."""
    for k in c.keywords:
        parts = k.split(":")
        if parts[0] == name:
            return parts[1:] if len(parts) > 1 else []
    return None


def _ctx(g, o):
    return {"src": o, "me": o.controller, "svars": g.ch(o).svars if o.zone == "Battlefield" else g._base_cached(o).svars}


# ============================================================================ entering and leaving
def on_etb(g, o: Obj):
    c = g.ch(o)
    me = o.controller
    for k in c.keywords:
        p = k.split(":")
        name = p[0]
        if name == "Fabricate":
            n = int(p[1]) if len(p) > 1 and p[1].isdigit() else 1
            if "creature" in c.types and (g.ai is None or g.ai.fabricate_counters(g, o, n)):
                g.add_counters(o, "P1P1", n, _ctx(g, o))
            else:
                g.create_tokens("c_1_1_a_servo", n, _ctx(g, o))
        elif name == "Modular":
            n = int(p[1]) if len(p) > 1 and p[1].isdigit() else 1
            g.add_counters(o, "P1P1", n, _ctx(g, o))
        elif name == "Vanishing":
            n = int(p[1]) if len(p) > 1 and p[1].isdigit() else 1
            g.add_counters(o, "TIME", n, _ctx(g, o))
        elif name == "Echo":
            o.chosen["echo"] = g.turn
        elif name == "Riot":
            g.effects.append({"pump": True, "ids": {o.id}, "p": 0, "t": 0, "kws": ["Haste"], "ts": g.next_ts(), "src": o, "until": "perm"})
        elif name == "Sunburst":
            n = len({u for u in (o.chosen.get("spent_colors") or "")}) or min(5, len(g.color_identity()), c.cmc)
            g.add_counters(o, "P1P1" if "creature" in c.types else "CHARGE", n, _ctx(g, o))
        elif name == "Graft":
            g.add_counters(o, "P1P1", int(p[1]) if len(p) > 1 and p[1].isdigit() else 1, _ctx(g, o))
        elif name == "Ravenous":
            x = o.xpaid or 0
            if x:
                g.add_counters(o, "P1P1", x, _ctx(g, o))
            if x >= 5:
                g.draw(me, 1)
        elif name == "For Mirrodin":
            toks = g.create_tokens("r_2_2_rebel", 1, _ctx(g, o))
            if toks:
                o.attached = toks[0].id
        elif name == "Blitz" and o.chosen.get("blitz"):
            o.temp = "sacrifice"
            g.effects.append({"pump": True, "ids": {o.id}, "p": 0, "t": 0, "kws": ["Haste"], "ts": g.next_ts(), "src": o, "until": "perm"})
        elif name == "Devour":
            n = int(p[1]) if len(p) > 1 and p[1].isdigit() else 1
            food = [x for x in g.battlefield if x.controller is me and x is not o and x.token and "creature" in g.ch(x).types]
            for x in food:
                g.sacrifice(x)
            if food:
                g.add_counters(o, "P1P1", n * len(food), _ctx(g, o))
        elif name == "Hideaway":
            n = int(p[1]) if len(p) > 1 and p[1].isdigit() else 4
            top = me.library[:n]
            if top:
                pick = g.ai.choose_cards(g, top, 1, purpose="Hand", ctx=_ctx(g, o), p={}, min_n=1) if g.ai else top[:1]
                for x in top:
                    me.library.remove(x)
                for x in top:
                    if x in pick:
                        x.zone = "Exile"
                        me.exile.append(x)
                        x.exiled_with = o.id
                        o.remembered.append(x)
                    else:
                        me.library.append(x)
        elif name == "Job select":
            toks = g.create_tokens("c_1_1_hero", 1, _ctx(g, o))
            if toks:
                o.attached = toks[0].id
        elif name == "Squad" and o.chosen.get("squad"):
            from .effects import _copy_permanent
            for _ in range(o.chosen["squad"]):
                _copy_permanent(g, {"_api": "CopyPermanent", "Defined": "Self"}, _ctx(g, o))
        elif name == "Offspring" and o.chosen.get("offspring"):
            from .effects import _copy_permanent
            made = _copy_permanent(g, {"_api": "CopyPermanent", "Defined": "Self", "SetPower": "1", "SetToughness": "1"}, _ctx(g, o))
            for t in made:
                t.chosen["offspring"] = 0
    # evolve: other creatures with evolve see this one
    if "creature" in c.types:
        for x in list(g.battlefield):
            if x is o or x.controller is not me:
                continue
            xc = g.ch(x)
            if kw_has(xc, "Evolve") and "creature" in xc.types and ((c.power or 0) > (xc.power or 0) or (c.toughness or 0) > (xc.toughness or 0)):
                g.add_counters(x, "P1P1", 1, _ctx(g, x))


def on_dies(g, o: Obj, lki):
    """After a permanent went from the battlefield to the graveyard: persist, undying, modular."""
    if lki is None:
        return
    kws = [k.split(":")[0] for k in lki.keywords]
    counters = dict(o.counters) if o.counters else getattr(o, "_last_counters", {})
    if "Modular" in kws:
        n = counters.get("P1P1", 0)
        tgts = [x for x in g.battlefield if x.controller is o.owner and "artifact" in g.ch(x).types and "creature" in g.ch(x).types]
        if n and tgts:
            g.add_counters(max(tgts, key=lambda x: g.ch(x).power or 0), "P1P1", n, _ctx(g, tgts[0]))
    if o.token or o.zone != "Graveyard":
        return
    af = next((k for k in lki.keywords if k.startswith("Afterlife")), None)
    if af:
        n = int(af.split(":")[1]) if ":" in af and af.split(":")[1].isdigit() else 1
        g.create_tokens("wb_1_1_spirit_flying", n, {"src": o, "me": o.owner, "svars": {}})
    if "Persist" in kws and not counters.get("M1M1"):
        new = g.move(o, "Battlefield")
        if new is not None:
            g.add_counters(new, "M1M1", 1, _ctx(g, new))
    elif "Undying" in kws and not counters.get("P1P1"):
        new = g.move(o, "Battlefield")
        if new is not None:
            g.add_counters(new, "P1P1", 1, _ctx(g, new))


# ============================================================================ upkeep, attacks, draws, discards
def upkeep(g):
    from . import actions as A
    me = g.me
    for o in list(g.battlefield):
        if o.controller is not me:
            continue
        c = g.ch(o)
        cu = kw_val(c, "Cumulative upkeep")
        if cu is not None:
            g.add_counters(o, "AGE", 1, _ctx(g, o))
            age = o.counters.get("AGE", 0)
            cost = A.Cost(cu[0] if cu else "0")
            mana = cost.mana * age
            if g.ai and g.ai.value(g, o) > 0.5 and (not mana or A.plan_payment(g, me, mana, o) is not None) and \
                    A.can_pay_parts(g, me, cost, o, _ctx(g, o)):
                if mana:
                    A.pay_mana(g, me, mana, o)
                for _ in range(age if cost.parts else 0):
                    A.pay_parts(g, me, cost, o, _ctx(g, o))
            else:
                g.sacrifice(o)
                continue
        ec = kw_val(c, "Echo")
        if ec is not None and o.chosen.get("echo") is not None and o.chosen["echo"] < g.turn:
            o.chosen.pop("echo")
            cost = A.Cost(ec[0] if ec else "0")
            if not (cost.mana and A.pay_mana(g, me, cost.mana, o)):
                g.sacrifice(o)
                continue
        if kw_val(c, "Vanishing") is not None:
            o.counters["TIME"] = o.counters.get("TIME", 0) - 1
            if o.counters["TIME"] <= 0:
                g.sacrifice(o)
                continue
        imp = kw_val(c, "Impending")
        if imp is not None and o.counters.get("TIME"):
            o.counters["TIME"] -= 1
    # suspended cards: remove a time counter; cast it free when the last one goes
    for o in list(me.exile):
        if o.chosen.get("suspended") and o.counters.get("TIME", 0) > 0:
            o.counters["TIME"] -= 1
            if o.counters["TIME"] <= 0:
                o.chosen.pop("suspended")
                A.cast(g, o, "free", free=True, from_effect=True)
                g.flush_triggers()
    g.bump()


def on_attack(g, o: Obj):
    c = g.ch(o)
    me = o.controller
    if kw_has(c, "Training"):
        if any(x.attacking and x is not o and (g.ch(x).power or 0) > (c.power or 0) for x in g.battlefield):
            g.add_counters(o, "P1P1", 1, _ctx(g, o))
    if kw_has(c, "Mentor"):
        lesser = [x for x in g.battlefield if x.attacking and x is not o and (g.ch(x).power or 0) < (c.power or 0)]
        if lesser:
            g.add_counters(lesser[0], "P1P1", 1, _ctx(g, o))
    fb = kw_val(c, "Firebending")
    if fb is not None:
        n = g.amount(fb[0] if fb else "1", _ctx(g, o))
        g.add_mana("R", n, None, o)
        o.chosen["firebend_mana"] = True


def on_draw(g, o: Obj, first: bool):
    """Miracle: the first card drawn in a turn can be cast for its miracle cost right away."""
    if not first:
        return
    mir = kw_val(g._base_cached(o), "Miracle")
    if mir and g.ai and g.ai.value(g, o) > 1:
        from . import actions as A
        cost = A.Cost(mir[0])
        if A.plan_payment(g, o.owner, cost.mana, o) is not None:
            A.cast(g, o, "miracle", from_effect=True)


def on_discard(g, o: Obj):
    """Madness: a discarded card with madness can be cast for its madness cost (it goes to exile first)."""
    md = kw_val(g._base_cached(o), "Madness")
    if md and g.ai and g.ai.value(g, o) > 0.5:
        from . import actions as A
        cost = A.Cost(md[0])
        if A.plan_payment(g, o.owner, cost.mana, o) is not None and o.zone == "Graveyard":
            A.cast(g, o, "madness", from_effect=True)


# ============================================================================ activated keyword abilities
def keyword_abilities(g, me, o: Obj, c) -> list:
    """(chain, cost string, key) for activated keyword abilities usable from the object's zone."""
    out = []
    z = o.zone
    for k in c.keywords:
        p = k.split(":")
        name = p[0]
        arg = p[1] if len(p) > 1 else ""
        if z == "Graveyard":
            if name == "Unearth":
                out.append(([{"_kind": "AB", "_api": "_Unearth", "SorcerySpeed": "True", "ActivationZone": "Graveyard"}], arg, ("unearth",)))
            elif name == "Eternalize":
                out.append(([{"_kind": "AB", "_api": "_Eternalize", "SorcerySpeed": "True", "ActivationZone": "Graveyard"}], arg + " ExileFromGrave<1/CARDNAME>", ("eternalize",)))
            elif name == "Embalm":
                out.append(([{"_kind": "AB", "_api": "_Embalm", "SorcerySpeed": "True", "ActivationZone": "Graveyard"}], arg + " ExileFromGrave<1/CARDNAME>", ("embalm",)))
            elif name == "Encore":
                out.append(([{"_kind": "AB", "_api": "_Encore", "SorcerySpeed": "True", "ActivationZone": "Graveyard"}], arg + " ExileFromGrave<1/CARDNAME>", ("encore",)))
        elif z == "Hand":
            if name == "Transmute":
                out.append(([{"_kind": "AB", "_api": "ChangeZone", "Origin": "Library", "Destination": "Hand", "SorcerySpeed": "True",
                              "ChangeType": f"Card.cmcEQ{c.cmc}", "ChangeNum": "1", "ActivationZone": "Hand"}],
                            arg + " Discard<1/CARDNAME>", ("transmute",)))
            elif name == "Foretell":
                out.append(([{"_kind": "AB", "_api": "_Foretell", "ActivationZone": "Hand", "PlayerTurn": "True"}], "2", ("foretell",)))
            elif name == "Plot":
                out.append(([{"_kind": "AB", "_api": "_Plot", "ActivationZone": "Hand", "SorcerySpeed": "True"}], arg, ("plot",)))
            elif name == "Suspend" and len(p) > 2:
                out.append(([{"_kind": "AB", "_api": "_Suspend", "ActivationZone": "Hand", "_n": p[1]}], p[2], ("suspend",)))
            elif name in ("Morph", "Disguise", "Megamorph"):
                out.append(([{"_kind": "AB", "_api": "_FaceDown", "ActivationZone": "Hand", "SorcerySpeed": "True"}], "3", ("morph",)))
        elif z == "Battlefield":
            if name == "Station":
                out.append(([{"_kind": "AB", "_api": "_Station", "SorcerySpeed": "True"}], "tapXType<1/Creature.Other+untapped>", ("station",)))
            elif name == "Saddle":
                out.append(([{"_kind": "AB", "_api": "_Saddle", "SorcerySpeed": "True", "_n": arg}], f"tapXType<1/Creature.Other+untapped+powerGE{arg or 1}>", ("saddle",)))
            elif name == "Reconfigure":
                out.append(([{"_kind": "AB", "_api": "Attach", "ValidTgts": "Creature.YouCtrl+Other", "SorcerySpeed": "True", "_equip": True}], arg, ("reconfigure",)))
            elif name == "Level up":
                out.append(([{"_kind": "AB", "_api": "PutCounter", "Defined": "Self", "CounterType": "LEVEL", "CounterNum": "1", "SorcerySpeed": "True"}],
                            arg, ("levelup",)))
            elif name == "Outlast":
                out.append(([{"_kind": "AB", "_api": "PutCounter", "Defined": "Self", "CounterType": "P1P1", "CounterNum": "1", "SorcerySpeed": "True"}],
                            arg + " T", ("outlast",)))
            elif name == "Class" and len(p) > 3:
                level = int(p[1]) if p[1].isdigit() else 2
                if o.class_level == level - 1:
                    out.append(([{"_kind": "AB", "_api": "_LevelUp", "SorcerySpeed": "True", "_level": level, "_grant": ":".join(p[3:])}], p[2], ("class", level)))
    if o.face_down and z == "Battlefield":
        for k in o.cd.keywords:
            p = k.split(":")
            if p[0] in ("Morph", "Disguise", "Megamorph") and len(p) > 1:
                out.append(([{"_kind": "AB", "_api": "_FaceUp", "_mega": p[0] == "Megamorph"}], p[1], ("faceup",)))
    return out


def run_keyword_api(g, p, ctx) -> bool:
    """The engine-internal abilities above. True if handled."""
    from .effects import _copy_permanent
    api = p.get("_api")
    o = ctx["src"]
    me = ctx["me"]
    if api == "_Unearth":
        new = g.move(o, "Battlefield", ctx)
        if new is not None:
            new.temp = "exile"
            g.effects.append({"pump": True, "ids": {new.id}, "p": 0, "t": 0, "kws": ["Haste"], "ts": g.next_ts(), "src": new, "until": "perm"})
    elif api in ("_Eternalize", "_Embalm"):
        made = _copy_permanent(g, {"_api": "CopyPermanent", "Defined": "Self"}, ctx)
        for t in made:
            e = {"pump": True, "ids": {t.id}, "p": 0, "t": 0, "kws": [], "ts": g.next_ts(), "src": t, "until": "perm",
                 "types": ["zombie"]}
            if api == "_Eternalize":
                e["set_pt"] = (4, 4)
            g.effects.append(e)
    elif api == "_Encore":
        for _ in g.alive_opps():
            made = _copy_permanent(g, {"_api": "CopyPermanent", "Defined": "Self", "PumpKeywords": "Haste"}, ctx)
            for t in made:
                t.temp = "sacrifice"
    elif api == "_Foretell":
        g.move(o, "Exile", ctx)
        o.chosen["foretold"] = g.turn
    elif api == "_Plot":
        g.move(o, "Exile", ctx)
        o.chosen["plotted"] = g.turn
    elif api == "_Suspend":
        g.move(o, "Exile", ctx)
        o.chosen["suspended"] = True
        o.counters["TIME"] = int(p.get("_n", "1") or 1)
    elif api == "_FaceDown":
        o.face_down = True
        g.move(o, "Battlefield", ctx)
    elif api == "_FaceUp":
        o.face_down = False
        if p.get("_mega"):
            g.add_counters(o, "P1P1", 1, ctx)
        g.bump()
        g.fire("TurnFaceUp", Card=o)
    elif api == "_Station":
        tapped = ctx.get("TappedCost") or []
        n = sum(g.ch(x).power or 0 for x in tapped)
        if n:
            g.add_counters(o, "CHARGE", n, ctx)
    elif api == "_Saddle":
        o.chosen["saddled"] = g.turn
        g.bump()
    elif api == "_LevelUp":
        from ..forge import params
        o.class_level = p["_level"]
        grant = p.get("_grant", "")
        sv = g.ch(o).svars
        for part in grant.split(" & "):
            if "$" not in part:
                continue
            key, _, names = part.partition("$")
            for n in names.strip().split(","):
                n = n.strip()
                if n not in sv:
                    continue
                if key.strip() == "AddStaticAbility":
                    g.effects.append({"statics": [dict(params(sv[n]), Affected="Card.Self", EffectZone="Battlefield")] if False else [params(sv[n])],
                                      "src": o, "ts": g.next_ts(), "until": "leaves", "svars": sv, "remembered": []})
                elif key.strip() == "AddTrigger":
                    t = params(sv[n])
                    ex = t.get("Execute")
                    t["exec"] = g._chain_of(params(sv[ex]), sv) if ex and ex in sv else []
                    t["_svars"] = sv
                    g.effects.append({"triggers": [t], "src": o, "ts": g.next_ts(), "until": "leaves", "svars": sv, "remembered": []})
                elif key.strip() == "AddAbility":
                    g.effects.append({"statics": [{"Mode": "Continuous", "AffectedDefined": "Self", "Affected": "Card.Self",
                                                   "AddAbility": n}], "src": o, "ts": g.next_ts(), "until": "leaves", "svars": sv,
                                      "remembered": []})
        g.bump()
        if o.class_level >= 2:
            g.fire("ClassLevelGained", Card=o)
    else:
        return False
    return True


def extra_cast_hows(g, o: Obj, c) -> list[str]:
    hows = []
    if o.zone == "Hand":
        if kw_val(c, "Overload") is not None:
            hows.append("overload")
        if kw_val(c, "Bestow") is not None:
            pass
    elif o.zone == "Exile":
        if o.chosen.get("foretold") is not None and o.chosen["foretold"] < g.turn and kw_val(c, "Foretell") is not None:
            hows.append("foretell")
        if o.chosen.get("plotted") is not None and o.chosen["plotted"] < g.turn:
            hows.append("plotted")
    elif o.zone == "Graveyard":
        if kw_val(c, "Harmonize") is not None:
            hows.append("harmonize")
        if kw_val(c, "Jump-start") is not None and [x for x in o.owner.hand]:
            hows.append("jumpstart")
        if kw_val(c, "Retrace") is not None and any("land" in g._base_cached(x).types for x in o.owner.hand):
            hows.append("retrace")
    if o.zone == "Hand":
        if kw_val(c, "Blitz") is not None:
            hows.append("blitz")
        if kw_val(c, "Spectacle") is not None and any(p.life_lost_turn for p in g.opps):
            hows.append("spectacle")
    return hows
