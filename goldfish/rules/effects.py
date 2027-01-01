"""What each Forge ability type does (the `SP$ X` / `AB$ X` / `DB$ X` API names)."""

from __future__ import annotations

import re

from .core import Obj, Player, Unsupported, kw_has, split_kw, COLORS
from ..forge import params

HANDLERS = {}

# ability types whose only job in a goldfish is bookkeeping, or that need an opponent's objects
NOOP = {"Cleanup", "TargetOnly", "Bookkeeping", "Regenerate", "Goad", "ChangeTargets", "Phases", "RearrangeTopOfLibrary",
        "RevealHand", "Reveal", "ReplaceToken", "ReplaceCounter", "ReplaceEffect", "ReplaceDamage", "ReplaceMana",
        "AlterAttribute", "PreventDamage", "PreventDamageAll", "Protection", "ProtectionAll", "MustBlock", "Detain",
        "Block", "Shuffle", "ChooseDirection", "Pump", "Debuff", "DebuffAll", "TapOrUntap", "PlayLandVariant",
        "ControlPlayer", "Vote", "StoreMap", "Camouflage", "Clash", "Subgame", "AssignGroup", "AnimateAll",
        "Fog", "RemoveFromCombat", "GainControlVariant", "DamageResolve", "Radiation", "Empower", "ChooseEvenOdd",
        "PermanentCreature", "PermanentNoncreature", "Nothing", "ChangeCombatants", "VillainousChoice", "Meld",
        "OpenAttraction", "EndTurn", "TimeTravel", "PutSticker", "Assimilate", "ExchangeLifeVariant", "ExchangeLife"}
NEED_OPPONENT = {"Counter", "GainControl", "Fight", "ExchangeControl", "ControlGain", "ControlExchange", "ControlSpell",
                 "CopySpellAbility", "ChangeText"}
# of these, Pump and AnimateAll have real handlers (below); the set is only a fallback list


def handler(*names):
    def deco(fn):
        for n in names:
            HANDLERS[n] = fn
        return fn
    return deco


HARMFUL = {"Destroy", "DealDamage", "LoseLife", "Discard", "Mill", "Tap", "Sacrifice", "Counter", "GainControl",
           "Fight", "Debuff", "SacrificeAll"}


def _harmful(p: dict) -> bool:
    api = p.get("_api")
    if api in HARMFUL:
        return True
    if api == "ChangeZone" and p.get("Origin") == "Battlefield" and p.get("Destination") in ("Exile", "Hand", "Library", "Graveyard"):
        return True
    if api == "Pump" and (p.get("NumAtt", "").startswith("-") or p.get("IsCurse") == "True"):
        return True
    if p.get("IsCurse") == "True":
        return True
    return False


# ============================================================================ running an ability chain
def run_ability(g, chain: list[dict], ctx: dict):
    """Resolve an ability and its sub-abilities in order (rule 608.2)."""
    g.depth += 1
    try:
        if g.depth > 40:
            g.flag(ctx["src"].name if ctx.get("src") else "?", "recursion limit")
            return
        targets = ctx.get("targets")
        for i, p in enumerate(chain):
            if g.won:
                return
            c2 = dict(ctx)
            if p.get("ValidTgts") or p.get("TargetType") or p.get("TgtPrompt") and not p.get("Defined"):
                if i == 0 and targets is not None:
                    c2["targets"] = targets
                else:
                    t = choose_targets(g, p, c2)
                    if t is None:
                        if i == 0:
                            return                           # no legal target: the ability does nothing
                        continue
                    c2["targets"] = t
                    ctx["targets"] = t if i == 0 or not ctx.get("targets") else ctx["targets"]
                ctx["parent_targets"] = c2["targets"]
            elif ctx.get("targets") is not None:
                c2["targets"] = ctx.get("targets")
            if not g.check_conditions(p, c2, "Condition") or not _cond_extra(g, p, c2):
                continue
            if p.get("UnlessCost"):
                payer = p.get("UnlessPayer", "You")
                if payer in ("You",) or payer == "Player.You":
                    from .actions import try_pay_unless
                    if try_pay_unless(g, p["UnlessCost"], c2):
                        continue
                else:
                    pass                                     # opponents never pay
            if p.get("OptionalDecider") and p.get("OptionalDecider") in ("You", "Player.You") and g.ai and \
                    not g.ai.want_optional(g, p, c2):
                continue
            api = p.get("_api")
            if api and api.startswith("_"):
                from .keywords import run_keyword_api
                run_keyword_api(g, p, c2)
                continue
            fn = HANDLERS.get(api)
            if fn is None:
                if api in NOOP:
                    _remember(g, p, c2, [])
                    continue
                if api in NEED_OPPONENT:
                    continue
                g.flag(c2["src"].name if c2.get("src") else "?", f"ability {api}")
                continue
            try:
                res = fn(g, p, c2)
            except Unsupported as e:
                g.flag(c2["src"].name if c2.get("src") else "?", str(e))
                res = None
            for k in ("sacrificed", "discarded", "x", "trig_remembered"):
                if k in c2:
                    ctx[k] = c2[k]
            if res == "stop":
                return
    finally:
        g.depth -= 1


def _cond_extra(g, p: dict, ctx) -> bool:
    if p.get("ConditionDefined") and p.get("ConditionPresent"):
        return True
    if p.get("ConditionTargetValidTargeting"):
        return True
    if p.get("ConditionManaSpent"):
        return True
    return True


def choose_targets(g, p: dict, ctx: dict):
    vt = p.get("ValidTgts") or ""
    tz = p.get("TgtZone", "Battlefield")
    mn = g.amount(p.get("TargetMin", "1"), ctx)
    mx = g.amount(p.get("TargetMax", str(mn if p.get("TargetMin") else 1)), ctx)
    if p.get("TargetMin") == "0" and not p.get("TargetMax"):
        mx = 1
    cands = []
    alts = [a.strip() for a in vt.split(",")]
    wants_players = any(a.split(".")[0] in ("Player", "Opponent", "Any", "You") for a in alts)
    if wants_players:
        for pl in g.players:
            if pl.lost:
                continue
            for a in alts:
                if a == "Any" or g.match(pl, a, ctx):
                    cands.append(pl)
                    break
    obj_alts = [("Creature,Planeswalker,Battle" if a == "Any" else a) for a in alts if a.split(".")[0] not in ("Player", "Opponent", "You")]
    if obj_alts:
        spec = ",".join(obj_alts)
        for o in g.objects(tuple(tz.split(","))):
            if g.match(o, spec, ctx):
                if kw_has(g.ch(o), "Shroud") or (o.controller is not ctx["me"] and (kw_has(g.ch(o), "Hexproof"))):
                    continue
                cands.append(o)
    if p.get("TargetUnique") or True:
        pass
    if len(cands) < mn:
        return None
    chosen = g.ai.choose_targets(g, p, cands, mn, mx, ctx, _harmful(p)) if g.ai else cands[:max(mn, 1)]
    if chosen is None or len(chosen) < mn:
        return None
    return chosen


def _remember(g, p, ctx, objs):
    src = ctx.get("src")
    if src is None:
        return
    if p.get("RememberChanged") == "True" or p.get("RememberTargets") == "True" or p.get("RememberTokens") == "True" \
            or p.get("RememberDiscarded") == "True" or p.get("RememberDestroyed") == "True" or p.get("RememberMilled") == "True" \
            or p.get("RememberRevealed") == "True" or p.get("RememberChosen") == "True" or p.get("RememberFound") == "True":
        src.remembered.extend(objs)
    if p.get("Imprint") == "True":
        src.imprinted.extend(objs)
    if p.get("RememberObjects"):
        src.remembered.extend(g.defined(p["RememberObjects"], ctx))


