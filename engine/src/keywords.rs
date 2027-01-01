//! Keyword abilities Forge expands in Java rather than in the card scripts (port of goldfish/rules/keywords.py).

use crate::actions as A;
use crate::ai;
use crate::core::*;
use crate::data::*;
use std::rc::Rc;

/// 'Fabricate:2' -> ['2'] for the first keyword with this name, or None.
pub fn kw_val(c: &Chars, name: &str) -> Option<Vec<String>> {
    for k in c.keywords.iter() {
        let parts: Vec<&str> = k.split(':').collect();
        if parts[0] == name {
            return Some(parts[1..].iter().map(|s| s.to_string()).collect());
        }
    }
    None
}

fn kctx(g: &mut Game, o: Oid) -> Ctx {
    let sv = if g.objs[o].zone == Zone::Battlefield { g.ch(o).svars.clone() } else { g.base_cached(o).svars.clone() };
    Ctx::new(Some(o), g.objs[o].controller, sv)
}

fn int_or(p: &[&str], i: usize, d: i64) -> i64 {
    p.get(i).filter(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())).and_then(|s| s.parse().ok()).unwrap_or(d)
}

// ============================================================================ entering and leaving
pub fn on_etb(g: &mut Game, o: Oid) {
    let c = g.ch(o);
    let me = g.objs[o].controller;
    for k in c.keywords.iter() {
        let p: Vec<&str> = k.split(':').collect();
        match p[0] {
            "Fabricate" => {
                let n = int_or(&p, 1, 1);
                let ctx = kctx(g, o);
                if c.is(CREATURE) && ai::fabricate_counters(g, o) {
                    g.add_counters(o, "P1P1", n);
                } else {
                    g.create_tokens("c_1_1_a_servo", n, &ctx, false, false, None, None, None);
                }
            }
            "Modular" => g.add_counters(o, "P1P1", int_or(&p, 1, 1)),
            "Vanishing" => g.add_counters(o, "TIME", int_or(&p, 1, 1)),
            "Echo" => {
                let t = g.turn;
                g.objs[o].chosen.insert("echo", CV::I(t));
            }
            "Riot" => {
                let ts = g.next_ts();
                g.effects.push(Rc::new(Eff::pump(vec![o], 0, 0, vec!["Haste".into()], ts, o, "perm")));
            }
            "Sunburst" => {
                let n = (g.color_identity().count_ones() as i64).min(5).min(c.cmc);
                g.add_counters(o, if c.is(CREATURE) { "P1P1" } else { "CHARGE" }, n);
            }
            "Graft" => g.add_counters(o, "P1P1", int_or(&p, 1, 1)),
            "Ravenous" => {
                let x = g.objs[o].xpaid;
                if x != 0 {
                    g.add_counters(o, "P1P1", x);
                }
                if x >= 5 {
                    g.draw(me, 1);
                }
            }
            "For Mirrodin" => {
                let ctx = kctx(g, o);
                let toks = g.create_tokens("r_2_2_rebel", 1, &ctx, false, false, None, None, None);
                if let Some(&t) = toks.first() {
                    g.objs[o].attached = Some(t);
                }
            }
            "Blitz" if g.objs[o].chosen_true("blitz") => {
                g.objs[o].temp = Some("sacrifice".into());
                let ts = g.next_ts();
                g.effects.push(Rc::new(Eff::pump(vec![o], 0, 0, vec!["Haste".into()], ts, o, "perm")));
            }
            "Devour" => {
                let n = int_or(&p, 1, 1);
                let mut food = Vec::new();
                for x in g.bf() {
                    if g.objs[x].controller == me && x != o && g.objs[x].token && g.ch(x).is(CREATURE) {
                        food.push(x);
                    }
                }
                for &x in &food {
                    g.sacrifice(x);
                }
                if !food.is_empty() {
                    g.add_counters(o, "P1P1", n * food.len() as i64);
                }
            }
            "Hideaway" => {
                let n = int_or(&p, 1, 4) as usize;
                let top: Vec<Oid> = g.players[me].library.iter().take(n).copied().collect();
                if !top.is_empty() {
                    let ctx = kctx(g, o);
                    let pick = ai::choose_cards(g, &top, 1, "Hand", Some(&ctx), None, 1);
                    for x in &top {
                        let lib = &mut g.players[me].library;
                        if let Some(i) = lib.iter().position(|y| y == x) {
                            lib.remove(i);
                        }
                    }
                    for &x in &top {
                        if pick.contains(&x) {
                            g.objs[x].zone = Zone::Exile;
                            g.players[me].exile.push(x);
                            g.objs[x].exiled_with = Some(o);
                            g.objs[o].remembered.push(Ent::O(x));
                        } else {
                            g.players[me].library.push(x);
                        }
                    }
                }
            }
            "Job select" => {
                let ctx = kctx(g, o);
                let toks = g.create_tokens("c_1_1_hero", 1, &ctx, false, false, None, None, None);
                if let Some(&t) = toks.first() {
                    g.objs[o].attached = Some(t);
                }
            }
            "Squad" => {
                if let Some(n) = g.objs[o].chosen_i("squad").filter(|n| *n != 0) {
                    for _ in 0..n {
                        let mut ctx = kctx(g, o);
                        crate::effects::copy_permanent(g, &P::from(&[("_api", "CopyPermanent"), ("Defined", "Self")]), &mut ctx);
                    }
                }
            }
            "Offspring" if g.objs[o].chosen_true("offspring") => {
                let mut ctx = kctx(g, o);
                let made = crate::effects::copy_permanent(
                    g,
                    &P::from(&[("_api", "CopyPermanent"), ("Defined", "Self"), ("SetPower", "1"), ("SetToughness", "1")]),
                    &mut ctx,
                );
                for t in made {
                    g.objs[t].chosen.insert("offspring", CV::I(0));
                }
            }
            _ => {}
        }
    }
    // evolve: other creatures with evolve see this one
    if c.is(CREATURE) {
        for x in g.bf() {
            if x == o || g.objs[x].controller != me {
                continue;
            }
            let xc = g.ch(x);
            if kw_has(&xc, "Evolve")
                && xc.is(CREATURE)
                && (c.power.unwrap_or(0) > xc.power.unwrap_or(0) || c.toughness.unwrap_or(0) > xc.toughness.unwrap_or(0))
            {
                g.add_counters(x, "P1P1", 1);
            }
        }
    }
}

