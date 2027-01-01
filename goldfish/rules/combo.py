"""Finding and running combo lines by search: the engine plays the loop out under the real rules.

From the current position, try short sequences of casting and activating (on copies of the game). A sequence
that wins is played. A sequence that brings the board back to where it started with something gained (mana,
damage, tokens, life, counters, cards) is a loop: it's played again and again until the game is won or it stops
gaining. Nothing is assumed: if the rules don't let a line work, it isn't found."""

from __future__ import annotations

import copy

from . import actions as A
from .core import Obj


def _sig(g):
    me = g.me
    bf = tuple(sorted((o.name, o.tapped, tuple(sorted((k, v) for k, v in o.counters.items() if k not in ("P1P1", "LOYALTY") and v)),
                       o.attached is not None) for o in g.battlefield if o.controller is me and not o.token))
    return (bf, tuple(sorted(o.name for o in me.hand)), tuple(sorted(o.name for o in me.graveyard if not o.token)),
            tuple(sorted(o.name for o in me.command)), len(g.stack))


def _gain(g):
    me = g.me
    toks = sum(1 for o in g.battlefield if o.controller is me and o.token)
    power = sum((g.ch(o).power or 0) for o in g.battlefield if o.controller is me and "creature" in g.ch(o).types)
    return {"pool": len(g.pool), "opp": -sum(max(0, p.life) for p in g.opps) - sum(p.poison * 4 for p in g.opps)
            - sum(p.counters.get("milled", 0) * 0.5 for p in g.opps), "life": me.life, "tokens": toks, "power": power,
            "p1p1": sum(o.counters.get("P1P1", 0) for o in g.battlefield if o.controller is me),
            "hand": len(me.hand), "storm": g.spells_cast_turn, "energy": me.energy}


def _better(a, b) -> bool:
    """b gains on a in something and loses nothing that matters."""
    if b["opp"] < a["opp"] - 1e-9 or b["life"] < a["life"] - 10:
        return False
    if b["pool"] < a["pool"] and b["opp"] <= a["opp"]:
        return False
    keys = ("pool", "opp", "tokens", "power", "p1p1", "hand", "storm", "energy", "life")
    return any(b[k] > a[k] + 1e-9 for k in keys)


def _actions(g, pieces: set):
    me = g.me
    out = []
    for o in list(me.hand) + list(me.command) + list(me.graveyard):
        if pieces and o.name not in pieces:
            continue
        for how in A.castable_zones(g, me, o):
            if A.can_cast(g, o, how, x=g.ai.choose_x(g, o, how)) is not None:
                out.append(("cast", o.id, how))
    for (o, ch, cost, key) in A.activatable(g, me):
        # abilities of any permanent of ours can start a line (a sac outlet, an untapper), not just the pieces'
        if pieces and o.name not in pieces and o.zone != "Battlefield":
            continue
        if A.can_activate(g, me, o, ch, cost, key, 0):
            out.append(("act", o.id, key))
    for (o, p, cost, units, pri, ch) in A.mana_sources(g, me):
        if pieces and o.name not in pieces:
            continue
        out.append(("mana", o.id, id(p)))
    return out


def _find(g, oid):
    for o in list(g.battlefield) + list(g.me.hand) + list(g.me.command) + list(g.me.graveyard) + list(g.me.exile):
        if o.id == oid:
            return o
    return None


def apply(g, act) -> bool:
    kind, oid, key = act
    o = _find(g, oid)
    if o is None:
        return False
    me = g.me
    if kind == "cast":
        ok = A.cast(g, o, key, x=g.ai.choose_x(g, o, key))
    elif kind == "act":
        for (x, ch, cost, k2) in A.activatable(g, me):
            if x is o and k2 == key:
                ok = A.activate(g, me, o, ch, cost, key, g.ai.choose_ab_x(g, o, ch, cost, key))
                break
        else:
            ok = False
    else:
        for (x, p, cost, units, pri, ch) in A.mana_sources(g, me):
            if x is o and id(p) == key:
                ok = A.activate_mana(g, me, o, p, cost, ch)
                break
        else:
            # ids of params differ between copies: match by position instead
            srcs = [s for s in A.mana_sources(g, me) if s[0] is o]
            ok = A.activate_mana(g, me, o, srcs[0][1], srcs[0][2], srcs[0][5]) if srcs else False
    if ok:
        g.flush_triggers()
        g.sba()
    return ok


def _mana_key_stable(g, act):
    return act