def objs_of(g, p, ctx, key="Defined", default="Self"):
    if p.get("ValidTgts") and ctx.get("targets") is not None:
        return [t for t in ctx["targets"]]
    d = p.get(key)
    if not d:
        d = default
    return g.defined(d, ctx) if d else []


def players_of(g, p, ctx, default="You"):
    if p.get("ValidTgts") and ctx.get("targets") is not None:
        out = [t for t in ctx["targets"] if isinstance(t, Player)]
        out += [t.controller for t in ctx["targets"] if isinstance(t, Obj) and p.get("Defined") in ("TargetedController",)]
        if out:
            return out
    d = p.get("Defined") or default
    return [x for x in g.defined(d, ctx) if isinstance(x, Player)] or ([] if p.get("Defined") else [ctx["me"]])


# ============================================================================ mana
def produced_units(g, p: dict, ctx: dict) -> list[str]:
    """Mana an ability makes, as allowed-colour strings ('R', 'WU', 'WUBRG', 'C')."""
    prod = (p.get("Produced") or "C").strip()
    amt = g.amount(p.get("Amount", "1"), ctx)
    if p.get("_api") == "ManaReflected":
        return ["WUBRG"] * max(1, amt)
    words = prod.split()
    if words[0] == "Combo":
        rest = words[1:]
        if rest and rest[0] == "ColorIdentity":
            cols = "".join(sorted(g.color_identity(), key=COLORS.index))
        elif rest and rest[0] in ("Any", "AnyDifferent"):
            cols = COLORS
        else:
            cols = "".join(x for x in rest if x in COLORS or x == "C")
        if p.get("Amount") and words and "Different" in prod:
            return [cols] * amt
        return [cols or "C"] * amt
    if prod in ("Any", "AnyDifferent"):
        return ["WUBRG"] * amt
    if prod in ("Chosen", "ChosenColor"):
        col = (ctx.get("src").chosen.get("color") if ctx.get("src") else None) or "WUBRG"
        return [col] * amt
    if prod == "Special":
        return ["WUBRG"] * amt
    out = []
    for w in words:
        if w in COLORS or w == "C":
            out.append(w)
        elif re.fullmatch(r"\d+", w):
            out += ["C"] * int(w)
    return out * amt if out else ["C"] * amt


@handler("Mana", "ManaReflected")
def _mana(g, p, ctx):
    units = produced_units(g, p, ctx)
    restrict = p.get("RestrictValid")
    for u in units:
        g.add_mana(u, 1, restrict, ctx.get("src"))
    if p.get("PersistentMana"):
        pass


# ============================================================================ zones
def _dest_args(p):
    pos = p.get("LibraryPosition")
    pos = int(pos) if pos and re.fullmatch(r"-?\d+", pos) else 0
    return {"tapped": p.get("Tapped") == "True", "position": pos, "attacking": p.get("Attacking") == "True"}


@handler("ChangeZone")
def _change_zone(g, p, ctx):
    origin = p.get("Origin", "")
    dest = p.get("Destination", "")
    me = ctx["me"]
    hidden = p.get("Hidden") == "True" or (origin.split(",")[0] in ("Library", "Hand", "Sideboard") and not p.get("ValidTgts")
                                           and not (p.get("Defined") and origin.split(",")[0] == "Hand"))
    moved = []
    if p.get("Defined") and not p.get("ValidTgts") and not p.get("ChangeType"):
        objs = [o for o in g.defined(p["Defined"], ctx) if isinstance(o, Obj)]
        if origin and origin != "Any":
            objs = [o for o in objs if o.zone in origin.split(",")]
    elif p.get("ValidTgts"):
        objs = [o for o in (ctx.get("targets") or []) if isinstance(o, Obj)]
        if origin and origin != "Any":
            objs = [o for o in objs if o.zone in origin.split(",")]
        if dest == "Battlefield" and p.get("GainControl"):
            pass
    elif hidden or p.get("ChangeType"):
        who = [x for x in g.defined(p.get("DefinedPlayer", "You"), ctx) if isinstance(x, Player)] or [me]
        who = [w for w in who if w.me]                     # an opponent searching their library does nothing here
        objs = []
        for w in who:
            pool = []
            for z in origin.split(","):
                if z in ("Library", "Hand", "Graveyard", "Exile"):
                    pool += [o for o in w.zone(z)]
            ct = p.get("ChangeType") or "Card"
            pool = [o for o in pool if g.match(o, ct, ctx, g._base_cached(o) if o.zone != "Battlefield" else None)]
            n = p.get("ChangeNum", "1")
            if n in ("All", "Any"):
                k = len(pool)
            else:
                k = g.amount(n, ctx)
            k = min(k, len(pool))
            mandatory = p.get("Mandatory") == "True" or origin != "Library"
            pick = g.ai.choose_cards(g, pool, k, purpose=("ramp" if dest == "Battlefield" and "Land" in ct else dest), ctx=ctx,
                                     p=p, min_n=k if mandatory else 0) if g.ai else pool[:k]
            objs += pick
            if "Library" in origin.split(",") and p.get("Shuffle") != "False":
                shuffle_after = True
            else:
                shuffle_after = False
            if "Library" in origin.split(","):
                g.fire("SearchedLibrary", Player=w)
        if dest == "Library" and p.get("LibraryPosition") is None and origin == "Library":
            pass
    else:
        objs = []
    for o in objs:
        if o.zone == "Stack":
            g._remove_from_stack(o)
            o.zone = "Stack"
        args = _dest_args(p)
        if dest == "Exile" and ctx.get("src") is not None and p.get("ExiledWithSource", "True") != "False":
            o.exiled_with = ctx["src"].id
        if dest == "Battlefield":
            new = g.move(o, "Battlefield", ctx, tapped=args["tapped"], attacking=args["attacking"],
                         gain_control=me if p.get("GainControl") else None)
            if new is not None:
                if p.get("AtEOT"):
                    new.temp = p["AtEOT"].lower()
                if p.get("WithCountersType"):
                    g.add_counters(new, p["WithCountersType"], g.amount(p.get("WithCountersAmount", "1"), ctx), ctx)
                if p.get("AttachedTo"):
                    tgt = g.defined(p["AttachedTo"], ctx)
                    if tgt and isinstance(tgt[0], Obj):
                        new.attached = tgt[0].id
                moved.append(new)
        elif dest:
            new = g.move(o, dest, ctx, position=args["position"])
            if new is not None:
                moved.append(new)
    if hidden and "Library" in origin.split(",") and p.get("Shuffle") != "False":
        g.rng.shuffle(me.library)
    _remember(g, p, ctx, moved)
    if p.get("RememberChanged") == "True" and ctx.get("remembered") is not None:
        ctx["remembered"].extend(moved)
    return moved


@handler("ChangeZoneAll")
def _change_zone_all(g, p, ctx):
    origin = p.get("Origin", "Battlefield")
    dest = p.get("Destination", "Graveyard")
    ct = p.get("ChangeType") or "Card"
    objs = [o for o in g.objects(tuple(origin.split(","))) if g.match(o, ct, ctx, None if o.zone in ("Battlefield", "Stack") else g._base_cached(o))]
    if p.get("Defined"):
        who = [x for x in g.defined(p["Defined"], ctx) if isinstance(x, Player)]
        objs = [o for o in objs if o.owner in who or o.controller in who]
    moved = []
    for o in objs:
        new = g.move(o, dest, ctx, tapped=p.get("Tapped") == "True", position=int(p.get("LibraryPosition", "0") or 0))
        if new is not None:
            moved.append(new)
    if origin.startswith("Library") or p.get("Shuffle") == "True":
        g.rng.shuffle(ctx["me"].library)
    _remember(g, p, ctx, moved)


