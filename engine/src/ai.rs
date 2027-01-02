//! The goldfish player (port of goldfish/rules/ai.py): mulligans, land drops, what to cast and activate,
//! targets, attacks. Card values come from the card's script plus known combos passed in by the caller.

use crate::actions as A;
use crate::core::*;
use crate::data::*;
use crate::effects::{argmax_first, argmin_first};
use std::cell::RefCell;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::rc::Rc;

pub struct Ai {
    pub combos: Vec<Vec<HashSet<String>>>,
    pub max_actions: usize,
    pub search: bool,
    pub vcache: RefCell<HashMap<(String, bool), f64>>,
    pub searched: RefCell<HashSet<(i64, Vec<String>, Vec<String>, bool)>>,
    pub priors: HashMap<String, f64>,
}

impl Ai {
    pub fn new(combos: Vec<Vec<Vec<String>>>, search: bool, priors: HashMap<String, f64>) -> Ai {
        let combos = combos
            .into_iter()
            .filter(|c| !c.is_empty())
            .map(|c| c.into_iter().map(|sl| sl.into_iter().collect::<HashSet<String>>()).collect())
            .collect();
        Ai { combos, max_actions: 160, search, vcache: RefCell::new(HashMap::new()), searched: RefCell::new(HashSet::new()), priors }
    }
}

pub fn ai(g: &Game) -> Rc<Ai> {
    g.ai.clone()
}

/// stable sort of items by a float key (Python `sorted(key=...)`)
pub fn sort_by_key_f<T: Clone>(items: &[T], keys: &[f64]) -> Vec<T> {
    let mut idx: Vec<usize> = (0..items.len()).collect();
    idx.sort_by(|a, b| keys[*a].partial_cmp(&keys[*b]).unwrap_or(std::cmp::Ordering::Equal));
    idx.into_iter().map(|i| items[i].clone()).collect()
}

// ------------------------------------------------------------------ values
/// How much casting or having this card helps a goldfish win, from its script.
pub fn value(g: &mut Game, o: Oid) -> f64 {
    let a = ai(g);
    let key = (g.objs[o].name().to_string(), g.turn <= 4);
    let cached = a.vcache.borrow().get(&key).copied();
    let base = match cached {
        Some(v) => v,
        None => {
            let c = g.base_cached(o);
            let early = g.turn <= 4;
            let mut v = 0.0;
            if c.is(LAND) {
                v = 1.0;
            }
            if c.is(CREATURE) {
                let p = c.power.unwrap_or(0) as f64;
                v += 1.0 + 1.2 * p + 0.2 * c.toughness.unwrap_or(0) as f64;
                if kw_has(&c, "Haste") {
                    v += 0.6 * p;
                }
                if kw_has(&c, "Double Strike") {
                    v += p;
                }
                if kw_has(&c, "Infect") {
                    v += 1.5 * p;
                }
                if kw_has(&c, "Defender") {
                    v -= 1.2 * p;
                }
            }
            if c.is(PLANESWALKER) {
                v += 3.0;
            }
            let mut chains: Vec<Chain> = (*c.abilities).clone();
            for t in c.triggers.iter() {
                chains.push(t.exec.clone().unwrap_or_default());
            }
            for ch in &chains {
                for p in ch.iter() {
                    v += ability_value_p(g, p, &c, early, o);
                }
            }
            for st in c.statics.iter() {
                match st.s("Mode") {
                    "Continuous" => {
                        let aff = st.s("Affected");
                        let head = aff.split('.').next().unwrap_or("");
                        if aff.contains("YouCtrl") && (aff.contains("Creature") || !matches!(head, "Land" | "Artifact" | "Enchantment")) {
                            if st.has("AddPower") {
                                v += 2.0;
                            }
                            if st.s("AddKeyword").contains("Haste") {
                                v += 1.5;
                            }
                            if st.s("AddKeyword").contains("Double Strike") {
                                v += 3.0;
                            }
                        }
                    }
                    "ReduceCost" => v += if early { 1.5 } else { 0.5 },
                    "Panharmonicon" => v += 1.5,
                    _ => {}
                }
            }
            for r in c.replacements.iter() {
                let ev = r.s("Event");
                if ev == "CreateToken" || ev == "AddCounter" {
                    v += 2.0;
                } else if ev == "DamageDone" && r.s("ValidTarget").contains("Opponent") {
                    v += 3.0;
                }
            }
            for k in c.keywords.iter() {
                if k == "Storm" || k == "Cascade" {
                    v += 2.0;
                }
            }
            if c.is(INSTANT) || c.is(SORCERY) {
                v -= 0.3;
            }
            v += 0.8 * a.priors.get(g.objs[o].name()).copied().unwrap_or(0.0);
            a.vcache.borrow_mut().insert(key, v);
            v
        }
    };
    let tb = if g.objs[o].zone != Zone::Battlefield { tutor_bonus(g, o) } else { 0.0 };
    base + combo_bonus(g, o) + tb
}