/// After a permanent went from the battlefield to the graveyard: persist, undying, modular.
pub fn on_dies(g: &mut Game, o: Oid, lki: Rc<Chars>) {
    let kws: Vec<&str> = lki.keywords.iter().map(|k| kw_base(k)).collect();
    let counters = if !g.objs[o].counters.is_empty() { g.objs[o].counters.clone() } else { Default::default() };
    let owner = g.objs[o].owner;
    if kws.contains(&"Modular") {
        let n = counters.get("P1P1").copied().unwrap_or(0);
        let mut tgts = Vec::new();
        for x in g.bf() {
            if g.objs[x].controller == owner {
                let c = g.ch(x);
                if c.is(ARTIFACT) && c.is(CREATURE) {
                    tgts.push(x);
                }
            }
        }
        if n != 0 && !tgts.is_empty() {
            let pw: Vec<f64> = tgts.iter().map(|x| g.ch(*x).power.unwrap_or(0) as f64).collect();
            let best = tgts[crate::effects::argmax_first(&pw)];
            g.add_counters(best, "P1P1", n);
        }
    }
    if g.objs[o].token || g.objs[o].zone != Zone::Graveyard {
        return;
    }
    if let Some(af) = lki.keywords.iter().find(|k| k.starts_with("Afterlife")) {
        let n = af.split(':').nth(1).filter(|s| s.bytes().all(|b| b.is_ascii_digit()) && !s.is_empty()).and_then(|s| s.parse().ok()).unwrap_or(1);
        let ctx = Ctx::plain(Some(o), owner);
        g.create_tokens("wb_1_1_spirit_flying", n, &ctx, false, false, None, None, None);
    }
    if kws.contains(&"Persist") && counters.get("M1M1").copied().unwrap_or(0) == 0 {
        if let Some(n) = g.mv(o, Zone::Battlefield, None) {
            g.add_counters(n, "M1M1", 1);
        }
    } else if kws.contains(&"Undying") && counters.get("P1P1").copied().unwrap_or(0) == 0 {
        if let Some(n) = g.mv(o, Zone::Battlefield, None) {
            g.add_counters(n, "P1P1", 1);
        }
    }
}

