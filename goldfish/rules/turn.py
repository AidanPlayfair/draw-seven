"""Turn structure (rule 500) and combat (rule 506) for the goldfish player."""

from __future__ import annotations

from .core import kw_has
from .actions import play_land


def step(g, name: str):
    g.phase = name
    g.empty_pool()
    g.fire("Phase", Phase=name)
    g.flush_triggers()


def untap_step(g):
    me = g.me
    g.phase = "Untap"
    for o in g.battlefield:
        if o.controller is not me:
            continue
        o.sick = False
        o.loyalty_used = False
        o.activations = {k: v for k, v in o.activations.items() if isinstance(k, tuple) and k and k[0] in ("game", "trig_game")}
        if not o.tapped:
            continue
        c = g.ch(o)
        if any("untap during" in h.lower() for h in c.hidden):
            continue
        if any(r.get("Event") == "Untap" and r.get("Layer") == "CantHappen" and (r.get("ValidCard", "").startswith("Card.Self"))
               for r in c.replacements):
            continue
        if o.chosen.pop("exerted", False):
            continue
        o.tapped = False
    g.bump()


def end_effects(g, kind: str):
    """End effects that last 'until end of turn' or 'until end of combat'."""
    keep = []
    for e in g.effects:
        u = e.get("until", "eot")
        if kind == "eot" and u in ("eot", "combat"):
            continue
        if kind == "combat" and u == "combat":
            continue
        if kind == "next" and u == "next":
            continue
        keep.append(e)
    g.effects = keep
    g.bump()


def take_turn(g):
    me = g.me
    g.turn += 1
    g.active = me
    g.lands_played = 0
    g.spells_cast_turn = 0
    g.cast_log = []
    g.entered_log = []
    g.died_log = [o for o in g.died_log if o.died_at >= g.turn - 1]
    g.attackers_declared = 0
    g.dmg_dealt_turn = 0
    for p in g.players:
        p.life_gained_turn = p.life_lost_turn = p.damage_taken_turn = 0
        p.drawn_turn = 0
    end_effects(g, "next")
    untap_step(g)
    if g.disruption:
        for op in g.alive_opps():
            held = g.answers.setdefault(op.id, [])
            if len(held) < 2 and g.rng.random() < g.disruption:
                held.append("counter" if g.rng.random() < 0.4 else "removal")
    from .keywords import upkeep
    g.phase = "Upkeep"
    upkeep(g)
    step(g, "Upkeep")
    if g.won or g.lost:
        return
    skip_draw = any(r.get("Event") == "BeginPhase" and r.get("Phase") == "Draw" and r.get("Skip") == "True"
                    for o in g.battlefield if o.controller is me for r in g.ch(o).replacements)
    if not (g.turn == 1 and g.on_play and not g.draw_first) and not skip_draw:
        g.draw(me, 1)
        g.sba()
    step(g, "Draw")
    if g.won or g.lost:
        return
    main(g, "Main1")
    combats = 1
    done = 0
    while done < combats and not g.won and not g.lost:
        combat(g)
        done += 1
        if g.extra_combats:
            combats += g.extra_combats
            g.extra_combats = 0
            if done < combats:
                main(g, "Main1")
        if done > 30:
            break
    if g.won or g.lost:
        return
    main(g, "Main2")
    if g.won or g.lost:
        return
    step(g, "End of Turn")
    end_step_cleanup(g)
    if g.monarch:
        g.draw(me, 1)
    g.phase = "Cleanup"
    g.fire("Phase", Phase="Cleanup")
    g.flush_triggers()
    while len(me.hand) > 7 and not any(st.get("Mode") == "MaxHandSize" or "no maximum hand size" in str(st) for o in g.battlefield for st in g.ch(o).statics):
        pick = g.ai.choose_discard(g, list(me.hand), len(me.hand) - 7)
        for o in pick:
            g.move(o, "Graveyard")
    for o in g.battlefield:
        o.damage = 0
        o.deathtouched = False
    end_effects(g, "eot")
    g.empty_pool()
    g.sba()


def end_step_cleanup(g):
    """'At the beginning of the next end step' leftovers: temporary tokens, dash and warp."""
    for o in list(g.battlefield):
        t = o.temp
        if not t:
            continue
        if t in ("sacrifice", "sac"):
            g.sacrifice(o)
        elif t in ("exile",):
            g.move(o, "Exile")
        elif t == "hand":
            g.move(o, "Hand")
        elif t == "exile_warp":
            new = g.move(o, "Exile")
            if new is not None:
                new.warped = True
                new.cast_turn = g.turn
        o.temp = None
    g.flush_triggers()


def main(g, name: str):
    g.phase = name
    g.empty_pool()
    if name == "Main1" and not getattr(g, "_main1_done", None) == g.turn:
        g._main1_done = g.turn
        for o in list(g.battlefield):
            if o.controller is g.me and "saga" in g.ch(o).subtypes and o.entered_turn != g.turn:
                g.add_counters(o, "LORE", 1, None)
        g.fire("Phase", Phase="Main1")
        g.flush_triggers()
    elif name == "Main2":
        g.fire("Phase", Phase="Main2")
        g.flush_triggers()
    if g.logging:
        g.say("hand:", ", ".join(o.name for o in g.me.hand), "| board:", ", ".join(o.name for o in g.battlefield),
              "| life", [p.life for p in g.opps])
    g.ai.main_phase(g, name)
    g.flush_triggers()
    g.sba()