pub fn ability_value_p(g: &mut Game, p: &P, c: &Chars, early: bool, o: Oid) -> f64 {
    let api = p.api();
    let ctx = Ctx::new(Some(o), 0, c.svars.clone());
    let mut amt = |g: &mut Game, k: &str, d: &str| -> f64 { g.amount(p.or(k, d), &ctx).max(0) as f64 };
    match api {
        "Mana" => {
            let prod = p.or("Produced", "C");
            let mut n = if !p.s("Produced").starts_with("Combo") { prod.split_whitespace().count() as f64 } else { 1.0 };
            n = n.max(amt(g, "Amount", "1"));
            if p.is("_kind", "SP") {
                return 0.4 * n;
            }
            let cost = A::Cost::new(p.s("Cost"));
            if cost.parts.iter().any(|pt| pt.kind == "Sac") {
                return 0.6;
            }
            if !c.is(LAND) {
                (if early { 3.0 } else { 0.8 }) * n
            } else {
                0.0
            }
        }
        "ChangeZone" => {
            let (o_, d_) = (p.s("Origin"), p.s("Destination"));
            let ct = p.s("ChangeType");
            if o_.contains("Library") && d_ == "Battlefield" && ct.contains("Land") {
                return (if early { 3.0 } else { 1.0 }) * amt(g, "ChangeNum", "1").max(1.0);
            }
            if o_.contains("Library") && (d_ == "Hand" || d_ == "Library") {
                return if !ct.contains("Land") { 2.5 } else { 1.2 };
            }
            if o_.contains("Library") && d_ == "Battlefield" {
                return 4.0;
            }
            if o_ == "Graveyard" && d_ == "Battlefield" {
                let gy = g.players[0].graveyard.clone();
                for x in gy {
                    if g.base_cached(x).is(CREATURE) {
                        return 3.0;
                    }
                }
                return 0.2;
            }
            if o_ == "Hand" && d_ == "Battlefield" {
                return 3.0;
            }
            if o_ == "Battlefield" && p.has("ValidTgts") {
                return 0.0;
            }
            0.3
        }
        "Draw" => 1.2 * amt(g, "NumCards", "1"),
        "Dig" => 1.0,
        "Token" => {
            let mut n = amt(g, "TokenAmount", "1");
            if n == 0.0 {
                n = 2.0;
            }
            let td = token_def(p.s("TokenScript").split(',').next().unwrap_or(""));
            let pw = td.as_ref().and_then(|t| t.power).unwrap_or(0) as f64;
            if let Some(t) = &td {
                if t.types & CREATURE == 0 {
                    return 0.5 * n;
                }
            }
            n * (1.0 + 0.8 * pw)
        }
        "DealDamage" => {
            let vt = p.s("ValidTgts");
            if vt.contains("Player") || vt.contains("Any") || p.s("Defined").contains("Opponent") {
                0.8 * amt(g, "NumDmg", "0")
            } else {
                0.0
            }
        }
        "LoseLife" if p.s("Defined").contains("Opponent") => 0.8 * amt(g, "LifeAmount", "0") * (g.alive_opps().len().max(1) as f64),
        "PumpAll" => {
            let mut n = 0;
            for x in g.bf() {
                if g.ch(x).is(CREATURE) {
                    n += 1;
                }
            }
            1.0 + 0.6 * amt(g, "NumAtt", "0") * (n.max(1) as f64)
        }
        "WinsGame" => 30.0,
        "AddPhase" | "AddTurn" => 4.0,
        "CopyPermanent" => 3.0,
        "PutCounter" => 0.6 * amt(g, "CounterNum", "1"),
        "DestroyAll" | "ChangeZoneAll" if p.or("Origin", "Battlefield") == "Battlefield" => {
            let spec = if p.has("ValidCards") {
                p.s("ValidCards")
            } else if p.has("ChangeType") {
                p.s("ChangeType")
            } else {
                "Card"
            };
            let mut mine = 0;
            for x in g.bf() {
                if g.objs[x].controller == 0 && g.match_(Ent::O(x), spec, &ctx) {
                    mine += 1;
                }
            }
            -2.0 * mine as f64
        }
        "Play" => 2.0,
        "UntapAll" | "Untap" => 0.5,
        _ => 0.0,
    }
}

/// A tutor or dig that can find a combo piece we're missing is worth a lot more.
fn tutor_bonus(g: &mut Game, o: Oid) -> f64 {
    let a = ai(g);
    if a.combos.is_empty() {
        return 0.0;
    }
    let miss = missing_pieces(g);
    if miss.is_empty() {
        return 0.0;
    }
    let lib: Vec<Oid> = g.players[0].library.iter().copied().filter(|x| miss.contains(g.objs[*x].name())).collect();
    if lib.is_empty() {
        return 0.0;
    }
    let c = g.base_cached(o);
    let mut ctx = Ctx::new(Some(o), 0, c.svars.clone());
    ctx.x = 20;
    let mut best: f64 = 0.0;
    let mut chains: Vec<Chain> = (*c.abilities).clone();
    for t in c.triggers.iter() {
        chains.push(t.exec.clone().unwrap_or_default());
    }
    for ch in chains {
        for p in ch.iter() {
            let api = p.api();
            if api == "ChangeZone" && p.s("Origin").contains("Library") && matches!(p.s("Destination"), "Hand" | "Battlefield" | "Library") {
                let ct = if p.has("ChangeType") { p.s("ChangeType") } else { "Card" };
                let ct = ct.replace("cmcLEX", "cmcLE20").replace("cmcEQX", "cmcLE20");
                for &x in &lib {
                    let b = g.base_cached(x);
                    if g.match_with(Ent::O(x), &ct, &ctx, Some(&b)) {
                        best = best.max(15.0);
                        break;
                    }
                }
            } else if api == "Dig" || api == "DigUntil" {
                let cv = if p.has("ChangeValid") {
                    p.s("ChangeValid")
                } else if p.has("Valid") {
                    p.s("Valid")
                } else {
                    "Card"
                };
                for &x in &lib {
                    let b = g.base_cached(x);
                    if g.match_with(Ent::O(x), cv, &ctx, Some(&b)) {
                        best = best.max(6.0);
                        break;
                    }
                }
            }
        }
    }
    best
}