@handler("Draw")
def _draw(g, p, ctx):
    n = g.amount(p.get("NumCards", "1"), ctx)
    for pl in players_of(g, p, ctx):
        if pl.me:
            g.draw(pl, n, ctx)


@handler("Mill")
def _mill(g, p, ctx):
    n = g.amount(p.get("NumCards", "1"), ctx)
    out = []
    for pl in players_of(g, p, ctx):
        if pl.me:
            for _ in range(n):
                if not pl.library:
                    break
                o = pl.library[0]
                g.move(o, p.get("Destination", "Graveyard"), ctx)
                out.append(o)
        else:
            pl.counters["milled"] = pl.counters.get("milled", 0) + n
            if pl.counters["milled"] >= g.opp_library:
                pl.lost = True
                g.bump()
    _remember(g, p, ctx, out)


@handler("Discard")
def _discard(g, p, ctx):
    mode = p.get("Mode", "TgtChoose")
    out = []
    for pl in players_of(g, p, ctx):
        if not pl.me:
            continue
        if mode == "Hand":
            cards = list(pl.hand)
        else:
            n = g.amount(p.get("NumCards", "1"), ctx)
            valid = p.get("DiscardValid")
            pool = [o for o in pl.hand if not valid or g.match(o, valid, ctx, g._base_cached(o))]
            if mode == "Random":
                g.rng.shuffle(pool)
                cards = pool[:n]
            else:
                cards = g.ai.choose_discard(g, pool, n) if g.ai else pool[:n]
        for o in cards:
            g.move(o, "Graveyard", ctx)
            g.fire("Discarded", Card=o)
            out.append(o)
            from .keywords import on_discard
            on_discard(g, o)
    ctx["discarded"] = out
    _remember(g, p, ctx, out)


@handler("Dig")
def _dig(g, p, ctx):
    me = ctx["me"]
    who = [x for x in g.defined(p.get("Defined", "You"), ctx) if isinstance(x, Player)] or [me]
    if not who[0].me:
        return
    lib = me.library
    n = g.amount(p.get("DigNum", "1"), ctx)
    top = lib[:n]
    if not top:
        return
    cn = p.get("ChangeNum", "1")
    valid = p.get("ChangeValid") or "Card"
    pool = [o for o in top if g.match(o, valid, ctx, g._base_cached(o))]
    if cn == "All":
        k = len(pool)
    elif cn == "Any":
        k = len(pool)
    else:
        k = min(g.amount(cn, ctx), len(pool))
    optional = p.get("Optional") == "True" or cn == "Any"
    dz = p.get("DestinationZone", "Hand")
    if cn in ("All",) or p.get("NoMove") == "True":
        chosen = pool if cn == "All" else []
    else:
        chosen = g.ai.choose_cards(g, pool, k, purpose=dz, ctx=ctx, p=p, min_n=0 if optional else k) if g.ai else pool[:k]
    rest = [o for o in top if o not in chosen]
    moved = []
    pos = int(p.get("LibraryPosition", "0") or 0) if re.fullmatch(r"-?\d+", p.get("LibraryPosition", "0") or "0") else 0
    for o in chosen:
        if dz == "Library":
            lib.remove(o)
            lib.insert(0 if pos == 0 else len(lib), o) if pos in (0, -1) else lib.insert(pos, o)
            moved.append(o)
        else:
            new = g.move(o, dz, ctx, tapped=p.get("Tapped") == "True")
            if new is not None:
                moved.append(new)
    dz2 = p.get("DestinationZone2", "Library")
    pos2 = int(p.get("LibraryPosition2", "-1") or -1)
    if p.get("RestRandomOrder") == "True":
        g.rng.shuffle(rest)
    for o in rest:
        if dz2 == "Library":
            if o in lib:
                lib.remove(o)
                if pos2 == -1:
                    lib.append(o)
                else:
                    lib.insert(0, o)
        else:
            g.move(o, dz2, ctx)
    if dz == "Hand" and p.get("RememberChanged") != "True":
        pass
    _remember(g, p, ctx, moved)
    g.bump()


@handler("DigUntil")
def _dig_until(g, p, ctx):
    me = ctx["me"]
    valid = p.get("Valid") or "Card"
    need = g.amount(p.get("Amount", "1"), ctx)
    found, revealed = [], []
    while me.library and len(found) < need:
        o = me.library[0]
        if g.match(o, valid, ctx, g._base_cached(o)):
            found.append(o)
        else:
            revealed.append(o)
        me.library.pop(0)
        o.zone = "Limbo"
    fd = p.get("FoundDestination", "Hand")
    rd = p.get("RevealedDestination", "Graveyard")
    moved = []
    for o in found:
        o.zone = "Library"
        me.library.insert(0, o)
        new = g.move(o, fd, ctx, tapped=p.get("FoundTapped") == "True") if fd != "Library" else o
        if new is not None:
            moved.append(new)
    for o in revealed:
        o.zone = "Library"
        me.library.insert(0, o)
        if rd == "Library":
            me.library.remove(o)
            me.library.append(o)
        else:
            g.move(o, rd, ctx)
    if p.get("Shuffle") == "True":
        g.rng.shuffle(me.library)
    _remember(g, p, ctx, moved)


@handler("Scry", "Surveil")
def _scry(g, p, ctx):
    me = ctx["me"]
    n = g.amount(p.get("ScryNum") or p.get("Amount") or "1", ctx)
    top = me.library[:n]
    keep, away = g.ai.scry(g, top) if g.ai else (top, [])
    for o in top:
        me.library.remove(o)
    for o in reversed(keep):
        me.library.insert(0, o)
    for o in away:
        if p["_api"] == "Surveil":
            o.zone = "Library"
            me.library.insert(0, o)
            g.move(o, "Graveyard", ctx)
        else:
            me.library.append(o)
    if p["_api"] == "Surveil":
        g.fire("Surveil", Player=me)
    g.bump()


@handler("PeekAndReveal")
def _peek(g, p, ctx):
    me = ctx["me"]
    n = g.amount(p.get("PeekAmount", "1"), ctx)
    top = me.library[:n]
    if p.get("RememberRevealed") == "True" or p.get("RememberPeeked") == "True":
        ctx["src"].remembered.extend(top)


# ============================================================================ tokens and counters
@handler("Token")
def _token(g, p, ctx):
    owner = [x for x in g.defined(p.get("TokenOwner", "You"), ctx) if isinstance(x, Player)] or [ctx["me"]]
    made = []
    for script in (p.get("TokenScript") or "").split(","):
        script = script.strip()
        if not script:
            continue
        n = g.amount(p.get("TokenAmount", "1"), ctx)
        kws = split_kw(p.get("PumpKeywords", "")) if p.get("PumpKeywords") else None
        counters = {p["WithCountersType"]: g.amount(p.get("WithCountersAmount", "1"), ctx)} if p.get("WithCountersType") else None
        for ow in owner:
            if not ow.me:
                continue                                     # opponents' tokens don't matter here
            toks = g.create_tokens(script, n, ctx, tapped=p.get("TokenTapped") == "True",
                                   attacking=p.get("TokenAttacking") == "True", owner=ow, pump_kws=kws, counters=counters)
            for t in toks:
                if p.get("AtEOT"):
                    t.temp = p["AtEOT"].lower()
                if p.get("TokenAttacking") == "True":
                    t.defending = g.ai.pick_defender(g) if g.ai else (g.alive_opps() or [None])[0]
            made += toks
    if p.get("RememberTokens") == "True":
        ctx["src"].remembered.extend(made)
    if p.get("ImprintTokens") == "True":
        ctx["src"].imprinted.extend(made)
    _remember(g, dict(p, RememberTokens="False"), ctx, made)
    return made


