//! Finding and running combo lines by search (port of goldfish/rules/combo.py): the engine plays the loop
//! out under the real rules on copies of the game.

use crate::actions as A;
use crate::ai;
use crate::core::*;
use std::collections::HashSet;

#[derive(Clone, PartialEq, Eq, Hash)]
struct Sig {
    bf: Vec<(String, bool, Vec<(String, i64)>, bool)>,
    hand: Vec<String>,
    gy: Vec<String>,
    cmd: Vec<String>,
    stack: usize,
}

fn sig(g: &Game) -> Sig {
    let me = &g.players[0];
    let mut bf: Vec<(String, bool, Vec<(String, i64)>, bool)> = g
        .battlefield
        .iter()
        .filter(|o| g.objs[**o].controller == 0 && !g.objs[**o].token)
        .map(|o| {
            let ob = &g.objs[*o];
            let mut cs: Vec<(String, i64)> =
                ob.counters.iter().filter(|(k, v)| k.as_str() != "P1P1" && k.as_str() != "LOYALTY" && **v != 0).map(|(k, v)| (k.clone(), *v)).collect();
            cs.sort();
            (ob.name().to_string(), ob.tapped, cs, ob.attached.is_some())
        })
        .collect();
    bf.sort();
    let names = |v: &Vec<Oid>, skip_tokens: bool| {
        let mut n: Vec<String> = v.iter().filter(|o| !skip_tokens || !g.objs[**o].token).map(|o| g.objs[*o].name().to_string()).collect();
        n.sort();
        n
    };
    Sig { bf, hand: names(&me.hand, false), gy: names(&me.graveyard, true), cmd: names(&me.command, false), stack: g.stack.len() }
}

#[derive(Clone, Copy)]
struct Gain {
    pool: f64,
    opp: f64,
    life: f64,
    tokens: f64,
    power: f64,
    p1p1: f64,
    hand: f64,
    storm: f64,
    energy: f64,
}

fn gain(g: &mut Game) -> Gain {
    let mut toks = 0;
    let mut power = 0;
    let mut p1p1 = 0;
    for o in g.bf() {
        if g.objs[o].controller != 0 {
            continue;
        }
        if g.objs[o].token {
            toks += 1;
        }
        let c = g.ch(o);
        if c.is(crate::data::CREATURE) {
            power += c.power.unwrap_or(0);
        }
        p1p1 += g.objs[o].counters.get("P1P1").copied().unwrap_or(0);
    }
    let mut opp = 0.0;
    for p in g.opps() {
        let pl = &g.players[p];
        opp -= pl.life.max(0) as f64 + (pl.poison * 4) as f64 + pl.counters.get("milled").copied().unwrap_or(0) as f64 * 0.5;
    }
    let me = &g.players[0];
    Gain {
        pool: g.pool.len() as f64,
        opp,
        life: me.life as f64,
        tokens: toks as f64,
        power: power as f64,
        p1p1: p1p1 as f64,
        hand: me.hand.len() as f64,
        storm: g.spells_cast_turn as f64,
        energy: me.energy as f64,
    }
}

/// b gains on a in something and loses nothing that matters.
fn better(a: &Gain, b: &Gain) -> bool {
    if b.opp < a.opp - 1e-9 || b.life < a.life - 10.0 {
        return false;
    }
    if b.pool < a.pool && b.opp <= a.opp {
        return false;
    }
    let pa = [a.pool, a.opp, a.tokens, a.power, a.p1p1, a.hand, a.storm, a.energy, a.life];
    let pb = [b.pool, b.opp, b.tokens, b.power, b.p1p1, b.hand, b.storm, b.energy, b.life];
    pa.iter().zip(pb.iter()).any(|(x, y)| *y > *x + 1e-9)
}

#[derive(Clone, PartialEq)]
enum Action {
    Cast(Oid, String),
    Act(Oid, String),
    Mana(Oid, u64),
}