// ============================================================================ upkeep, attacks, draws, discards
pub fn upkeep(g: &mut Game) {
    for o in g.bf() {
        if g.objs[o].controller != 0 {
            continue;
        }
        let c = g.ch(o);
        if let Some(cu) = kw_val(&c, "Cumulative upkeep") {
            g.add_counters(o, "AGE", 1);
            let age = g.objs[o].counters.get("AGE").copied().unwrap_or(0);
            let cost = A::Cost::new(cu.first().map(|s| s.as_str()).unwrap_or("0"));
            let mut mana = Vec::new();
            for _ in 0..age {
                mana.extend(cost.mana.iter().cloned());
            }
            let ctx = kctx(g, o);
            let ok = ai::value(g, o) > 0.5
                && (mana.is_empty() || A::plan_payment(g, 0, &mana, Some(o), None).is_some())
                && A::can_pay_parts(g, 0, &cost, o, &ctx);
            if ok {
                if !mana.is_empty() {
                    A::pay_mana(g, 0, &mana, Some(o));
                }
                let reps = if cost.parts.is_empty() { 0 } else { age };
                for _ in 0..reps {
                    let mut ctx = kctx(g, o);
                    A::pay_parts(g, 0, &cost, o, &mut ctx);
                }
            } else {
                g.sacrifice(o);
                continue;
            }
        }
        if let Some(ec) = kw_val(&c, "Echo") {
            if let Some(t) = g.objs[o].chosen_i("echo") {
                if t < g.turn {
                    g.objs[o].chosen.shift_remove("echo");
                    let cost = A::Cost::new(ec.first().map(|s| s.as_str()).unwrap_or("0"));
                    if !(!cost.mana.is_empty() && A::pay_mana(g, 0, &cost.mana, Some(o))) {
                        g.sacrifice(o);
                        continue;
                    }
                }
            }
        }
        if kw_val(&c, "Vanishing").is_some() {
            let t = g.objs[o].counters.entry("TIME".into()).or_insert(0);
            *t -= 1;
            if *t <= 0 {
                g.sacrifice(o);
                continue;
            }
        }
        if kw_val(&c, "Impending").is_some() && g.objs[o].counters.get("TIME").copied().unwrap_or(0) != 0 {
            *g.objs[o].counters.get_mut("TIME").unwrap() -= 1;
        }
    }
    // suspended cards: remove a time counter; cast it free when the last one goes
    for o in g.players[0].exile.clone() {
        if g.objs[o].chosen_true("suspended") && g.objs[o].counters.get("TIME").copied().unwrap_or(0) > 0 {
            let t = g.objs[o].counters.get_mut("TIME").unwrap();
            *t -= 1;
            if *t <= 0 {
                g.objs[o].chosen.shift_remove("suspended");
                A::cast(g, o, Some("free"), true, None, None, true);
                g.flush_triggers();
            }
        }
    }
    g.bump();
}

pub fn on_attack(g: &mut Game, o: Oid) {
    let c = g.ch(o);
    if kw_has(&c, "Training") {
        let mut any = false;
        for x in g.bf() {
            if g.objs[x].attacking && x != o && g.ch(x).power.unwrap_or(0) > c.power.unwrap_or(0) {
                any = true;
                break;
            }
        }
        if any {
            g.add_counters(o, "P1P1", 1);
        }
    }
    if kw_has(&c, "Mentor") {
        let mut lesser = Vec::new();
        for x in g.bf() {
            if g.objs[x].attacking && x != o && g.ch(x).power.unwrap_or(0) < c.power.unwrap_or(0) {
                lesser.push(x);
            }
        }
        if let Some(&l) = lesser.first() {
            g.add_counters(l, "P1P1", 1);
        }
    }
    if let Some(fb) = kw_val(&c, "Firebending") {
        let ctx = kctx(g, o);
        let n = g.amount(fb.first().map(|s| s.as_str()).unwrap_or("1"), &ctx);
        g.add_mana("R", n, None, Some(o));
        g.objs[o].chosen.insert("firebend_mana", CV::B(true));
    }
}

