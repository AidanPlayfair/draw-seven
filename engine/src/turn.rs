//! Turn structure (rule 500) and combat (rule 506) for the goldfish player (port of goldfish/rules/turn.py).

use crate::ai;
use crate::core::*;
use crate::data::*;
use std::rc::Rc;

pub fn step(g: &mut Game, name: &str) {
    g.phase = name.to_string();
    g.empty_pool();
    let mut t = Trig::new("Phase");
    t.phase = Some(name.to_string());
    g.fire(t);
    g.flush_triggers();
}

fn fire_phase(g: &mut Game, name: &str) {
    let mut t = Trig::new("Phase");
    t.phase = Some(name.to_string());
    g.fire(t);
}

pub fn untap_step(g: &mut Game) {
    g.phase = "Untap".into();
    for o in g.bf() {
        if g.objs[o].controller != 0 {
            continue;
        }
        {
            let ob = &mut g.objs[o];
            ob.sick = false;
            ob.loyalty_used = false;
            ob.activations.retain(|k, _| k.starts_with("game") || k.starts_with("trig_game"));
            if !ob.tapped {
                continue;
            }
        }
        let c = g.ch(o);
        if c.hidden.iter().any(|h| h.to_lowercase().contains("untap during")) {
            continue;
        }
        if c.replacements.iter().any(|r| r.is("Event", "Untap") && r.is("Layer", "CantHappen") && r.s("ValidCard").starts_with("Card.Self")) {
            continue;
        }
        if g.objs[o].chosen.shift_remove("exerted").map(|v| v != CV::B(false)).unwrap_or(false) {
            continue;
        }
        g.objs[o].tapped = false;
    }
    g.bump();
}

/// End effects that last 'until end of turn' or 'until end of combat'.
pub fn end_effects(g: &mut Game, kind: &str) {
    g.effects.retain(|e| {
        let u = e.until;
        !((kind == "eot" && (u == "eot" || u == "combat")) || (kind == "combat" && u == "combat") || (kind == "next" && u == "next"))
    });
    g.bump();
}

pub fn take_turn(g: &mut Game) {
    g.turn += 1;
    g.active = 0;
    g.lands_played = 0;
    g.spells_cast_turn = 0;
    g.cast_log.clear();
    g.entered_log.clear();
    let t = g.turn;
    let died: Vec<Oid> = g.died_log.iter().copied().filter(|o| g.objs[*o].died_at >= t - 1).collect();
    g.died_log = died;
    g.attackers_declared = 0;
    g.dmg_dealt_turn = 0;
    for p in g.players.iter_mut() {
        p.life_gained_turn = 0;
        p.life_lost_turn = 0;
        p.damage_taken_turn = 0;
        p.drawn_turn = 0;
    }
    end_effects(g, "next");
    untap_step(g);
    if g.disruption != 0.0 {
        for op in g.alive_opps() {
            let len = g.answers.entry(op).or_default().len();
            if len < 2 && g.rng.random() < g.disruption {
                let kind = if g.rng.random() < 0.4 { "counter" } else { "removal" };
                g.answers.get_mut(&op).unwrap().push(kind);
            }
        }
    }
    g.phase = "Upkeep".into();
    crate::keywords::upkeep(g);
    step(g, "Upkeep");
    if g.won || g.lost {
        return;
    }
    let mut skip_draw = false;
    for o in g.bf() {
        if g.objs[o].controller == 0
            && g.ch(o).replacements.iter().any(|r| r.is("Event", "BeginPhase") && r.is("Phase", "Draw") && r.is("Skip", "True"))
        {
            skip_draw = true;
        }
    }
    if !(g.turn == 1 && g.on_play && !g.draw_first) && !skip_draw {
        g.draw(0, 1);
        g.sba();
    }
    step(g, "Draw");
    if g.won || g.lost {
        return;
    }
    main(g, "Main1");
    let mut combats = 1;
    let mut done = 0;
    while done < combats && !g.won && !g.lost {
        combat(g);
        done += 1;
        if g.extra_combats != 0 {
            combats += g.extra_combats;
            g.extra_combats = 0;
            if done < combats {
                main(g, "Main1");
            }
        }
        if done > 30 {
            break;
        }
    }
    if g.won || g.lost {
        return;
    }
    main(g, "Main2");
    if g.won || g.lost {
        return;
    }
    step(g, "End of Turn");
    end_step_cleanup(g);
    if g.monarch {
        g.draw(0, 1);
    }
    g.phase = "Cleanup".into();
    fire_phase(g, "Cleanup");
    g.flush_triggers();
    loop {
        if g.players[0].hand.len() <= 7 {
            break;
        }
        let mut nomax = false;
        for o in g.bf() {
            if g.ch(o).statics.iter().any(|st| st.is("Mode", "MaxHandSize") || st.kv.iter().any(|(_, v)| v.contains("no maximum hand size"))) {
                nomax = true;
                break;
            }
        }
        if nomax {
            break;
        }
        let hand = g.players[0].hand.clone();
        let n = hand.len() - 7;
        let pick = ai::choose_discard(g, &hand, n);
        if pick.is_empty() {
            break;
        }
        for o in pick {
            g.mv(o, Zone::Graveyard, None);
        }
    }
    for o in g.bf() {
        g.objs[o].damage = 0;
        g.objs[o].deathtouched = false;
    }
    end_effects(g, "eot");
    g.empty_pool();
    g.sba();
}