fn have(g: &Game) -> HashSet<String> {
    let mut h = HashSet::new();
    for &x in &g.battlefield {
        if g.objs[x].controller == 0 {
            h.insert(g.objs[x].name().to_string());
        }
    }
    for &x in g.players[0].hand.iter().chain(g.players[0].command.iter()) {
        h.insert(g.objs[x].name().to_string());
    }
    h
}

pub fn combo_bonus(g: &mut Game, o: Oid) -> f64 {
    let a = ai(g);
    if a.combos.is_empty() {
        return 0.0;
    }
    let mut hv = have(g);
    let name = g.objs[o].name().to_string();
    let mut best: f64 = 0.0;
    hv.insert(name.clone());
    for cb in &a.combos {
        if !cb.iter().any(|sl| sl.contains(&name)) {
            continue;
        }
        let missing = cb.iter().filter(|sl| sl.is_disjoint(&hv)).count();
        best = best.max(match missing {
            0 => 40.0,
            1 => 6.0,
            _ => 1.0,
        });
    }
    best
}

/// Combos whose every piece is on the battlefield, in hand or in the command zone.
pub fn assembled(g: &Game) -> Vec<BTreeSet<String>> {
    let a = ai(g);
    let hv = have(g);
    let mut out = Vec::new();
    for cb in &a.combos {
        if cb.iter().all(|sl| !sl.is_disjoint(&hv)) {
            let mut s = BTreeSet::new();
            for sl in cb {
                for n in sl.intersection(&hv) {
                    s.insert(n.clone());
                }
            }
            out.push(s);
        }
    }
    out
}

// ------------------------------------------------------------------ mulligans
pub fn keep(g: &mut Game, hand: &[Oid], mulls: usize) -> bool {
    let mut lands = 0;
    let mut cheap = 0;
    for &o in hand {
        let c = g.base_cached(o);
        if c.is(LAND) {
            lands += 1;
        } else if c.cmc <= 3 {
            cheap += 1;
        }
    }
    let n = hand.len();
    if mulls >= 2 {
        return true;
    }
    if n - mulls >= 7 {
        return (2..=5).contains(&lands) && cheap >= 1;
    }
    (1..=5).contains(&lands)
}

pub fn bottom(g: &mut Game, hand: &[Oid], k: usize) -> Vec<Oid> {
    let mut lands: Vec<Oid> = Vec::new();
    let mut spells: Vec<Oid> = Vec::new();
    for &o in hand {
        if g.base_cached(o).is(LAND) {
            lands.push(o);
        } else {
            spells.push(o);
        }
    }
    let keys: Vec<f64> = spells.iter().map(|o| -(g.base_cached(*o).cmc as f64)).collect();
    let mut spells = sort_by_key_f(&spells, &keys);
    let mut out = Vec::new();
    while out.len() < k {
        if lands.len() > 3 {
            out.push(lands.pop().unwrap());
        } else if !spells.is_empty() {
            out.push(spells.remove(0));
        } else if let Some(l) = lands.pop() {
            out.push(l);
        } else {
            break;
        }
    }
    out
}

// ------------------------------------------------------------------ main phase
pub fn try_combos(g: &mut Game) -> bool {
    let a = ai(g);
    if !a.search || a.combos.is_empty() {
        return false;
    }
    for pieces in assembled(g) {
        let on_bf: BTreeSet<String> = g.battlefield.iter().map(|o| g.objs[*o].name().to_string()).filter(|n| pieces.contains(n)).collect();
        let key = (g.turn, pieces.iter().cloned().collect::<Vec<_>>(), on_bf.iter().cloned().collect::<Vec<_>>(), !g.pool.is_empty());
        if a.searched.borrow().contains(&key) {
            continue;
        }
        let mut ok = true;
        for n in pieces.difference(&on_bf) {
            let cands: Vec<Oid> =
                g.players[0].hand.iter().chain(g.players[0].command.iter()).copied().filter(|o| g.objs[*o].name() == n).collect();
            let mut any = false;
            'outer: for o in cands {
                for h in A::castable_zones(g, 0, o) {
                    let x = choose_x(g, o, &h);
                    if A::can_cast(g, o, &h, x, false, false).is_some() {
                        any = true;
                        break 'outer;
                    }
                }
            }
            if !any {
                ok = false;
                break;
            }
        }
        if !ok {
            continue;
        }
        a.searched.borrow_mut().insert(key);
        let ps: HashSet<String> = pieces.iter().cloned().collect();
        if crate::combo::run_line(g, &ps, 250) {
            return true;
        }
    }
    false
}