/// Miracle: the first card drawn in a turn can be cast for its miracle cost right away.
pub fn on_draw(g: &mut Game, o: Oid, first: bool) {
    if !first {
        return;
    }
    let c = g.base_cached(o);
    let Some(mir) = kw_val(&c, "Miracle").filter(|m| !m.is_empty()) else { return };
    if ai::value(g, o) > 1.0 {
        let cost = A::Cost::new(&mir[0]);
        let owner = g.objs[o].owner;
        if A::plan_payment(g, owner, &cost.mana, Some(o), None).is_some() {
            A::cast(g, o, Some("miracle"), false, None, None, true);
        }
    }
}

/// Madness: a discarded card with madness can be cast for its madness cost.
pub fn on_discard(g: &mut Game, o: Oid) {
    let c = g.base_cached(o);
    let Some(md) = kw_val(&c, "Madness").filter(|m| !m.is_empty()) else { return };
    if ai::value(g, o) > 0.5 {
        let cost = A::Cost::new(&md[0]);
        let owner = g.objs[o].owner;
        if A::plan_payment(g, owner, &cost.mana, Some(o), None).is_some() && g.objs[o].zone == Zone::Graveyard {
            A::cast(g, o, Some("madness"), false, None, None, true);
        }
    }
}

// ============================================================================ activated keyword abilities
fn syn(pairs: &[(&str, &str)]) -> Chain {
    Rc::new(vec![P::from(pairs)])
}

/// (chain, cost string, key) for activated keyword abilities usable from the object's zone.
pub fn keyword_abilities(g: &mut Game, _me: Pid, o: Oid, c: &Chars) -> Vec<(Chain, String, String)> {
    let mut out = Vec::new();
    let z = g.objs[o].zone;
    for k in c.keywords.iter() {
        let p: Vec<&str> = k.split(':').collect();
        let name = p[0];
        let arg = p.get(1).copied().unwrap_or("");
        match z {
            Zone::Graveyard => match name {
                "Unearth" => out.push((
                    syn(&[("_kind", "AB"), ("_api", "_Unearth"), ("SorcerySpeed", "True"), ("ActivationZone", "Graveyard")]),
                    arg.to_string(),
                    "unearth".to_string(),
                )),
                "Eternalize" | "Embalm" | "Encore" => {
                    let api = format!("_{}", name);
                    out.push((
                        syn(&[("_kind", "AB"), ("_api", &api), ("SorcerySpeed", "True"), ("ActivationZone", "Graveyard")]),
                        format!("{} ExileFromGrave<1/CARDNAME>", arg),
                        name.to_lowercase(),
                    ));
                }
                _ => {}
            },
            Zone::Hand => match name {
                "Transmute" => {
                    let ct = format!("Card.cmcEQ{}", c.cmc);
                    out.push((
                        syn(&[
                            ("_kind", "AB"),
                            ("_api", "ChangeZone"),
                            ("Origin", "Library"),
                            ("Destination", "Hand"),
                            ("SorcerySpeed", "True"),
                            ("ChangeType", &ct),
                            ("ChangeNum", "1"),
                            ("ActivationZone", "Hand"),
                        ]),
                        format!("{} Discard<1/CARDNAME>", arg),
                        "transmute".into(),
                    ));
                }
                "Foretell" => out.push((
                    syn(&[("_kind", "AB"), ("_api", "_Foretell"), ("ActivationZone", "Hand"), ("PlayerTurn", "True")]),
                    "2".into(),
                    "foretell".into(),
                )),
                "Plot" => out.push((
                    syn(&[("_kind", "AB"), ("_api", "_Plot"), ("ActivationZone", "Hand"), ("SorcerySpeed", "True")]),
                    arg.to_string(),
                    "plot".into(),
                )),
                "Suspend" if p.len() > 2 => out.push((
                    syn(&[("_kind", "AB"), ("_api", "_Suspend"), ("ActivationZone", "Hand"), ("_n", p[1])]),
                    p[2].to_string(),
                    "suspend".into(),
                )),
                "Morph" | "Disguise" | "Megamorph" => out.push((
                    syn(&[("_kind", "AB"), ("_api", "_FaceDown"), ("ActivationZone", "Hand"), ("SorcerySpeed", "True")]),
                    "3".into(),
                    "morph".into(),
                )),
                _ => {}
            },
            Zone::Battlefield => match name {
                "Station" => out.push((
                    syn(&[("_kind", "AB"), ("_api", "_Station"), ("SorcerySpeed", "True")]),
                    "tapXType<1/Creature.Other+untapped>".into(),
                    "station".into(),
                )),
                "Saddle" => out.push((
                    syn(&[("_kind", "AB"), ("_api", "_Saddle"), ("SorcerySpeed", "True"), ("_n", arg)]),
                    format!("tapXType<1/Creature.Other+untapped+powerGE{}>", if arg.is_empty() { "1" } else { arg }),
                    "saddle".into(),
                )),
                "Reconfigure" => out.push((
                    syn(&[("_kind", "AB"), ("_api", "Attach"), ("ValidTgts", "Creature.YouCtrl+Other"), ("SorcerySpeed", "True"), ("_equip", "True")]),
                    arg.to_string(),
                    "reconfigure".into(),
                )),
                "Level up" => out.push((
                    syn(&[("_kind", "AB"), ("_api", "PutCounter"), ("Defined", "Self"), ("CounterType", "LEVEL"), ("CounterNum", "1"), ("SorcerySpeed", "True")]),
                    arg.to_string(),
                    "levelup".into(),
                )),
                "Outlast" => out.push((
                    syn(&[("_kind", "AB"), ("_api", "PutCounter"), ("Defined", "Self"), ("CounterType", "P1P1"), ("CounterNum", "1"), ("SorcerySpeed", "True")]),
                    format!("{} T", arg),
                    "outlast".into(),
                )),
                "Class" if p.len() > 3 => {
                    let level = int_or(&p, 1, 2);
                    if g.objs[o].class_level == level - 1 {
                        let lv = level.to_string();
                        let grant = p[3..].join(":");
                        out.push((
                            syn(&[("_kind", "AB"), ("_api", "_LevelUp"), ("SorcerySpeed", "True"), ("_level", &lv), ("_grant", &grant)]),
                            p[2].to_string(),
                            format!("class:{}", level),
                        ));
                    }
                }
                _ => {}
            },
            _ => {}
        }
    }
    if g.objs[o].face_down && z == Zone::Battlefield {
        for k in g.objs[o].cd.keywords.clone() {
            let p: Vec<&str> = k.split(':').collect();
            if matches!(p[0], "Morph" | "Disguise" | "Megamorph") && p.len() > 1 {
                let mega = if p[0] == "Megamorph" { "True" } else { "" };
                out.push((syn(&[("_kind", "AB"), ("_api", "_FaceUp"), ("_mega", mega)]), p[1].to_string(), "faceup".into()));
            }
        }
    }
    out
}