def combat(g):
    me = g.me
    g.phase = "BeginCombat"
    g.empty_pool()
    g.fire("Phase", Phase="BeginCombat")
    g.flush_triggers()
    if g.won or g.lost:
        return
    if g.disruption:
        opponent_removal(g)
    g.ai.before_attacks(g)
    g.phase = "Declare Attackers"
    attackers = g.ai.choose_attackers(g)
    g.attackers_declared = len(attackers)
    for o in attackers:
        o.attacking = True
        o.chosen["attacked"] = g.turn
        o.defending = g.ai.pick_defender(g, o)
        if not kw_has(g.ch(o), "Vigilance"):
            o.tapped = True
    g.bump()
    if attackers:
        g.fire("AttackersDeclared", AttackingPlayer=me)
        from .keywords import on_attack
        for o in attackers:
            g.fire("Attacks", Attacker=o, Card=o, Defending=o.defending)
            _attack_keywords(g, o, len(attackers))
            on_attack(g, o)
        g.flush_triggers()
    g.phase = "Declare Blockers"
    g.fire("Phase", Phase="Declare Blockers")
    g.flush_triggers()
    att = [o for o in g.battlefield if o.attacking]
    first = [o for o in att if kw_has(g.ch(o), "First Strike") or kw_has(g.ch(o), "Double Strike")]
    if first:
        g.phase = "FirstStrikeDamage"
        for o in first:
            _hit(g, o)
        g.sba()
        g.flush_triggers()
    g.phase = "CombatDamage"
    for o in [o for o in g.battlefield if o.attacking]:
        c = g.ch(o)
        if o in first and not kw_has(c, "Double Strike"):
            continue
        _hit(g, o)
    g.sba()
    g.flush_triggers()
    g.phase = "EndCombat"
    g.fire("Phase", Phase="EndCombat")
    g.flush_triggers()
    for o in list(g.battlefield):
        if o.myriad:
            g.move(o, "Exile")
        o.attacking = False
        o.defending = None
    end_effects(g, "combat")


def opponent_removal(g):
    """Opponents holding removal use it on your best creature or planeswalker before attacks."""
    from .core import kw_has
    for op in g.alive_opps():
        held = g.answers.get(op.id) or []
        if "removal" not in held:
            continue
        targets = [o for o in g.battlefield if o.controller is g.me and g.ch(o).types & {"creature", "planeswalker"}
                   and not kw_has(g.ch(o), "Hexproof") and not kw_has(g.ch(o), "Shroud")]
        if not targets:
            continue
        best = max(targets, key=lambda o: (g.ai.value(g, o) if g.ai else 0) + (g.ch(o).power or 0))
        held.remove("removal")
        g.say("opponent removes", best.name)
        if kw_has(g.ch(best), "Indestructible"):
            g.move(best, "Exile", cause="removal")
        else:
            g.move(best, "Graveyard", cause="removal")
        g.sba()
        g.flush_triggers()


def _hit(g, o):
    if o.zone != "Battlefield" or not o.attacking:
        return
    c = g.ch(o)
    n = c.power or 0
    for src, st in g.static_mode("CombatDamageToughness"):
        if g.match(o, st.get("ValidCard", "Creature"), {"src": src, "me": src.controller}):
            n = c.toughness or 0
    if n <= 0:
        return
    tgt = o.defending
    if tgt is None or getattr(tgt, "lost", False):
        alive = g.alive_opps()
        if not alive:
            return
        tgt = alive[0]
    g.damage(o, tgt, n, combat=True)


def _attack_keywords(g, o, n_attackers):
    me = g.me
    c = g.ch(o)
    for k in c.keywords:
        if k == "Myriad":
            for op in g.alive_opps():
                if op is o.defending:
                    continue
                from .effects import _copy_permanent
                made = _copy_permanent(g, {"_api": "CopyPermanent", "Defined": "Self", "TokenTapped": "True",
                                           "TokenAttacking": "True"}, {"src": o, "me": me, "svars": c.svars})
                for t in made:
                    t.myriad = True
                    t.defending = op
        elif k.startswith("Mobilize:"):
            n = g.amount(k.split(":")[1], {"src": o, "me": me, "svars": c.svars})
            toks = g.create_tokens("r_1_1_warrior", n, {"src": o, "me": me, "svars": c.svars}, tapped=True, attacking=True)
            for t in toks:
                t.temp = "sacrifice"
                t.defending = o.defending
        elif k == "Battle cry":
            ids = {x.id for x in g.battlefield if x.attacking and x is not o}
            if ids:
                g.effects.append({"pump": True, "ids": ids, "p": 1, "t": 0, "kws": [], "ts": g.next_ts(), "src": o, "until": "eot"})
        elif k.startswith("Annihilator") or k.startswith("Melee") or k == "Dethrone":
            if k == "Dethrone":
                g.add_counters(o, "P1P1", 1, None)
        elif k.startswith("Rampage") or k.startswith("Bushido") or k.startswith("Flanking"):
            pass
    if n_attackers == 1:
        ex = sum(1 for x in g.battlefield if x.controller is me for k in g.ch(x).keywords if k == "Exalted")
        if ex:
            g.effects.append({"pump": True, "ids": {o.id}, "p": ex, "t": ex, "kws": [], "ts": g.next_ts(), "src": o, "until": "eot"})
    g.bump()