pub fn main_phase(g: &mut Game) {
    let a = ai(g);
    let mut acts = 0;
    let mut tried: HashSet<(Oid, String)> = HashSet::new();
    while acts < a.max_actions && !g.won && !g.lost {
        acts += 1;
        if let Some(dl) = g.deadline {
            if now_secs() > dl {
                break;
            }
        }
        if try_combos(g) {
            continue;
        }
        if g.lands_played < g.land_drops {
            if let Some(land) = pick_land(g) {
                A::play_land(g, land, false);
                g.flush_triggers();
                g.sba();
                continue;
            }
        }
        enum Best {
            Cast(Oid, String),
            Act(Oid, Chain, A::Cost, String, i64),
        }
        let mut best: Option<(f64, Best)> = None;
        let me = &g.players[0];
        let mut cands: Vec<Oid> = me.hand.clone();
        cands.extend(me.command.iter());
        cands.extend(me.graveyard.iter());
        cands.extend(me.exile.iter());
        cands.extend(me.library.iter().take(1));
        for o in cands {
            if g.objs[o].zone == Zone::Library && g.ch(o).may_play.is_none() {
                continue;
            }
            for how in A::castable_zones(g, 0, o) {
                let x = choose_x(g, o, &how);
                if x == 0 && has_x(g, o) {
                    continue;
                }
                if A::can_cast(g, o, &how, x, false, false).is_none() {
                    continue;
                }
                let mut v = value(g, o);
                let c = g.base_cached(o);
                if (c.is(INSTANT) || c.is(SORCERY)) && v < 0.5 && !worth_spell(g, o) {
                    continue;
                }
                if how == "warp" && !c.is(CREATURE) {
                    v -= 0.2;
                }
                if how == "warp" {
                    // later on, warp only when the full cost can't be paid (Tannuk: every fatty for 3)
                    v += if g.turn <= 3 {
                        0.3
                    } else if A::can_cast(g, o, "hand", x, false, false).is_some() {
                        -0.5
                    } else {
                        -0.1
                    };
                }
                if how == "alt0" {
                    v += 0.4; // free (Dragon's Smile, Warped Space, Monolith)
                }
                if v > 0.2 && best.as_ref().map(|b| v > b.0).unwrap_or(true) {
                    best = Some((v, Best::Cast(o, how.clone())));
                }
            }
        }
        for (o, ch, cost, key) in A::activatable(g, 0) {
            let k2 = (o, key.clone());
            if !tried.is_empty() && tried.contains(&k2) && g.objs[o].activations.get(&key).copied().unwrap_or(0) > 25 {
                continue;
            }
            let v = ability_value(g, o, &ch, &cost);
            if v <= 0.2 {
                continue;
            }
            if let Some(b) = &best {
                if v <= b.0 {
                    continue;
                }
            }
            let x = choose_ab_x(g, o, &ch, &cost, &key);
            if !A::can_activate(g, 0, o, &ch, &cost, &key, x) {
                continue;
            }
            best = Some((v, Best::Act(o, ch, cost, key, x)));
        }
        let Some((_, b)) = best else { break };
        let ok = match b {
            Best::Cast(o, how) => {
                let x = choose_x(g, o, &how);
                A::cast(g, o, Some(&how), false, Some(x), None, false)
            }
            Best::Act(o, ch, cost, key, x) => {
                let ok = A::activate(g, 0, o, &ch, &cost, &key, x);
                tried.insert((o, key));
                ok
            }
        };
        if !ok {
            break;
        }
        g.flush_triggers();
        g.sba();
    }
}

fn worth_spell(g: &mut Game, o: Oid) -> bool {
    let c = g.base_cached(o);
    c.abilities.iter().any(|ch| {
        ch.iter().any(|p| matches!(p.api(), "Draw" | "Token" | "ChangeZone" | "Mana" | "PumpAll" | "AddPhase" | "WinsGame" | "Dig" | "Play"))
    })
}

pub fn ability_value(g: &mut Game, o: Oid, ch: &Chain, cost: &A::Cost) -> f64 {
    let c = if g.objs[o].zone == Zone::Battlefield { g.ch(o) } else { g.base_cached(o) };
    let p = &ch[0];
    if p.has("_equip") {
        let mut best = 0;
        let mut any = false;
        for x in g.bf() {
            if g.objs[x].controller == 0 {
                let xc = g.ch(x);
                if xc.is(CREATURE) {
                    let pw = xc.power.unwrap_or(0);
                    if !any || pw > best {
                        best = pw;
                    }
                    any = true;
                }
            }
        }
        let mut eq_pow = 0;
        let ctx = Ctx::new(Some(o), 0, c.svars.clone());
        for st in c.statics.iter() {
            if st.has("AddPower") {
                eq_pow += g.amount(st.s("AddPower"), &ctx);
            }
            if st.s("AddKeyword").contains("Double Strike") || st.s("AddKeyword").contains("Haste") {
                eq_pow += 2;
            }
        }
        if g.objs[o].attached.is_some() {
            return 0.0;
        }
        return if g.phase == "Main1" && best > 0 { 1.0 + eq_pow as f64 } else { 0.1 };
    }
    if p.has("_crew") {
        return 0.0;
    }
    if p.has("_cycle") {
        let hand_small = g.players[0].hand.len() < 3;
        if hand_small {
            return 0.3;
        }
        if c.is(LAND) {
            let mut n = 0;
            for x in g.bf() {
                if g.objs[x].controller == 0 && g.ch(x).is(LAND) {
                    n += 1;
                }
            }
            if n > 5 {
                return 0.3;
            }
        }
        return 0.0;
    }
    let early = g.turn <= 4;
    let mut v = 0.0;
    let ctx = Ctx::new(Some(o), 0, c.svars.clone());
    for q in ch.iter() {
        v += ability_value_p(g, q, &c, early, o);
        if q.api() == "Pump" && g.phase == "Main1" {
            v += 0.3 * g.amount(q.or("NumAtt", "0"), &ctx) as f64;
        }
    }
    for part in &cost.parts {
        match part.kind.as_str() {
            "Sac" => {
                if part.spec.starts_with("CARDNAME") || part.spec == "Self" {
                    v -= if !c.is(LAND) { 0.5 * value(g, o).max(0.5) } else { 0.2 };
                } else {
                    v -= 1.5;
                }
            }
            "PayLife" => v -= 0.2 * (if A::is_num(&part.n) { part.n.parse::<f64>().unwrap_or(2.0) } else { 2.0 }),
            "Discard" => v -= 1.0,
            "SubCounter" if part.bit1() == "LOYALTY" => v += 0.5,
            "AddCounter" if part.bit1() == "M1M1" && c.is(CREATURE) => {
                let k = if A::is_num(&part.n) { part.n.parse().unwrap_or(1) } else { 1 };
                let k = g.replace_counter(o, "M1M1", k);
                if c.toughness.unwrap_or(0) - k <= 0 {
                    v -= 10.0;
                } else {
                    v -= 0.7 * k as f64;
                }
            }
            _ => {}
        }
    }
    for q in ch.iter() {
        if q.api() == "Untap" && q.or("Defined", "Self") == "Self" && !g.objs[o].tapped {
            v -= 0.5;
        }
    }
    if cost.tap && c.is(CREATURE) && g.objs[o].zone == Zone::Battlefield && g.phase == "Main1" && c.power.unwrap_or(0) >= 2 && !g.objs[o].sick {
        v -= 0.4 * c.power.unwrap_or(0) as f64;
    }
    if p.is("Planeswalker", "True") {
        v += 1.0;
    }
    v
}