/// 'At the beginning of the next end step' leftovers: temporary tokens, dash and warp.
pub fn end_step_cleanup(g: &mut Game) {
    for o in g.bf() {
        let Some(t) = g.objs[o].temp.clone() else { continue };
        match t.as_str() {
            "sacrifice" | "sac" => g.sacrifice(o),
            "exile" => {
                g.mv(o, Zone::Exile, None);
            }
            "hand" => {
                g.mv(o, Zone::Hand, None);
            }
            "exile_warp" => {
                if let Some(n) = g.mv(o, Zone::Exile, None) {
                    g.objs[n].warped = true;
                    g.objs[n].cast_turn = g.turn;
                }
            }
            _ => {}
        }
        g.objs[o].temp = None;
    }
    g.flush_triggers();
}

pub fn main(g: &mut Game, name: &str) {
    g.phase = name.to_string();
    g.empty_pool();
    if name == "Main1" && g.main1_done != g.turn {
        g.main1_done = g.turn;
        for o in g.bf() {
            if g.objs[o].controller == 0 && g.ch(o).subtypes.contains("saga") && g.objs[o].entered_turn != g.turn {
                g.add_counters(o, "LORE", 1);
            }
        }
        fire_phase(g, "Main1");
        g.flush_triggers();
    } else if name == "Main2" {
        fire_phase(g, "Main2");
        g.flush_triggers();
    }
    g.say(|g| {
        let hand: Vec<&str> = g.players[0].hand.iter().map(|o| g.objs[*o].name()).collect();
        let board: Vec<&str> = g.battlefield.iter().map(|o| g.objs[*o].name()).collect();
        let life: Vec<i64> = g.opps().map(|p| g.players[p].life).collect();
        format!("hand: {} | board: {} | life {:?}", hand.join(", "), board.join(", "), life)
    });
    ai::main_phase(g);
    g.flush_triggers();
    g.sba();
}

pub fn combat(g: &mut Game) {
    g.phase = "BeginCombat".into();
    g.empty_pool();
    fire_phase(g, "BeginCombat");
    g.flush_triggers();
    if g.won || g.lost {
        return;
    }
    if g.disruption != 0.0 {
        opponent_removal(g);
    }
    g.phase = "Declare Attackers".into();
    let attackers = ai::choose_attackers(g);
    g.attackers_declared = attackers.len() as i64;
    for &o in &attackers {
        g.objs[o].attacking = true;
        let t = g.turn;
        g.objs[o].chosen.insert("attacked", CV::I(t));
        g.objs[o].defending = ai::pick_defender(g, Some(o));
        if !kw_has(&g.ch(o), "Vigilance") {
            g.objs[o].tapped = true;
        }
    }
    g.bump();
    if !attackers.is_empty() {
        let mut t = Trig::new("AttackersDeclared");
        t.attacking_player = Some(Ent::P(0));
        g.fire(t);
        let n = attackers.len();
        for &o in &attackers {
            let mut t = Trig::new("Attacks");
            t.attacker = Some(o);
            t.card = Some(o);
            t.defending = g.objs[o].defending.map(Ent::P);
            g.fire(t);
            attack_keywords(g, o, n);
            crate::keywords::on_attack(g, o);
        }
        g.flush_triggers();
    }
    g.phase = "Declare Blockers".into();
    fire_phase(g, "Declare Blockers");
    g.flush_triggers();
    let att: Vec<Oid> = g.battlefield.iter().copied().filter(|o| g.objs[*o].attacking).collect();
    let mut first = Vec::new();
    for &o in &att {
        let c = g.ch(o);
        if kw_has(&c, "First Strike") || kw_has(&c, "Double Strike") {
            first.push(o);
        }
    }
    if !first.is_empty() {
        g.phase = "FirstStrikeDamage".into();
        for &o in &first {
            hit(g, o);
        }
        g.sba();
        g.flush_triggers();
    }
    g.phase = "CombatDamage".into();
    let att2: Vec<Oid> = g.battlefield.iter().copied().filter(|o| g.objs[*o].attacking).collect();
    for o in att2 {
        let c = g.ch(o);
        if first.contains(&o) && !kw_has(&c, "Double Strike") {
            continue;
        }
        hit(g, o);
    }
    g.sba();
    g.flush_triggers();
    g.phase = "EndCombat".into();
    fire_phase(g, "EndCombat");
    g.flush_triggers();
    for o in g.bf() {
        if g.objs[o].myriad {
            g.mv(o, Zone::Exile, None);
        }
        g.objs[o].attacking = false;
        g.objs[o].defending = None;
    }
    end_effects(g, "combat");
}