/// The engine-internal abilities above.
pub fn run_keyword_api(g: &mut Game, p: &Params, ctx: &mut Ctx) -> bool {
    let api = p.api().to_string();
    let Some(o) = ctx.src else { return false };
    match api.as_str() {
        "_Unearth" => {
            if let Some(n) = g.mv(o, Zone::Battlefield, Some(ctx)) {
                g.objs[n].temp = Some("exile".into());
                let ts = g.next_ts();
                g.effects.push(Rc::new(Eff::pump(vec![n], 0, 0, vec!["Haste".into()], ts, n, "perm")));
            }
        }
        "_Eternalize" | "_Embalm" => {
            let made = crate::effects::copy_permanent(g, &P::from(&[("_api", "CopyPermanent"), ("Defined", "Self")]), ctx);
            for t in made {
                let ts = g.next_ts();
                let mut e = Eff::pump(vec![t], 0, 0, vec![], ts, t, "perm");
                e.types = vec!["zombie".into()];
                if api == "_Eternalize" {
                    e.set_pt = Some((4, 4));
                }
                g.effects.push(Rc::new(e));
            }
        }
        "_Encore" => {
            for _ in g.alive_opps() {
                let made =
                    crate::effects::copy_permanent(g, &P::from(&[("_api", "CopyPermanent"), ("Defined", "Self"), ("PumpKeywords", "Haste")]), ctx);
                for t in made {
                    g.objs[t].temp = Some("sacrifice".into());
                }
            }
        }
        "_Foretell" => {
            g.mv(o, Zone::Exile, Some(ctx));
            let t = g.turn;
            g.objs[o].chosen.insert("foretold", CV::I(t));
        }
        "_Plot" => {
            g.mv(o, Zone::Exile, Some(ctx));
            let t = g.turn;
            g.objs[o].chosen.insert("plotted", CV::I(t));
        }
        "_Suspend" => {
            g.mv(o, Zone::Exile, Some(ctx));
            g.objs[o].chosen.insert("suspended", CV::B(true));
            let n: i64 = p.or("_n", "1").parse().unwrap_or(1);
            g.objs[o].counters.insert("TIME".into(), n);
        }
        "_FaceDown" => {
            g.objs[o].face_down = true;
            g.mv(o, Zone::Battlefield, Some(ctx));
        }
        "_FaceUp" => {
            g.objs[o].face_down = false;
            if p.has("_mega") {
                g.add_counters(o, "P1P1", 1);
            }
            g.bump();
            let mut t = Trig::new("TurnFaceUp");
            t.card = Some(o);
            g.fire(t);
        }
        "_Station" => {
            let tapped = ctx.tapped_cost.clone().unwrap_or_default();
            let mut n = 0;
            for x in tapped {
                n += g.ch(x).power.unwrap_or(0);
            }
            if n != 0 {
                g.add_counters(o, "CHARGE", n);
            }
        }
        "_Saddle" => {
            let t = g.turn;
            g.objs[o].chosen.insert("saddled", CV::I(t));
            g.bump();
        }
        "_LevelUp" => {
            let level: i64 = p.s("_level").parse().unwrap_or(2);
            g.objs[o].class_level = level;
            let grant = p.s("_grant").to_string();
            let sv = g.ch(o).svars.clone();
            let svm = sv.borrow().clone();
            for part in grant.split(" & ") {
                let Some((key, names)) = part.split_once('$') else { continue };
                for n in names.trim().split(',') {
                    let n = n.trim();
                    let Some(body) = svm.get(n) else { continue };
                    let ts = g.next_ts();
                    let mut e = Eff::holder(o, ts, "leaves", sv.clone());
                    match key.trim() {
                        "AddStaticAbility" => e.statics = vec![rparams(body)],
                        "AddTrigger" => {
                            let mut t = params(body);
                            t.exec = Some(Rc::new(match t.get("Execute").and_then(|x| svm.get(x)) {
                                Some(b) => chain_of(rparams(b), &sv),
                                None => vec![],
                            }));
                            t.svars = Some(sv.clone());
                            e.triggers = vec![Rc::new(t)];
                        }
                        "AddAbility" => {
                            e.statics = vec![P::from(&[("Mode", "Continuous"), ("AffectedDefined", "Self"), ("Affected", "Card.Self"), ("AddAbility", n)])];
                        }
                        _ => continue,
                    }
                    g.effects.push(Rc::new(e));
                }
            }
            g.bump();
            if g.objs[o].class_level >= 2 {
                let mut t = Trig::new("ClassLevelGained");
                t.card = Some(o);
                g.fire(t);
            }
        }
        _ => return false,
    }
    true
}