@handler("Investigate")
def _investigate(g, p, ctx):
    g.create_tokens("c_a_clue_draw", g.amount(p.get("Num", "1"), ctx), ctx)


@handler("Amass")
def _amass(g, p, ctx):
    n = g.amount(p.get("Num", "1"), ctx)
    army = [o for o in g.battlefield if o.controller is ctx["me"] and "army" in g.ch(o).subtypes]
    if not army:
        kind = (p.get("Type") or "Zombie").lower()
        army = g.create_tokens(f"b_0_0_{kind}_army", 1, ctx)
    if army:
        g.add_counters(army[0], "P1P1", n, ctx)


@handler("PutCounter")
def _put_counter(g, p, ctx):
    kind = p.get("CounterType", "P1P1")
    n = g.amount(p.get("CounterNum", "1"), ctx)
    etb = ctx.get("etb")
    for o in objs_of(g, p, ctx):
        if isinstance(o, Player):
            if kind == "POISON" and not o.me:
                o.poison += n
            elif o.me:
                if kind == "ENERGY":
                    o.energy += n
                o.counters[kind] = o.counters.get(kind, 0) + n
            g.bump()
            continue
        if etb is not None and p.get("ETB") == "True" and o is ctx.get("src"):
            etb["counters"][kind] = etb["counters"].get(kind, 0) + g._replace_counter(o, kind, n)
            continue
        if o.zone == "Battlefield":
            g.add_counters(o, kind, n, ctx)


@handler("PutCounterAll")
def _put_counter_all(g, p, ctx):
    kind = p.get("CounterType", "P1P1")
    n = g.amount(p.get("CounterNum", "1"), ctx)
    for o in [o for o in g.battlefield if g.match(o, p.get("ValidCards", "Card"), ctx)]:
        g.add_counters(o, kind, n, ctx)


@handler("RemoveCounter", "RemoveCounterAll")
def _remove_counter(g, p, ctx):
    kind = p.get("CounterType", "P1P1")
    n = p.get("CounterNum", "1")
    objs = objs_of(g, p, ctx) if p["_api"] == "RemoveCounter" else [o for o in g.battlefield if g.match(o, p.get("ValidCards", "Card"), ctx)]
    for o in objs:
        if isinstance(o, Obj):
            k = o.counters.get(kind, 0) if n == "All" else g.amount(n, ctx)
            o.counters[kind] = max(0, o.counters.get(kind, 0) - k)
    g.bump()


@handler("Proliferate")
def _proliferate(g, p, ctx):
    me = ctx["me"]
    for o in list(g.battlefield):
        if o.controller is me and o.counters:
            for k in list(o.counters):
                if o.counters[k] > 0 and k != "M1M1":
                    g.add_counters(o, k, 1, ctx)
    for op in g.alive_opps():
        if op.poison > 0:
            op.poison += 1
    if me.energy:
        me.energy += 1
    g.bump()


# ============================================================================ damage and life
@handler("DealDamage")
def _deal_damage(g, p, ctx):
    n = g.amount(p.get("NumDmg", "0"), ctx)
    srcs = g.defined(p["DamageSource"], ctx) if p.get("DamageSource") else [ctx["src"]]
    src = srcs[0] if srcs and isinstance(srcs[0], Obj) else ctx["src"]
    if p.get("ValidTgts"):
        tgts = ctx.get("targets") or []
    else:
        tgts = g.defined(p.get("Defined", "TargetedPlayer"), ctx)
    div = p.get("DividedAsYouChoose")
    if div and tgts:
        per = n // len(tgts)
        for t in tgts:
            g.damage(src, t, per, ctx=ctx)
        return
    for t in tgts:
        g.damage(src, t, n, ctx=ctx)


@handler("DamageAll")
def _damage_all(g, p, ctx):
    n = g.amount(p.get("NumDmg", "0"), ctx)
    src = ctx["src"]
    if p.get("ValidCards"):
        for o in [o for o in g.battlefield if g.match(o, p["ValidCards"], ctx)]:
            g.damage(src, o, n, ctx=ctx)
    if p.get("ValidPlayers"):
        for pl in [pl for pl in g.players if not pl.lost and g.match(pl, p["ValidPlayers"], ctx)]:
            g.damage(src, pl, n, ctx=ctx)


@handler("GainLife")
def _gain_life(g, p, ctx):
    n = g.amount(p.get("LifeAmount", "0"), ctx)
    for pl in players_of(g, p, ctx):
        g.gain_life(pl, n)


@handler("LoseLife")
def _lose_life(g, p, ctx):
    n = g.amount(p.get("LifeAmount", "0"), ctx)
    for pl in players_of(g, p, ctx):
        g.lose_life(pl, n)
        if not pl.me:
            g.dmg_dealt_turn += n
            g.total_damage += n


@handler("SetLife")
def _set_life(g, p, ctx):
    n = g.amount(p.get("LifeAmount", "0"), ctx)
    for pl in players_of(g, p, ctx):
        pl.life = n
    g.bump()


@handler("WinsGame")
def _wins(g, p, ctx):
    for pl in g.defined(p.get("Defined", "You"), ctx):
        if isinstance(pl, Player) and pl.me:
            g.win(f"{ctx['src'].name} wins the game")
            return "stop"


@handler("LosesGame")
def _loses(g, p, ctx):
    for pl in g.defined(p.get("Defined", "TargetedPlayer"), ctx):
        if isinstance(pl, Player):
            pl.lost = True
    g.bump()
    g.sba()


# ============================================================================ pumps, animation, effects
def _until(p, default="eot"):
    d = p.get("Duration", "")
    return {"Permanent": "perm", "UntilEndOfCombat": "combat", "UntilYourNextTurn": "next", "UntilHostLeavesPlay": "leaves",
            "UntilLoseControlOfHost": "leaves", "UntilUntaps": "perm", "UntilHostLeavesPlayOrEOT": "eot"}.get(d, default)


@handler("Pump")
def _pump(g, p, ctx):
    objs = [o for o in objs_of(g, p, ctx) if isinstance(o, Obj) and o.zone == "Battlefield"]
    if not objs:
        return
    a = g.amount(p.get("NumAtt", "0"), ctx)
    d = g.amount(p.get("NumDef", "0"), ctx)
    kws = split_kw(p.get("KW", "")) if p.get("KW") else []
    g.effects.append({"pump": True, "ids": {o.id for o in objs}, "p": a, "t": d, "kws": kws, "ts": g.next_ts(),
                      "src": ctx["src"], "until": _until(p)})
    g.bump()


@handler("PumpAll")
def _pump_all(g, p, ctx):
    objs = [o for o in g.battlefield if g.match(o, p.get("ValidCards", "Creature"), ctx)]
    if not objs:
        return
    a = g.amount(p.get("NumAtt", "0"), ctx)
    d = g.amount(p.get("NumDef", "0"), ctx)
    kws = split_kw(p.get("KW", "")) if p.get("KW") else []
    g.effects.append({"pump": True, "ids": {o.id for o in objs}, "p": a, "t": d, "kws": kws, "ts": g.next_ts(),
                      "src": ctx["src"], "until": _until(p)})
    g.bump()