pub fn choose_ab_x(g: &mut Game, o: Oid, ch: &Chain, cost: &A::Cost, key: &str) -> i64 {
    if !cost.mana.iter().any(|s| s == "X") {
        return 0;
    }
    let (mut lo, mut hi) = (0, A::available_mana(g, 0));
    while lo < hi {
        let mid = (lo + hi + 1) / 2;
        if A::can_activate(g, 0, o, ch, cost, key, mid) {
            lo = mid;
        } else {
            hi = mid - 1;
        }
    }
    lo
}

fn has_x(g: &mut Game, o: Oid) -> bool {
    let c = g.base_cached(o);
    let chain = A::spell_chain(g, o);
    c.mana_cost.iter().any(|s| s == "X") || chain.first().map(|p| p.s("Cost").contains('X')).unwrap_or(false)
}

pub fn choose_x(g: &mut Game, o: Oid, how: &str) -> i64 {
    if !has_x(g, o) {
        return 0;
    }
    let total = A::available_mana(g, 0);
    let h = if how == "free" { "hand" } else { how };
    let (mut lo, mut hi) = (0, total);
    while lo < hi {
        let mid = (lo + hi + 1) / 2;
        let ok = match A::total_cost(g, 0, o, h, mid, false, false) {
            Some(c) => A::plan_payment(g, 0, &c.mana, Some(o), None).is_some(),
            None => false,
        };
        if ok {
            lo = mid;
        } else {
            hi = mid - 1;
        }
    }
    lo
}

pub fn want_kick() -> bool {
    true
}

fn produced_colors(g: &mut Game, o: Oid, c: &Chars) -> u8 {
    let mut cols = 0u8;
    for ch in c.abilities.iter() {
        if let Some(p) = ch.first() {
            if p.api() == "Mana" {
                let ctx = Ctx::new(Some(o), 0, c.svars.clone());
                for u in crate::effects::produced_units(g, p, &ctx) {
                    for chr in u.chars() {
                        cols |= color_bit(chr);
                    }
                    if u.contains('C') {
                        cols |= 32;
                    }
                }
            }
        }
    }
    cols
}

pub fn pick_land(g: &mut Game) -> Option<Oid> {
    let hand = g.players[0].hand.clone();
    let mut n_lands = 0;
    for &x in &hand {
        if g.base_cached(x).is(LAND) {
            n_lands += 1;
        }
    }
    let mut lands = Vec::new();
    for &o in &hand {
        let is_land = g.base_cached(o).is(LAND);
        let cd = g.objs[o].cd.clone();
        let mdfc = cd.faces.len() > 1 && cd.alternate.as_deref() == Some("Modal") && cd.faces[1].types.to_lowercase().contains("land") && n_lands == 0;
        if is_land || mdfc {
            lands.push(o);
        }
    }
    if lands.is_empty() {
        return None;
    }
    let mut hv = 0u8;
    for x in g.bf() {
        if g.objs[x].controller == 0 {
            let c = g.ch(x);
            hv |= produced_colors(g, x, &c);
        }
    }
    let mut need = 0u8;
    for &o in &hand {
        for s in g.base_cached(o).mana_cost.iter() {
            for chr in s.chars() {
                need |= color_bit(chr);
            }
        }
    }
    let mut scores = Vec::new();
    for &o in &lands {
        let c = g.base_cached(o);
        let cols = produced_colors(g, o, &c);
        let mut s = 2.0 * ((need & !hv) & cols).count_ones() as f64 + 0.3 * (cols & need).count_ones() as f64;
        let taps = c.replacements.iter().any(|r| {
            r.is("Event", "Moved")
                && r.exec.as_ref().map(|e| e.iter().any(|x| x.api() == "Tap" && !x.has("UnlessCost") && !x.has("ConditionPresent"))).unwrap_or(false)
        });
        if taps {
            s += if g.turn == 1 { 0.5 } else { -1.0 };
        }
        if c.abilities.iter().any(|ch| ch.first().map(|p| p.api() == "ChangeZone").unwrap_or(false)) {
            s += 0.8;
        }
        if c.supertypes & BASIC == 0 {
            s += 0.2;
        }
        scores.push(s);
    }
    Some(lands[argmax_first(&scores)])
}

// ------------------------------------------------------------------ choices
pub fn want_trigger(_g: &mut Game, _it: &Item) -> bool {
    true
}

pub fn want_optional(_g: &mut Game, p: &P, _ctx: &Ctx) -> bool {
    let api = p.api();
    !(matches!(api, "Sacrifice" | "Discard" | "LoseLife") && p.or("Defined", "You") == "You")
}

pub fn want_pay_unless(g: &mut Game, cost: &A::Cost) -> bool {
    for part in &cost.parts {
        match part.kind.as_str() {
            "PayLife" => return g.players[0].life > 8,
            "Sac" if !part.spec.starts_with("CARDNAME") => return false,
            "ExileFromGrave" => return true,
            _ => {}
        }
    }
    true
}

/// True: put the new one into the graveyard.
pub fn legend_keep(g: &mut Game, keep: Oid, new: Oid) -> bool {
    let a: i64 = g.objs[keep].counters.values().sum();
    let b: i64 = g.objs[new].counters.values().sum();
    a >= b
}