fn actions(g: &mut Game, pieces: &HashSet<String>) -> Vec<Action> {
    let mut out = Vec::new();
    let me = &g.players[0];
    let mut objs = me.hand.clone();
    objs.extend(me.command.iter());
    objs.extend(me.graveyard.iter());
    for o in objs {
        if !pieces.is_empty() && !pieces.contains(g.objs[o].name()) {
            continue;
        }
        for how in A::castable_zones(g, 0, o) {
            let x = ai::choose_x(g, o, &how);
            if A::can_cast(g, o, &how, x, false, false).is_some() {
                out.push(Action::Cast(o, how));
            }
        }
    }
    for (o, ch, cost, key) in A::activatable(g, 0) {
        if !pieces.is_empty() && !pieces.contains(g.objs[o].name()) && g.objs[o].zone != Zone::Battlefield {
            continue;
        }
        if A::can_activate(g, 0, o, &ch, &cost, &key, 0) {
            out.push(Action::Act(o, key));
        }
    }
    for s in A::mana_sources(g, 0, None, false) {
        if !pieces.is_empty() && !pieces.contains(g.objs[s.o].name()) {
            continue;
        }
        out.push(Action::Mana(s.o, s.p.as_ref().map(|p| p.id).unwrap_or(0)));
    }
    out
}

fn present(g: &Game, o: Oid) -> bool {
    let me = &g.players[0];
    g.battlefield.contains(&o) || me.hand.contains(&o) || me.command.contains(&o) || me.graveyard.contains(&o) || me.exile.contains(&o)
}

fn apply(g: &mut Game, act: &Action) -> bool {
    let ok = match act {
        Action::Cast(o, how) => {
            if !present(g, *o) {
                return false;
            }
            let x = ai::choose_x(g, *o, how);
            A::cast(g, *o, Some(how), false, Some(x), None, false)
        }
        Action::Act(o, key) => {
            if !present(g, *o) {
                return false;
            }
            let mut r = false;
            for (x, ch, cost, k2) in A::activatable(g, 0) {
                if x == *o && k2 == *key {
                    let xv = ai::choose_ab_x(g, *o, &ch, &cost, key);
                    r = A::activate(g, 0, *o, &ch, &cost, key, xv);
                    break;
                }
            }
            r
        }
        Action::Mana(o, pid) => {
            if !present(g, *o) {
                return false;
            }
            let srcs: Vec<A::Src> = A::mana_sources(g, 0, None, false).into_iter().filter(|s| s.o == *o).collect();
            match srcs.iter().find(|s| s.p.as_ref().map(|p| p.id).unwrap_or(0) == *pid).or(srcs.first()) {
                Some(s) => {
                    let s = s.clone();
                    A::activate_mana(g, 0, &s)
                }
                None => false,
            }
        }
    };
    if ok {
        g.flush_triggers();
        g.sba();
    }
    ok
}

enum Found {
    Win(Vec<Action>),
    Loop(Vec<Action>),
    Progress(Vec<Action>),
}

/// Fewest pieces still missing from any combo the player knows (port of combo.py _miss).
fn miss(g: &Game) -> usize {
    let a = ai::ai(g);
    if a.combos.is_empty() {
        return 99;
    }
    let mut have: HashSet<String> = HashSet::new();
    for &x in &g.battlefield {
        if g.objs[x].controller == 0 {
            have.insert(g.objs[x].name().to_string());
        }
    }
    for &x in g.players[0].hand.iter().chain(g.players[0].command.iter()) {
        have.insert(g.objs[x].name().to_string());
    }
    a.combos.iter().map(|cb| cb.iter().filter(|sl| sl.is_disjoint(&have)).count()).min().unwrap_or(99)
}