@handler("Animate")
def _animate(g, p, ctx):
    objs = [o for o in objs_of(g, p, ctx) if isinstance(o, Obj) and o.zone == "Battlefield"]
    if not objs:
        return
    types = [t.strip().lower() for t in re.split(r"[,&]", p.get("Types", "")) if t.strip()]
    pw = p.get("Power")
    tg = p.get("Toughness")
    set_pt = (g.amount(pw, ctx), g.amount(tg, ctx)) if pw is not None and tg is not None else None
    kws = split_kw(p.get("Keywords", "")) if p.get("Keywords") else []
    e = {"pump": True, "ids": {o.id for o in objs}, "p": 0, "t": 0, "kws": kws, "ts": g.next_ts(), "src": ctx["src"],
         "until": _until(p), "types": types, "set_pt": set_pt}
    if p.get("RemoveCardTypes") == "True":
        e["remove_types"] = ["artifact", "enchantment", "land", "planeswalker"]
    g.effects.append(e)
    g.bump()


@handler("AnimateAll")
def _animate_all(g, p, ctx):
    objs = [o for o in g.battlefield if g.match(o, p.get("ValidCards", "Card"), ctx)]
    if objs:
        _animate(g, dict(p, Defined="__none__"), dict(ctx, _objs=objs)) if False else None
        types = [t.strip().lower() for t in re.split(r"[,&]", p.get("Types", "")) if t.strip()]
        pw, tg = p.get("Power"), p.get("Toughness")
        g.effects.append({"pump": True, "ids": {o.id for o in objs}, "p": 0, "t": 0, "ts": g.next_ts(), "src": ctx["src"],
                          "kws": split_kw(p.get("Keywords", "")) if p.get("Keywords") else [], "until": _until(p),
                          "types": types, "set_pt": (g.amount(pw, ctx), g.amount(tg, ctx)) if pw and tg else None})
        g.bump()


@handler("Effect")
def _effect(g, p, ctx):
    src = ctx["src"]
    sv = dict(ctx.get("svars") or {})
    statics = [params(sv[n]) for n in (p.get("StaticAbilities") or "").split(",") if n.strip() in sv]
    trigs = []
    for n in (p.get("Triggers") or "").split(","):
        n = n.strip()
        if n in sv:
            t = params(sv[n])
            ex = t.get("Execute")
            t["exec"] = g._chain_of(params(sv[ex]), sv) if ex and ex in sv else []
            t["_svars"] = sv
            trigs.append(t)
    repls = []
    for n in (p.get("ReplacementEffects") or "").split(","):
        n = n.strip()
        if n in sv:
            r = params(sv[n])
            ex = r.get("ReplaceWith")
            r["exec"] = g._chain_of(params(sv[ex]), sv) if ex and ex in sv else []
            repls.append(r)
    rem = []
    if p.get("RememberObjects"):
        rem = g.defined(p["RememberObjects"], ctx)
    e = {"statics": statics, "triggers": trigs, "replacements": repls, "svars": sv, "src": src, "ts": g.next_ts(),
         "until": _until(p), "remembered": rem}
    if repls:
        holder = _EffectHolder(g, src, repls, sv)
        e["holder"] = holder
    g.effects.append(e)
    for r in repls:
        if r.get("Event") in ("Moved", "CreateToken", "AddCounter", "DamageDone", "Draw"):
            pass
    g.bump()


class _EffectHolder:
    def __init__(self, g, src, repls, sv):
        self.src, self.repls, self.sv = src, repls, sv


@handler("Destroy")
def _destroy(g, p, ctx):
    for o in objs_of(g, p, ctx):
        if isinstance(o, Obj):
            g.destroy(o, ctx)


@handler("DestroyAll")
def _destroy_all(g, p, ctx):
    for o in [o for o in g.battlefield if g.match(o, p.get("ValidCards", "Card"), ctx)]:
        g.destroy(o, ctx)


@handler("Sacrifice")
def _sacrifice(g, p, ctx):
    valid = p.get("SacValid", "Self")
    players = [x for x in g.defined(p.get("Defined", "You"), ctx) if isinstance(x, Player)]
    out = []
    if valid in ("Self", "Card.Self", "CARDNAME"):
        if ctx["src"].zone == "Battlefield" and ctx["src"].controller.me:
            out.append(ctx["src"])
            g.sacrifice(ctx["src"], ctx)
    else:
        for pl in players:
            if not pl.me:
                continue
            n = g.amount(p.get("Amount", "1"), ctx)
            pool = [o for o in g.battlefield if o.controller is pl and g.match(o, valid, ctx)]
            pick = g.ai.choose_sacrifice(g, pool, n, ctx) if g.ai else pool[:n]
            for o in pick:
                out.append(o)
                g.sacrifice(o, ctx)
    ctx["sacrificed"] = out
    _remember(g, p, ctx, out)


@handler("SacrificeAll")
def _sacrifice_all(g, p, ctx):
    for o in [o for o in g.battlefield if g.match(o, p.get("ValidCards", "Card"), ctx)]:
        g.sacrifice(o, ctx)


@handler("Tap", "Untap")
def _tap(g, p, ctx):
    tap = p["_api"] == "Tap"
    if p.get("UntapType") or p.get("TapType"):
        spec = p.get("UntapType") or p.get("TapType")
        n = g.amount(p.get("Amount", "1"), ctx)
        pool = [o for o in g.battlefield if o.controller is ctx["me"] and o.tapped != tap and g.match(o, spec, ctx)]
        for o in pool[:n]:
            o.tapped = tap
        g.bump()
        return
    etb = ctx.get("etb")
    for o in objs_of(g, p, ctx):
        if not isinstance(o, Obj):
            continue
        if etb is not None and p.get("ETB") == "True" and o is ctx.get("src"):
            etb["tapped"] = tap
            continue
        if o.zone == "Battlefield":
            o.tapped = tap
            if not tap:
                g.fire("Untaps", Card=o)
    g.bump()


@handler("TapAll", "UntapAll")
def _tap_all(g, p, ctx):
    tap = p["_api"] == "TapAll"
    for o in [o for o in g.battlefield if g.match(o, p.get("ValidCards", "Card"), ctx)]:
        o.tapped = tap
    g.bump()


# ============================================================================ choices
@handler("Charm")
def _charm(g, p, ctx):
    names = [n.strip() for n in (p.get("Choices") or "").split(",") if n.strip()]
    sv = ctx.get("svars") or {}
    opts = [(n, g._chain_of(params(sv[n]), sv)) for n in names if n in sv]
    k = g.amount(p.get("CharmNum", "1"), ctx)
    src = ctx["src"]
    kws = [x.split(":") for x in g._base_cached(src).keywords]
    extra = next((x for x in kws if x[0] in ("Spree", "Escalate", "Entwine", "Tiered", "Strive")), None)
    if extra and g.ai:
        # modes with their own costs (spree, tiered, escalate, entwine): take every mode worth its cost we can pay
        from . import actions as A
        ranked = g.ai.choose_modes(g, opts, len(opts), ctx)
        if extra[0] == "Tiered":
            ranked = ranked[:1]
        picks = []
        for i, (n, ch) in enumerate(ranked):
            mc = ch[0].get("ModeCost")
            add = A.Cost(mc).mana if mc else (A.Cost(extra[1]).mana if len(extra) > 1 and picks else [])
            if extra[0] == "Entwine" and picks and len(extra) > 1:
                add = A.Cost(extra[1]).mana if len(picks) == 1 else []
            if picks and g.ai.value_of_chain(g, ch, ctx) <= 0.3:
                continue
            if add and not A.pay_mana(g, ctx["me"], add, src):
                continue
            picks.append((n, ch))
        picks = picks or ranked[:1]
    else:
        picks = g.ai.choose_modes(g, opts, k, ctx) if g.ai else opts[:k]
    for n, ch in picks:
        run_ability(g, ch, dict(ctx, targets=None))