pub fn choose_targets(g: &mut Game, p: &P, cands: &[Ent], mn: i64, mx: i64, ctx: &Ctx, harmful: bool) -> Option<Vec<Ent>> {
    let me = ctx.me;
    let mine = |g: &Game, c: &Ent| match c {
        Ent::P(p) => *p == me,
        Ent::O(o) => g.objs[*o].controller == me,
    };
    if harmful {
        let good: Vec<Ent> = cands.iter().copied().filter(|c| !mine(g, c)).collect();
        let keys: Vec<f64> = good.iter().map(|t| if let Ent::P(p) = t { g.players[*p].life as f64 } else { 0.0 }).collect();
        let good = sort_by_key_f(&good, &keys);
        if good.len() as i64 >= mn {
            let k = if mx != 0 { mn.max(mx.min(good.len() as i64)) } else { mn };
            let k = (k.max(1) as usize).min(good.len());
            return Some(good[..k].to_vec());
        }
        return None;
    }
    let own: Vec<Ent> = cands.iter().copied().filter(|c| mine(g, c)).collect();
    let rest: Vec<Ent> = cands.iter().copied().filter(|c| !own.contains(c)).collect();
    let keys: Vec<f64> = if p.api() == "ChangeZone" && p.is("Origin", "Graveyard") {
        own.iter().map(|o| if let Ent::O(o) = o { -value(g, *o) } else { 0.0 }).collect()
    } else {
        own.iter()
            .map(|o| {
                if let Ent::O(o) = o {
                    let c = g.ch(*o);
                    let sick = g.objs[*o].sick && !kw_has(&c, "Haste");
                    -(c.power.unwrap_or(0) as f64 + value(g, *o) * 0.1 - if sick { 3.0 } else { 0.0 })
                } else {
                    0.0
                }
            })
            .collect()
    };
    let mut order = sort_by_key_f(&own, &keys);
    order.extend(rest);
    let k = mn.max(1) as usize;
    if order.len() as i64 >= mn {
        Some(order.into_iter().take(k).collect())
    } else {
        None
    }
}

const BASICS: [(&str, u8); 5] = [("plains", 1), ("island", 2), ("swamp", 4), ("mountain", 8), ("forest", 16)];
fn basic_cols(subs: &BTreeSet<String>) -> u8 {
    BASICS.iter().filter(|(t, _)| subs.contains(*t)).fold(0, |a, (_, b)| a | b)
}

pub fn choose_cards(g: &mut Game, pool: &[Oid], k: usize, purpose: &str, ctx: Option<&Ctx>, p: Option<&P>, _min_n: usize) -> Vec<Oid> {
    if k == 0 || pool.is_empty() {
        return vec![];
    }
    if purpose == "ramp" {
        let mut hv = 0u8;
        for x in g.bf() {
            if g.objs[x].controller == 0 {
                hv |= basic_cols(&g.ch(x).subtypes);
            }
        }
        let mut need = 0u8;
        for o in g.players[0].hand.clone() {
            for s in g.base_cached(o).mana_cost.iter() {
                for chr in s.chars() {
                    need |= color_bit(chr);
                }
            }
        }
        let ident = g.color_identity();
        let keys: Vec<f64> = pool
            .iter()
            .map(|o| {
                let bc = basic_cols(&g.base_cached(*o).subtypes);
                -(3.0 * (bc & (need & !hv)).count_ones() as f64 + (bc & ident).count_ones() as f64)
            })
            .collect();
        let pool = sort_by_key_f(pool, &keys);
        let mut out: Vec<Oid> = Vec::new();
        let mut seen: HashSet<Vec<String>> = HashSet::new();
        for &o in &pool {
            let t: Vec<String> = g.base_cached(o).subtypes.iter().cloned().collect();
            if seen.contains(&t) && pool.len() > k {
                continue;
            }
            seen.insert(t);
            out.push(o);
            if out.len() == k {
                break;
            }
        }
        if out.len() == k {
            return out;
        }
        let mut all = out.clone();
        all.extend(pool.iter().copied().filter(|o| !out.contains(o)));
        return all.into_iter().take(k).collect();
    }
    let p_origin_lib = p.map(|p| p.or("Origin", "Library").starts_with("Library")).unwrap_or(false);
    if (purpose == "Graveyard" || purpose == "Exile") && ctx.is_some() && p.is_some() && p_origin_lib && p.unwrap().api() == "ChangeZone" {
        let keys: Vec<f64> = pool.iter().map(|o| -(g.base_cached(*o).power.unwrap_or(0) as f64)).collect();
        return sort_by_key_f(pool, &keys).into_iter().take(k).collect();
    }
    if matches!(purpose, "Graveyard" | "Exile" | "Library_bottom") || (purpose == "Library" && p.map(|p| p.is("Origin", "Hand")).unwrap_or(false)) {
        let keys: Vec<f64> = pool.iter().map(|o| value(g, *o)).collect();
        return sort_by_key_f(pool, &keys).into_iter().take(k).collect();
    }
    if purpose == "Battlefield" {
        let miss = missing_pieces(g);
        let keys: Vec<f64> = pool
            .iter()
            .map(|o| {
                -(value(g, *o) + g.base_cached(*o).power.unwrap_or(0) as f64 + if miss.contains(g.objs[*o].name()) { 50.0 } else { 0.0 })
            })
            .collect();
        return sort_by_key_f(pool, &keys).into_iter().take(k).collect();
    }
    if purpose == "copy" {
        let keys: Vec<f64> = pool.iter().map(|o| -value(g, *o)).collect();
        return sort_by_key_f(pool, &keys).into_iter().take(k).collect();
    }
    let missing = missing_pieces(g);
    let mana = A::available_mana(g, 0) + 1;
    let mut lands = 0;
    for x in g.bf() {
        if g.objs[x].controller == 0 && g.ch(x).is(LAND) {
            lands += 1;
        }
    }
    for x in g.players[0].hand.clone() {
        if g.base_cached(x).is(LAND) {
            lands += 1;
        }
    }
    let keys: Vec<f64> = pool
        .iter()
        .map(|o| {
            let c = g.base_cached(*o);
            let mut s = value(g, *o);
            if missing.contains(g.objs[*o].name()) {
                s += 50.0;
            }
            if c.is(LAND) {
                s = if lands < 4 { 4.0 } else { 0.5 };
            } else if c.cmc > mana + 2 {
                s -= 2.0;
            }
            -s
        })
        .collect();
    sort_by_key_f(pool, &keys).into_iter().take(k).collect()
}