pub fn extra_cast_hows(g: &mut Game, o: Oid, c: &Chars) -> Vec<String> {
    let mut hows: Vec<String> = Vec::new();
    let ob = &g.objs[o];
    match ob.zone {
        Zone::Hand => {
            if kw_val(c, "Overload").is_some() {
                hows.push("overload".into());
            }
        }
        Zone::Exile => {
            if ob.chosen_i("foretold").map(|t| t < g.turn).unwrap_or(false) && kw_val(c, "Foretell").is_some() {
                hows.push("foretell".into());
            }
            if ob.chosen_i("plotted").map(|t| t < g.turn).unwrap_or(false) {
                hows.push("plotted".into());
            }
        }
        Zone::Graveyard => {
            if kw_val(c, "Harmonize").is_some() {
                hows.push("harmonize".into());
            }
            let owner = ob.owner;
            if kw_val(c, "Jump-start").is_some() && !g.players[owner].hand.is_empty() {
                hows.push("jumpstart".into());
            }
            if kw_val(c, "Retrace").is_some() {
                let hand = g.players[owner].hand.clone();
                for x in hand {
                    if g.base_cached(x).is(LAND) {
                        hows.push("retrace".into());
                        break;
                    }
                }
            }
        }
        _ => {}
    }
    if g.objs[o].zone == Zone::Hand {
        if kw_val(c, "Blitz").is_some() {
            hows.push("blitz".into());
        }
        if kw_val(c, "Spectacle").is_some() && g.opps().any(|p| g.players[p].life_lost_turn != 0) {
            hows.push("spectacle".into());
        }
    }
    hows
}