@handler("GenericChoice")
def _generic_choice(g, p, ctx):
    names = [n.strip() for n in (p.get("Choices") or "").split(",") if n.strip()]
    sv = ctx.get("svars") or {}
    opts = [(n, g._chain_of(params(sv[n]), sv)) for n in names if n in sv]
    if not opts:
        return
    pick = g.ai.choose_modes(g, opts, 1, ctx) if g.ai else opts[:1]
    for n, ch in pick:
        run_ability(g, ch, dict(ctx, targets=None))


@handler("Branch")
def _branch(g, p, ctx):
    sv = ctx.get("svars") or {}
    v = g.amount(p.get("BranchConditionSVar", "0"), ctx)
    from .core import compare
    ok = compare(v, p.get("BranchConditionSVarCompare", "GE1"), g, ctx)
    name = p.get("TrueSubAbility") if ok else p.get("FalseSubAbility")
    if name and name in sv:
        run_ability(g, g._chain_of(params(sv[name]), sv), ctx)


@handler("NameCard")
def _name_card(g, p, ctx):
    ctx["src"].chosen["name"] = g.ai.name_card(g, p, ctx) if g.ai else ""


@handler("ChooseType")
def _choose_type(g, p, ctx):
    ctx["src"].chosen["type"] = g.ai.choose_type(g, p, ctx) if g.ai else "Human"
    g.bump()


@handler("ChooseColor")
def _choose_color(g, p, ctx):
    ctx["src"].chosen["color"] = g.ai.choose_color(g, p, ctx) if g.ai else "G"
    g.bump()


@handler("ChooseNumber")
def _choose_number(g, p, ctx):
    ctx["src"].chosen["number"] = g.amount(p.get("Max", "1"), ctx)


@handler("ChoosePlayer")
def _choose_player(g, p, ctx):
    ctx["src"].chosen["player"] = (g.alive_opps() or [ctx["me"]])[0]


@handler("ChooseCard")
def _choose_card(g, p, ctx):
    zone = p.get("ChoiceZone", "Battlefield")
    pool = [o for o in g.objects(tuple(zone.split(","))) if g.match(o, p.get("Choices", "Card"), ctx)]
    n = g.amount(p.get("Amount", "1"), ctx)
    pick = g.ai.choose_cards(g, pool, min(n, len(pool)), purpose="choose", ctx=ctx, p=p, min_n=0) if g.ai else pool[:n]
    if pick:
        ctx["src"].chosen["card"] = pick[0]
    if p.get("RememberChosen") == "True":
        ctx["src"].remembered.extend(pick)


@handler("StoreSVar")
def _store_svar(g, p, ctx):
    name = p.get("SVar")
    if not name:
        return
    t = p.get("Type", "Number")
    expr = p.get("Expression", "0")
    if t == "Count":
        v = g.count("Count$" + expr, ctx)
    elif t == "CountSVar" or t == "Calculate":
        v = g.amount(expr.split("/")[0], ctx)
    else:
        v = g.amount(expr, ctx)
    ctx.setdefault("svars", {})[name] = f"Number${v}"
    src = ctx.get("src")
    if src is not None:
        g._base_cached(src).svars[name] = f"Number${v}"


# ============================================================================ copies, casting, turns
@handler("CopyPermanent")
def _copy_permanent(g, p, ctx):
    if p.get("ValidTgts"):
        objs = [o for o in (ctx.get("targets") or []) if isinstance(o, Obj)]
    elif p.get("Defined"):
        objs = [o for o in g.defined(p["Defined"], ctx) if isinstance(o, Obj)]
    elif p.get("Choices"):
        pool = [o for o in g.battlefield if g.match(o, p["Choices"], ctx)]
        objs = g.ai.choose_cards(g, pool, 1, purpose="copy", ctx=ctx, p=p, min_n=0) if g.ai else pool[:1]
    else:
        objs = []
    n = g.amount(p.get("NumCopies", "1"), ctx)
    if len(g.battlefield) > 300:
        return []
    made = []
    for o in objs:
        base = o.copy_of or o.cd
        for _ in range(g._replace_tokens(n, ctx["me"], base)):
            t = Obj(g, base, ctx["me"], "None", token=True)
            t.copy_of = None
            if p.get("NonLegendary") == "True" or p.get("AddTypes") or p.get("SetPower"):
                kws = []
                e = {"pump": True, "ids": {t.id}, "p": 0, "t": 0, "kws": kws, "ts": g.next_ts(), "src": t, "until": "perm",
                     "types": [x.lower() for x in (p.get("AddTypes") or "").split(" & ") if x]}
                if p.get("SetPower"):
                    e["set_pt"] = (g.amount(p["SetPower"], ctx), g.amount(p.get("SetToughness", p["SetPower"]), ctx))
                g.effects.append(e)
            if p.get("NonLegendary") == "True":
                t.chosen["nonlegendary"] = True
            g.move(t, "Battlefield", ctx, tapped=p.get("TokenTapped") == "True", attacking=p.get("TokenAttacking") == "True")
            if p.get("PumpKeywords"):
                g.effects.append({"pump": True, "ids": {t.id}, "p": 0, "t": 0, "kws": split_kw(p["PumpKeywords"]),
                                  "ts": g.next_ts(), "src": t, "until": _until(p, "perm") if p.get("PumpDuration") else "perm"})
            if p.get("AddKeywords"):
                g.effects.append({"pump": True, "ids": {t.id}, "p": 0, "t": 0, "kws": split_kw(p["AddKeywords"]),
                                  "ts": g.next_ts(), "src": t, "until": "perm"})
            if p.get("AtEOT"):
                t.temp = p["AtEOT"].lower()
            if p.get("TokenAttacking") == "True":
                t.defending = g.ai.pick_defender(g) if g.ai else None
            made.append(t)
            g.fire("TokenCreated", Card=t)
    if p.get("RememberCopied") == "True" or p.get("RememberTokens") == "True":
        ctx["src"].remembered.extend(made)
    return made


@handler("Clone")
def _clone(g, p, ctx):
    target = [o for o in g.defined(p.get("Defined", "Self"), ctx) if isinstance(o, Obj)] or [ctx["src"]]
    if p.get("Choices"):
        pool = [o for o in g.battlefield if g.match(o, p["Choices"], ctx) and o is not ctx["src"]]
        pick = g.ai.choose_cards(g, pool, 1, purpose="copy", ctx=ctx, p=p, min_n=0) if g.ai else pool[:1]
    else:
        pick = [o for o in (ctx.get("targets") or []) if isinstance(o, Obj)]
    if not pick:
        return
    for t in target:
        t.copy_of = pick[0].copy_of or pick[0].cd
        if p.get("AddTypes"):
            g.effects.append({"pump": True, "ids": {t.id}, "p": 0, "t": 0, "kws": [], "ts": g.next_ts(), "src": t, "until": "perm",
                              "types": [x.lower() for x in p["AddTypes"].split(" & ")]})
    g.bump()


@handler("Play")
def _play(g, p, ctx):
    from .actions import cast
    if p.get("Defined"):
        cands = [o for o in g.defined(p["Defined"], ctx) if isinstance(o, Obj)]
    else:
        zone = p.get("ValidZone", "Hand")
        cands = [o for o in g.objects(tuple(zone.split(",")), ctx["me"]) if g.match(o, p.get("Valid", "Card"), ctx, g._base_cached(o))]
        if p.get("ValidSA"):
            pass
    amt = g.amount(p.get("Amount", "1"), ctx) if p.get("Amount") not in ("All",) else len(cands)
    free = p.get("WithoutManaCost") == "True"
    done = 0
    for o in (g.ai.order_play(g, cands) if g.ai else cands):
        if done >= amt:
            break
        if "land" in g._base_cached(o).types:
            if g.lands_played < g.land_drops or p.get("PlayLand") or True:
                from .actions import play_land
                play_land(g, o, free_drop=True)
                done += 1
            continue
        if p.get("Optional") == "True" and g.ai and not g.ai.want_free_cast(g, o):
            continue
        if cast(g, o, free=free, from_effect=True):
            done += 1