/// A winning line or a gaining loop from here, as a list of actions, or None.
fn search(g: &mut Game, pieces: &HashSet<String>, depth: usize, budget: usize) -> Option<Found> {
    let start_sig = sig(g);
    let start_gain = gain(g);
    let mut nodes = 0usize;
    let saved = g.logging;
    g.logging = false;

    #[allow(clippy::too_many_arguments)]
    fn dfs(
        gc: &mut Game,
        path: &[Action],
        seen: &HashSet<Sig>,
        pieces: &HashSet<String>,
        nodes: &mut usize,
        budget: usize,
        depth: usize,
        start_sig: &Sig,
        start_gain: &Gain,
        prog: &mut (Option<Vec<Action>>, usize),
    ) -> Option<Found> {
        if *nodes >= budget {
            return None;
        }
        for act in actions(gc, pieces) {
            if *nodes >= budget {
                return None;
            }
            *nodes += 1;
            let mut c2 = gc.clone();
            c2.logging = false;
            if !apply(&mut c2, &act) {
                continue;
            }
            let mut p2 = path.to_vec();
            p2.push(act);
            if c2.won {
                return Some(Found::Win(p2));
            }
            if c2.lost || c2.players[0].life <= 0 {
                continue;
            }
            let m2 = miss(&c2);
            if m2 < prog.1 {
                *prog = (Some(p2.clone()), m2);
            }
            let s2 = sig(&c2);
            if s2 == *start_sig {
                let g2 = gain(&mut c2);
                if better(start_gain, &g2) {
                    return Some(Found::Loop(p2));
                }
            }
            if seen.contains(&s2) || p2.len() >= depth {
                continue;
            }
            let mut seen2 = seen.clone();
            seen2.insert(s2);
            if let Some(r) = dfs(&mut c2, &p2, &seen2, pieces, nodes, budget, depth, start_sig, start_gain, prog) {
                return Some(r);
            }
        }
        None
    }
    let mut seen = HashSet::new();
    seen.insert(start_sig.clone());
    let mut gc = g.clone();
    let mut prog: (Option<Vec<Action>>, usize) = (None, miss(g));
    let r = dfs(&mut gc, &[], &seen, pieces, &mut nodes, budget, depth, &start_sig, &start_gain, &mut prog);
    g.logging = saved;
    if r.is_none() {
        if let (Some(p), _) = prog {
            if !p.is_empty() {
                return Some(Found::Progress(p));
            }
        }
    }
    r
}

fn remap_live(g: &mut Game, act: &Action) -> Action {
    if let Action::Mana(o, _) = act {
        let srcs: Vec<A::Src> = A::mana_sources(g, 0, None, false).into_iter().filter(|s| s.o == *o).collect();
        if let Some(s) = srcs.first() {
            return Action::Mana(*o, s.p.as_ref().map(|p| p.id).unwrap_or(0));
        }
    }
    act.clone()
}

/// Search for a line and play it on the real game; loops are repeated while they keep gaining.
pub fn run_line(g: &mut Game, pieces: &HashSet<String>, max_loops: usize) -> bool {
    let Some(r) = search(g, pieces, 6, 250) else { return false };
    match r {
        Found::Progress(path) => {
            g.say(|_| "combo line: progress".to_string());
            let mut done = 0;
            for act in &path {
                let a = remap_live(g, act);
                if !apply(g, &a) {
                    break;
                }
                done += 1;
            }
            done > 0
        }
        Found::Win(path) => {
            g.say(|_| "combo line: win".to_string());
            for act in &path {
                let a = remap_live(g, act);
                if !apply(g, &a) {
                    return true;
                }
            }
            true
        }
        Found::Loop(path) => {
            g.say(|_| "combo line: loop".to_string());
            let mut need = max_loops;
            for i in 0..max_loops {
                if i >= need {
                    return true;
                }
                let before = gain(g);
                let s = sig(g);
                for act in &path {
                    let a = remap_live(g, act);
                    if !apply(g, &a) {
                        return i > 0;
                    }
                    if g.won {
                        return true;
                    }
                }
                if g.won {
                    return true;
                }
                let after = gain(g);
                if sig(g) != s || !better(&before, &after) {
                    return i > 0;
                }
                if i == 0 {
                    let left: f64 = g.opps().filter(|p| !g.players[*p].lost).map(|p| g.players[p].life.max(0) as f64).sum();
                    let dmg = after.opp - before.opp;
                    let mana = after.pool - before.pool;
                    if dmg > 0.0 {
                        need = max_loops.min((left / dmg) as usize + 2);
                    } else if mana > 0.0 {
                        need = max_loops.min(((2.0 * left + 12.0) / mana) as usize + 2);
                    } else if after.tokens > before.tokens || after.power > before.power {
                        need = max_loops.min(60);
                    }
                }
            }
            true
        }
    }
}