pub fn missing_pieces(g: &Game) -> HashSet<String> {
    let a = ai(g);
    let hv = have(g);
    let mut best = 99usize;
    let mut out: HashSet<String> = HashSet::new();
    for cb in &a.combos {
        let miss: Vec<&HashSet<String>> = cb.iter().filter(|sl| sl.is_disjoint(&hv)).collect();
        let m = miss.len();
        if m > 0 && m < best {
            best = m;
            out = miss.iter().flat_map(|s| s.iter().cloned()).collect();
        } else if m == best && m > 0 {
            out.extend(miss.iter().flat_map(|s| s.iter().cloned()));
        }
    }
    out
}

pub fn choose_discard(g: &mut Game, pool: &[Oid], n: usize) -> Vec<Oid> {
    let mut lands_in_play = 0;
    for x in g.bf() {
        if g.objs[x].controller == 0 && g.ch(x).is(LAND) {
            lands_in_play += 1;
        }
    }
    let keys: Vec<f64> = pool
        .iter()
        .map(|o| {
            let c = g.base_cached(*o);
            if c.is(LAND) {
                if lands_in_play >= 5 {
                    0.5
                } else {
                    5.0
                }
            } else {
                value(g, *o) - 0.3 * ((c.cmc - lands_in_play - 2).max(0) as f64)
            }
        })
        .collect();
    sort_by_key_f(pool, &keys).into_iter().take(n).collect()
}

pub fn choose_sacrifice(g: &mut Game, pool: &[Oid], n: usize, ctx: Option<&Ctx>) -> Vec<Oid> {
    let src = ctx.and_then(|c| c.src);
    let mut p2: Vec<Oid> = pool.iter().copied().filter(|o| Some(*o) != src).collect();
    if let Some(s) = src {
        if pool.contains(&s) {
            p2.push(s);
        }
    }
    let vals: Vec<(bool, f64)> = p2.iter().map(|o| (!g.objs[*o].token, value(g, *o))).collect();
    let mut idx: Vec<usize> = (0..p2.len()).collect();
    idx.sort_by(|a, b| {
        vals[*a].0.cmp(&vals[*b].0).then(vals[*a].1.partial_cmp(&vals[*b].1).unwrap_or(std::cmp::Ordering::Equal))
    });
    idx.into_iter().take(n).map(|i| p2[i]).collect()
}

pub fn choose_exile_cost(g: &mut Game, pool: &[Oid], k: usize) -> Vec<Oid> {
    let keys: Vec<f64> = pool.iter().map(|o| value(g, *o)).collect();
    sort_by_key_f(pool, &keys).into_iter().take(k).collect()
}

pub fn scry(g: &mut Game, top: &[Oid]) -> (Vec<Oid>, Vec<Oid>) {
    let mut lands = 0;
    for x in g.bf() {
        if g.objs[x].controller == 0 && g.ch(x).is(LAND) {
            lands += 1;
        }
    }
    for x in g.players[0].hand.clone() {
        if g.base_cached(x).is(LAND) {
            lands += 1;
        }
    }
    let missing = missing_pieces(g);
    let (mut keep, mut away) = (Vec::new(), Vec::new());
    for &o in top {
        let c = g.base_cached(o);
        if missing.contains(g.objs[o].name()) {
            keep.push(o);
        } else if c.is(LAND) {
            if lands < 5 {
                keep.push(o);
            } else {
                away.push(o);
            }
            lands += 1;
        } else if c.cmc <= lands + 2 {
            keep.push(o);
        } else {
            away.push(o);
        }
    }
    (keep, away)
}

pub fn choose_modes(g: &mut Game, opts: &[(String, Chain)], k: usize, ctx: &Ctx) -> Vec<(String, Chain)> {
    let Some(src) = ctx.src else { return opts.iter().take(k).cloned().collect() };
    let mut mvs = Vec::new();
    for (_, ch) in opts {
        let p = &ch[0];
        let v = if (p.has("ValidTgts") || p.has("TargetType")) && !A::targets_exist(g, p, ctx) {
            -9.0
        } else {
            let c = g.base_cached(src);
            let early = g.turn <= 4;
            let mut s = 0.0;
            for q in ch.iter() {
                s += ability_value_p(g, q, &c, early, src);
            }
            s + 0.01
        };
        mvs.push(v);
    }
    let keys: Vec<f64> = mvs.iter().map(|v| -v).collect();
    let idx: Vec<usize> = sort_by_key_f(&(0..opts.len()).collect::<Vec<_>>(), &keys);
    let good: Vec<(String, Chain)> = idx.iter().filter(|i| mvs[**i] > -9.0).take(k).map(|i| opts[*i].clone()).collect();
    if !good.is_empty() {
        good
    } else {
        idx.iter().take(k).map(|i| opts[*i].clone()).collect()
    }
}