@handler("AddPhase")
def _add_phase(g, p, ctx):
    ph = p.get("ExtraPhase", "Combat")
    if "Combat" in ph or "BeginCombat" in ph:
        g.extra_combats += g.amount(p.get("NumPhases", "1"), ctx)
        if p.get("FollowedBy"):
            g.extra_main_after_combat = True
    else:
        g.flag(ctx["src"].name, f"extra phase {ph}")


@handler("AddTurn")
def _add_turn(g, p, ctx):
    for pl in g.defined(p.get("Defined", "You"), ctx):
        if isinstance(pl, Player) and pl.me:
            g.extra_turns += g.amount(p.get("NumTurns", "1"), ctx)


@handler("Repeat")
def _repeat(g, p, ctx):
    sv = ctx.get("svars") or {}
    name = p.get("RepeatSubAbility")
    if not name or name not in sv:
        return
    ch = g._chain_of(params(sv[name]), sv)
    if p.get("RepeatOptional") == "True":
        n = 0
        while n < 200 and (g.ai.want_repeat(g, p, ctx, n) if g.ai else n < 1) and not g.won:
            run_ability(g, ch, dict(ctx, targets=None))
            n += 1
            g.sba()
            if ctx["me"].lost:
                break
    else:
        k = g.amount(p.get("RepeatCount", "1"), ctx)
        for _ in range(min(k, 500)):
            run_ability(g, ch, dict(ctx, targets=None))


@handler("RepeatEach")
def _repeat_each(g, p, ctx):
    sv = ctx.get("svars") or {}
    name = p.get("RepeatSubAbility")
    if not name or name not in sv:
        return
    ch = g._chain_of(params(sv[name]), sv)
    items = []
    if p.get("RepeatPlayers"):
        items = [x for x in g.defined(p["RepeatPlayers"], ctx) if isinstance(x, Player)] if p["RepeatPlayers"] not in ("Player",) else \
            [pl for pl in g.players if not pl.lost]
        if p["RepeatPlayers"] == "Opponent" or p["RepeatPlayers"] == "Player.Opponent":
            items = g.alive_opps()
    elif p.get("RepeatCards"):
        zone = p.get("RepeatZone", "Battlefield")
        items = [o for o in g.objects(tuple(zone.split(","))) if g.match(o, p["RepeatCards"], ctx)]
    elif p.get("DefinedCards"):
        items = g.defined(p["DefinedCards"], ctx)
    for it in items[:200]:
        src = ctx["src"]
        old = list(src.remembered)
        src.remembered = [it]
        c2 = dict(ctx, targets=None, remembered=None)
        run_ability(g, ch, c2)
        src.remembered = old


@handler("DelayedTrigger")
def _delayed(g, p, ctx):
    sv = ctx.get("svars") or {}
    ex = p.get("Execute")
    if not ex or ex not in sv:
        return
    t = {k: v for k, v in p.items() if not k.startswith("_")}
    chain = g._chain_of(params(sv[ex]), sv)
    rem = g.defined(p["RememberObjects"], ctx) if p.get("RememberObjects") else list(ctx["src"].remembered)
    g.delayed.append({"t": t, "src": ctx["src"], "me": ctx["me"], "svars": sv, "chain": chain, "remembered": rem})


@handler("ImmediateTrigger")
def _immediate(g, p, ctx):
    sv = ctx.get("svars") or {}
    ex = p.get("Execute")
    if p.get("Cost") and p.get("_kind") == "AB":
        from .actions import try_pay_unless
        if not try_pay_unless(g, p["Cost"], ctx, optional=True):
            return
    if ex and ex in sv:
        g.pending.append({"chain": g._chain_of(params(sv[ex]), sv), "src": ctx["src"], "me": ctx["me"], "svars": sv,
                          "trig": ctx.get("trig") or {}, "remembered": ctx.get("remembered"), "desc": "reflexive"})


@handler("Attach")
def _attach(g, p, ctx):
    what = g.defined(p["Object"], ctx) if p.get("Object") else [ctx["src"]]
    to = [o for o in (ctx.get("targets") or g.defined(p.get("Defined", "Targeted"), ctx)) if isinstance(o, Obj)]
    if not to or not what:
        return
    for w in what:
        if isinstance(w, Obj) and w.zone == "Battlefield":
            w.attached = to[0].id
    g.bump()


@handler("SetState")
def _set_state(g, p, ctx):
    from .carddata import face_def
    for o in objs_of(g, p, ctx):
        if isinstance(o, Obj) and len(o.cd.faces) > 1:
            o.face = 1 - o.face
            o.cd = face_def(o.cd, o.face)
            g.fire("Transformed", Card=o)
    g.bump()


@handler("Seek")
def _seek(g, p, ctx):
    me = ctx["me"]
    pool = [o for o in me.library if g.match(o, p.get("Type", "Card"), ctx, g._base_cached(o))]
    for o in g.rng.sample(pool, min(len(pool), g.amount(p.get("Num", "1"), ctx))):
        g.move(o, "Hand", ctx)


@handler("Explore")
def _explore(g, p, ctx):
    me = ctx["me"]
    if not me.library:
        return
    top = me.library[0]
    if "land" in g._base_cached(top).types:
        g.move(top, "Hand", ctx)
    else:
        for o in objs_of(g, p, ctx):
            if isinstance(o, Obj):
                g.add_counters(o, "P1P1", 1, ctx)


@handler("Connive")
def _connive(g, p, ctx):
    me = ctx["me"]
    g.draw(me, 1)
    pick = g.ai.choose_discard(g, list(me.hand), 1) if g.ai else me.hand[:1]
    for o in pick:
        g.move(o, "Graveyard", ctx)
        if "land" not in g._base_cached(o).types:
            for x in objs_of(g, p, ctx):
                if isinstance(x, Obj):
                    g.add_counters(x, "P1P1", 1, ctx)


@handler("Discover")
def _discover(g, p, ctx):
    from .actions import cast
    me = ctx["me"]
    n = g.amount(p.get("Num", "0"), ctx)
    exiled = []
    while me.library:
        o = me.library.pop(0)
        o.zone = "Exile"
        me.exile.append(o)
        c = g._base_cached(o)
        if "land" not in c.types and c.cmc <= n:
            if not cast(g, o, free=True, from_effect=True):
                g.move(o, "Hand", ctx)
            break
        exiled.append(o)
    for o in exiled:
        me.exile.remove(o)
        o.zone = "Library"
        me.library.append(o)
    g.bump()


@handler("Manifest", "Cloak")
def _manifest(g, p, ctx):
    me = ctx["me"]
    for _ in range(g.amount(p.get("Amount", "1"), ctx)):
        if not me.library:
            return
        o = me.library[0]
        o.face_down = True
        g.move(o, "Battlefield", ctx)


@handler("Monarch", "BecomeMonarch")
def _monarch(g, p, ctx):
    g.monarch = True


@handler("MakeCard")
def _make_card(g, p, ctx):
    from .carddata import card_def
    name = p.get("Name")
    if name:
        cd = card_def(name)
        if cd:
            o = Obj(g, cd, ctx["me"], "None", token=False)
            o.zone = "Hand"
            ctx["me"].hand.append(o)
            g.bump()