def _miss(g) -> int:
    """Fewest pieces still missing from any combo the player knows (pieces in hand, on the battlefield or in the
    command zone count as had)."""
    combos = getattr(g.ai, "combos", None) or []
    if not combos:
        return 99
    have = {o.name for o in g.battlefield if o.controller is g.me} | {o.name for o in g.me.hand} | {o.name for o in g.me.command}
    return min(sum(1 for sl in cb if not (sl & have)) for cb in combos)


def search(g, pieces: set, depth: int = 6, budget: int = 250):
    """A winning line, a gaining loop, or failing those a line that gets closer to a combo (a tutor burst that
    finds missing pieces), as (kind, actions); or None."""
    start_sig = _sig(g)
    start_gain = _gain(g)
    prog = [None, _miss(g)]
    nodes = [0]
    best = [None]
    saved_log = g.logging
    g.logging = False

    def dfs(gc, path, seen):
        if nodes[0] >= budget:
            return None
        for act in _actions(gc, pieces):
            if nodes[0] >= budget:
                return None
            nodes[0] += 1
            c2 = copy.deepcopy(gc)
            c2.logging = False
            try:
                if not apply(c2, _remap(gc, c2, act)):
                    continue
            except Exception:                              # noqa: BLE001  a line the engine can't play
                continue
            p2 = path + [act]
            if c2.won:
                return ("win", p2)
            if c2.lost or c2.me.life <= 0:
                continue
            m2 = _miss(c2)
            if m2 < prog[1]:
                prog[0], prog[1] = p2, m2
            s2 = _sig(c2)
            if s2 == start_sig and _better(start_gain, _gain(c2)):
                return ("loop", p2)
            if s2 in seen or len(p2) >= depth:
                continue
            r = dfs(c2, p2, seen | {s2})
            if r:
                return r
        return None
    try:
        r = dfs(copy.deepcopy(g), [], {start_sig})
    finally:
        g.logging = saved_log
    if r is None and prog[0]:
        return ("progress", prog[0])
    return r


def _remap(src_g, dst_g, act):
    kind, oid, key = act
    if kind == "mana":
        # find the same source's same ability by position in the copy
        so = _find(src_g, oid)
        do = _find(dst_g, oid)
        if so is None or do is None:
            return act
        s_src = [s for s in A.mana_sources(src_g, src_g.me) if s[0] is so]
        d_src = [s for s in A.mana_sources(dst_g, dst_g.me) if s[0] is do]
        for i, s in enumerate(s_src):
            if id(s[1]) == key and i < len(d_src):
                return (kind, oid, id(d_src[i][1]))
        return act
    return act


def run_line(g, pieces: set, max_loops: int = 250) -> bool:
    """Search for a line and play it on the real game; loops are repeated while they keep gaining."""
    r = search(g, pieces)
    if not r:
        return False
    kind, path = r
    g.say("combo line:", kind, [(_find(g, a[1]).name if _find(g, a[1]) else "?", a[0]) for a in path])
    if kind == "progress":
        done = 0
        for act in path:
            if not apply(g, _remap_live(g, act)):
                break
            done += 1
        return done > 0
    if kind == "win":
        for act in path:
            if not apply(g, _remap_live(g, act)):
                return True
        return True
    need = max_loops
    for i in range(max_loops):
        if i >= need:
            return True
        before = _gain(g)
        sig = _sig(g)
        for act in path:
            if not apply(g, _remap_live(g, act)):
                return i > 0
            if g.won:
                return True
        if g.won:
            return True
        after = _gain(g)
        if _sig(g) != sig or not _better(before, after):
            return i > 0
        if i == 0:                                     # repeat only as often as winning could need
            left = sum(max(0, p.life) for p in g.opps if not p.lost)
            dmg = after["opp"] - before["opp"]
            mana = after["pool"] - before["pool"]
            if dmg > 0:
                need = min(max_loops, int(left / dmg) + 2)
            elif mana > 0:
                need = min(max_loops, int((2 * left + 12) / mana) + 2)
            elif after["tokens"] > before["tokens"] or after["power"] > before["power"]:
                need = min(max_loops, 60)
    return True


def _remap_live(g, act):
    kind, oid, key = act
    if kind == "mana":
        o = _find(g, oid)
        srcs = [s for s in A.mana_sources(g, g.me) if s[0] is o]
        if srcs:
            return (kind, oid, id(srcs[0][1]))
    return act