/// Opponents holding removal use it on your best creature or planeswalker before attacks.
fn opponent_removal(g: &mut Game) {
    for op in g.alive_opps() {
        if !g.answers.get(&op).map(|h| h.contains(&"removal")).unwrap_or(false) {
            continue;
        }
        let mut targets = Vec::new();
        for o in g.bf() {
            if g.objs[o].controller == 0 {
                let c = g.ch(o);
                if c.types & (CREATURE | PLANESWALKER) != 0 && !kw_has(&c, "Hexproof") && !kw_has(&c, "Shroud") {
                    targets.push(o);
                }
            }
        }
        if targets.is_empty() {
            continue;
        }
        let vals: Vec<f64> = targets.iter().map(|o| ai::value(g, *o) + g.ch(*o).power.unwrap_or(0) as f64).collect();
        let best = targets[crate::effects::argmax_first(&vals)];
        let held = g.answers.get_mut(&op).unwrap();
        let i = held.iter().position(|a| *a == "removal").unwrap();
        held.remove(i);
        g.say(|g| format!("opponent removes {}", g.objs[best].name()));
        if kw_has(&g.ch(best), "Indestructible") {
            g.mv_cause(best, Zone::Exile, "removal");
        } else {
            g.mv_cause(best, Zone::Graveyard, "removal");
        }
        g.sba();
        g.flush_triggers();
    }
}

fn hit(g: &mut Game, o: Oid) {
    if g.objs[o].zone != Zone::Battlefield || !g.objs[o].attacking {
        return;
    }
    let c = g.ch(o);
    let mut n = c.power.unwrap_or(0);
    for (src, st) in g.static_mode("CombatDamageToughness", None) {
        let ctx = Ctx::plain(Some(src), g.objs[src].controller);
        if g.match_(Ent::O(o), st.or("ValidCard", "Creature"), &ctx) {
            n = c.toughness.unwrap_or(0);
        }
    }
    if n <= 0 {
        return;
    }
    let tgt = match g.objs[o].defending {
        Some(p) if !g.players[p].lost => p,
        _ => {
            let alive = g.alive_opps();
            match alive.first() {
                Some(p) => *p,
                None => return,
            }
        }
    };
    g.damage(o, Ent::P(tgt), n, true);
}

fn attack_keywords(g: &mut Game, o: Oid, n_attackers: usize) {
    let c = g.ch(o);
    for k in c.keywords.iter() {
        if k == "Myriad" {
            for op in g.alive_opps() {
                if Some(op) == g.objs[o].defending {
                    continue;
                }
                let p = P::from(&[("_api", "CopyPermanent"), ("Defined", "Self"), ("TokenTapped", "True"), ("TokenAttacking", "True")]);
                let mut ctx = Ctx::new(Some(o), 0, c.svars.clone());
                for t in crate::effects::copy_permanent(g, &p, &mut ctx) {
                    g.objs[t].myriad = true;
                    g.objs[t].defending = Some(op);
                }
            }
        } else if let Some(rest) = k.strip_prefix("Mobilize:") {
            let ctx = Ctx::new(Some(o), 0, c.svars.clone());
            let n = g.amount(rest.split(':').next().unwrap_or("1"), &ctx);
            for t in g.create_tokens("r_1_1_warrior", n, &ctx, true, true, None, None, None) {
                g.objs[t].temp = Some("sacrifice".into());
                g.objs[t].defending = g.objs[o].defending;
            }
        } else if k == "Battle cry" {
            let ids: Vec<Oid> = g.battlefield.iter().copied().filter(|x| g.objs[*x].attacking && *x != o).collect();
            if !ids.is_empty() {
                let ts = g.next_ts();
                g.effects.push(Rc::new(Eff::pump(ids, 1, 0, vec![], ts, o, "eot")));
            }
        } else if k == "Dethrone" {
            g.add_counters(o, "P1P1", 1);
        }
    }
    if n_attackers == 1 {
        let mut ex = 0;
        for x in g.bf() {
            if g.objs[x].controller == 0 {
                ex += g.ch(x).keywords.iter().filter(|k| *k == "Exalted").count() as i64;
            }
        }
        if ex != 0 {
            let ts = g.next_ts();
            g.effects.push(Rc::new(Eff::pump(vec![o], ex, ex, vec![], ts, o, "eot")));
        }
    }
    g.bump();
}