@handler("RollDice")
def _roll(g, p, ctx):
    sides = int(p.get("Sides", "20") or 20)
    r = g.rng.randint(1, sides)
    g.fire("RolledDie", Player=ctx["me"], Result=r)
    ctx["svars"] = dict(ctx.get("svars") or {}, Result=f"Number${r}")
    sv = ctx.get("svars") or {}
    for spec in (p.get("ResultSubAbilities") or "").split(","):
        if ":" in spec:
            rng_, name = spec.split(":", 1)
            lo, _, hi = rng_.partition("-")
            try:
                lo_i, hi_i = int(lo), int(hi or lo)
            except ValueError:
                continue
            if lo_i <= r <= hi_i and name in sv:
                run_ability(g, g._chain_of(params(sv[name]), sv), ctx)


@handler("Unattach")
def _unattach(g, p, ctx):
    for o in objs_of(g, p, ctx):
        if isinstance(o, Obj):
            o.attached = None
    g.bump()


@handler("AddOrRemoveCounter")
def _add_or_remove(g, p, ctx):
    kind = p.get("CounterType", "P1P1")
    for o in objs_of(g, p, ctx):
        if isinstance(o, Obj):
            g.add_counters(o, kind, g.amount(p.get("CounterNum", "1"), ctx), ctx)


@handler("DigMultiple")
def _dig_multiple(g, p, ctx):
    return _dig(g, dict(p, ChangeNum=p.get("ChangeNum", "1")), ctx)


@handler("EachDamage")
def _each_damage(g, p, ctx):
    srcs = [o for o in g.battlefield if g.match(o, p.get("ValidCards", "Creature.YouCtrl"), ctx)]
    tgts = g.defined(p.get("DefinedPlayers") or p.get("Defined") or "Opponent", ctx) or g.alive_opps()[:1]
    for o in srcs:
        n = g.amount(p.get("NumDmg"), dict(ctx, src=o)) if p.get("NumDmg") else (g.ch(o).power or 0)
        for t in tgts[:1]:
            g.damage(o, t, n, ctx=ctx)


@handler("Blight")
def _blight(g, p, ctx):
    n = g.amount(p.get("Num", "1"), ctx)
    mine = [o for o in g.battlefield if o.controller is ctx["me"] and "creature" in g.ch(o).types]
    if mine:
        g.add_counters(min(mine, key=lambda o: g.ai.value(g, o) if g.ai else 0), "M1M1", n, ctx)


@handler("MultiplyCounter")
def _multiply_counter(g, p, ctx):
    kind = p.get("CounterType", "P1P1")
    m = g.amount(p.get("Multiplier", "2"), ctx)
    for o in objs_of(g, p, ctx):
        if isinstance(o, Obj) and o.counters.get(kind):
            g.add_counters(o, kind, o.counters[kind] * (m - 1), ctx)


@handler("MoveCounter")
def _move_counter(g, p, ctx):
    src = (g.defined(p.get("Source", "Self"), ctx) or [None])[0]
    dst = [o for o in (ctx.get("targets") or g.defined(p.get("Defined", "Targeted"), ctx)) if isinstance(o, Obj)]
    if not isinstance(src, Obj) or not dst:
        return
    kinds = list(src.counters) if p.get("CounterType", "All") in ("All", "Any") else [p["CounterType"]]
    for k in kinds:
        n = src.counters.get(k, 0) if p.get("CounterNum", "1") == "All" else min(src.counters.get(k, 0), g.amount(p.get("CounterNum", "1"), ctx))
        if n > 0:
            src.counters[k] -= n
            g.add_counters(dst[0], k, n, ctx)


@handler("Earthbend")
def _earthbend(g, p, ctx):
    lands = [o for o in g.battlefield if o.controller is ctx["me"] and "land" in g.ch(o).types and "creature" not in g.ch(o).types]
    if not lands:
        return
    o = lands[-1]
    g.effects.append({"pump": True, "ids": {o.id}, "p": 0, "t": 0, "kws": ["Haste"], "ts": g.next_ts(), "src": ctx["src"],
                      "until": "perm", "types": ["creature"], "set_pt": (0, 0)})
    g.add_counters(o, "P1P1", g.amount(p.get("Num", "1"), ctx), ctx)


@handler("Poison")
def _poison(g, p, ctx):
    n = g.amount(p.get("Num", "1"), ctx)
    for pl in players_of(g, p, ctx, default="Opponent"):
        if not pl.me:
            pl.poison += n
    g.bump()


@handler("TwoPiles")
def _two_piles(g, p, ctx):
    cards = [o for o in g.defined(p.get("DefinedCards", "Remembered"), ctx) if isinstance(o, Obj)]
    if not cards:
        return
    ranked = sorted(cards, key=lambda o: -(g.ai.value(g, o) if g.ai else 0))
    # the opponent splits to minimise your best pile; you take the better one: about the top half
    chosen = ranked[:max(1, (len(ranked) + 1) // 2)]
    rest = [o for o in cards if o not in chosen]
    sv = ctx.get("svars") or {}
    for name, pile in ((p.get("ChosenPile"), chosen), (p.get("UnchosenPile"), rest)):
        if name and name in sv:
            src = ctx["src"]
            old = src.remembered
            src.remembered = list(pile)
            run_ability(g, g._chain_of(params(sv[name]), sv), dict(ctx, targets=None, remembered=None))
            src.remembered = old


@handler("ManifestDread")
def _manifest_dread(g, p, ctx):
    me = ctx["me"]
    top = me.library[:2]
    if not top:
        return
    best = max(top, key=lambda o: (g._base_cached(o).power or 0))
    for o in top:
        if o is not best:
            g.move(o, "Graveyard", ctx)
    best.face_down = True
    g.move(best, "Battlefield", ctx)


@handler("Recruit")
def _recruit(g, p, ctx):
    _dig_until(g, {"Valid": p.get("Valid", "Creature"), "FoundDestination": "Hand", "RevealedDestination": "Library",
                   "Amount": "1"}, ctx)


@handler("FlipCoin")
def _flip2(g, p, ctx):
    return _flip(g, p, ctx)


@handler("FlipACoin")
def _flip(g, p, ctx):
    sv = ctx.get("svars") or {}
    won = g.rng.random() < 0.5
    g.fire("FlippedCoin", Player=ctx["me"], Won=won)
    name = p.get("WinSubAbility") if won else p.get("LoseSubAbility")
    if name and name in sv:
        run_ability(g, g._chain_of(params(sv[name]), sv), ctx)


@handler("Mutate")
def _mutate(g, p, ctx):
    raise Unsupported("mutate")


@handler("Incubate")
def _incubate(g, p, ctx):
    # an Incubator token transforms into a Phyrexian artifact creature for {2}: made as the creature with its counters
    n = g.amount(p.get("Amount", "1"), ctx)
    for _ in range(g.amount(p.get("Times", "1"), ctx)):
        toks = g.create_tokens("c_0_0_a_phyrexian", 1, ctx)
        for t in toks:
            g.add_counters(t, "P1P1", n, ctx)


@handler("Endure")
def _endure(g, p, ctx):
    n = g.amount(p.get("Num", "1"), ctx)
    src = ctx["src"]
    if src.zone == "Battlefield" and "creature" in g.ch(src).types:
        g.add_counters(src, "P1P1", n, ctx)
    else:
        toks = g.create_tokens("w_x_x_spirit", 1, ctx)
        for t in toks:
            g.add_counters(t, "P1P1", n, ctx)


@handler("Venture", "TakeInitiative", "Initiative", "RingTemptsYou", "Learn", "Airbend",
         "ChooseSource", "Reorder", "ExchangePower", "ManaReflectedEffect", "Abandon", "Dungeon")
def _unsupported_simple(g, p, ctx):
    raise Unsupported(f"ability {p['_api']}")