pub fn value_of_chain(g: &mut Game, ch: &Chain, ctx: &Ctx) -> f64 {
    let Some(src) = ctx.src else { return 0.0 };
    let c = g.base_cached(src);
    let early = g.turn <= 4;
    let mut s = 0.0;
    for q in ch.iter() {
        s += ability_value_p(g, q, &c, early, src);
    }
    s
}

pub fn fabricate_counters(g: &mut Game, o: Oid) -> bool {
    let c = g.ch(o);
    (c.power.unwrap_or(0) != 0 && kw_has(&c, "Haste")) || g.battlefield.iter().filter(|x| g.objs[**x].controller == 0).count() > 8
}

pub fn name_card(g: &mut Game) -> String {
    let mut objs = g.players[0].hand.clone();
    objs.extend(g.battlefield.iter());
    for o in objs {
        if wins_on_empty(g, o) {
            return "__no such card__".into();
        }
    }
    let missing = missing_pieces(g);
    for &o in &g.players[0].library {
        if missing.contains(g.objs[o].name()) {
            return g.objs[o].name().to_string();
        }
    }
    let lib = g.players[0].library.clone();
    if lib.is_empty() {
        return String::new();
    }
    let vals: Vec<f64> = lib.iter().map(|o| value(g, *o)).collect();
    g.objs[lib[argmax_first(&vals)]].name().to_string()
}

fn wins_on_empty(g: &mut Game, o: Oid) -> bool {
    let c = g.base_cached(o);
    c.triggers.iter().any(|t| t.exec.as_ref().map(|e| e.iter().any(|q| q.api() == "WinsGame")).unwrap_or(false))
        || c.replacements.iter().any(|r| r.is("Event", "Draw") && r.exec.as_ref().map(|e| e.iter().any(|q| q.api() == "WinsGame")).unwrap_or(false))
}

pub fn choose_type(g: &mut Game) -> String {
    let mut cnt: indexmap::IndexMap<String, usize> = indexmap::IndexMap::new();
    let mut objs = g.players[0].library.clone();
    objs.extend(g.players[0].hand.iter());
    objs.extend(g.battlefield.iter());
    for o in objs {
        let c = g.base_cached(o);
        if c.is(CREATURE) {
            for s in c.subtypes.iter() {
                *cnt.entry(s.clone()).or_insert(0) += 1;
            }
        }
    }
    let mut best: Option<(&String, usize)> = None;
    for (k, v) in &cnt {
        if best.map(|b| *v > b.1).unwrap_or(true) {
            best = Some((k, *v));
        }
    }
    match best {
        Some((k, _)) => {
            let mut c = k.chars();
            c.next().map(|f| f.to_uppercase().collect::<String>() + c.as_str()).unwrap_or_default()
        }
        None => "Human".into(),
    }
}

pub fn choose_color(g: &mut Game) -> String {
    let mut cnt: indexmap::IndexMap<char, usize> = indexmap::IndexMap::new();
    let mut objs = g.players[0].library.clone();
    objs.extend(g.players[0].hand.iter());
    for o in objs {
        for s in g.base_cached(o).mana_cost.iter() {
            for ch in s.chars() {
                if "WUBRG".contains(ch) {
                    *cnt.entry(ch).or_insert(0) += 1;
                }
            }
        }
    }
    let mut best: Option<(char, usize)> = None;
    for (k, v) in &cnt {
        if best.map(|b| *v > b.1).unwrap_or(true) {
            best = Some((*k, *v));
        }
    }
    best.map(|b| b.0.to_string()).unwrap_or_else(|| "G".into())
}

pub fn want_repeat(g: &mut Game) -> bool {
    g.players[0].life > 8 && g.players[0].library.len() > 5
}

pub fn order_play(g: &mut Game, cands: &[Oid]) -> Vec<Oid> {
    let keys: Vec<f64> = cands.iter().map(|o| -value(g, *o)).collect();
    sort_by_key_f(cands, &keys)
}

pub fn want_free_cast(g: &mut Game, o: Oid) -> bool {
    value(g, o) > 0.0
}

pub fn want_extort() -> bool {
    true
}

pub fn pick_defender(g: &mut Game, o: Option<Oid>) -> Option<Pid> {
    let alive = g.alive_opps();
    if alive.is_empty() {
        return None;
    }
    if let Some(o) = o {
        if g.objs[o].commander {
            let mut best = alive[0];
            let key = |p: Pid| (g.players[p].cmd_damage.get(&o).copied().unwrap_or(0), -g.players[p].life);
            for &p in &alive[1..] {
                if key(p) > key(best) {
                    best = p;
                }
            }
            return Some(best);
        }
    }
    let mut best = alive[0];
    for &p in &alive[1..] {
        if (g.players[p].life, p) < (g.players[best].life, best) {
            best = p;
        }
    }
    Some(best)
}

// ------------------------------------------------------------------ combat
pub fn choose_attackers(g: &mut Game) -> Vec<Oid> {
    let mut out = Vec::new();
    for o in g.bf() {
        if g.objs[o].controller != 0 || g.objs[o].tapped {
            continue;
        }
        let c = g.ch(o);
        if !c.is(CREATURE) || c.cant_attack || kw_has(&c, "Defender") {
            continue;
        }
        if g.objs[o].sick && !kw_has(&c, "Haste") {
            continue;
        }
        let has_trig = c.triggers.iter().any(|t| t.is("Mode", "Attacks"));
        if c.power.unwrap_or(0) <= 0 && !has_trig {
            continue;
        }
        out.push(o);
    }
    out
}

pub fn argmin(v: &[f64]) -> usize {
    argmin_first(v)
}
