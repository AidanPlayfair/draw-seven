//! Costs, mana payment, casting spells, activating abilities and playing lands
//! (port of goldfish/rules/actions.py).

use crate::ai;
use crate::core::*;
use crate::core2::MoveOpts;
use crate::data::*;
use crate::effects::{choose_targets, harmful, produced_units, run_ability};
use indexmap::IndexMap;
use std::rc::Rc;

#[derive(Clone, Debug)]
pub struct Part {
    pub kind: String,
    pub n: String,
    pub spec: String,
    pub bits: Vec<String>,
}
impl Part {
    pub fn bit1(&self) -> &str {
        self.bits.get(1).map(|s| s.as_str()).unwrap_or("")
    }
}

#[derive(Clone, Debug, Default)]
pub struct Cost {
    pub raw: String,
    pub mana: Vec<String>,
    pub tap: bool,
    pub untap: bool,
    pub parts: Vec<Part>,
    pub x: i64,
}

fn is_mana_tok(t: &str) -> bool {
    let n = t.chars().count();
    let all = |s: &str, set: &str| s.chars().all(|c| set.contains(c));
    (!t.is_empty() && t.bytes().all(|b| b.is_ascii_digit()))
        || (n == 1 && all(t, "WUBRGCSX"))
        || (n == 2 && all(t, "WUBRG"))
        || (n == 2 && all(&t[..1], "WUBRG") && t.ends_with('P'))
        || (n == 2 && t.starts_with('2') && all(&t[1..], "WUBRG"))
        || (n == 3 && all(&t[..2], "WUBRG") && t.ends_with('P'))
}

fn cost_tokens(raw: &str) -> Vec<String> {
    // (\w+<[^>]*>|\S+)
    let b: Vec<char> = raw.chars().collect();
    let mut out = Vec::new();
    let mut i = 0;
    while i < b.len() {
        if b[i].is_whitespace() {
            i += 1;
            continue;
        }
        let mut j = i;
        while j < b.len() && (b[j].is_alphanumeric() || b[j] == '_') {
            j += 1;
        }
        if j > i && j < b.len() && b[j] == '<' {
            if let Some(k) = b[j..].iter().position(|c| *c == '>') {
                out.push(b[i..=j + k].iter().collect());
                i = j + k + 1;
                continue;
            }
        }
        let mut j = i;
        while j < b.len() && !b[j].is_whitespace() {
            j += 1;
        }
        out.push(b[i..j].iter().collect());
        i = j;
    }
    out
}

thread_local! {
    static COST_CACHE: std::cell::RefCell<FxMap<String, Cost>> = std::cell::RefCell::new(FxMap::default());
}

impl Cost {
    pub fn new(raw: &str) -> Cost {
        if let Some(c) = COST_CACHE.with(|m| m.borrow().get(raw).cloned()) {
            return c;
        }
        let c = Cost::parse(raw);
        COST_CACHE.with(|m| m.borrow_mut().insert(raw.to_string(), c.clone()));
        c
    }
    fn parse(raw: &str) -> Cost {
        let mut c = Cost { raw: raw.to_string(), ..Default::default() };
        for tok in cost_tokens(raw) {
            if tok == "T" {
                c.tap = true;
            } else if tok == "Q" {
                c.untap = true;
            } else if let Some(i) = tok.find('<') {
                let kind = tok[..i].to_string();
                let rest = tok[i + 1..].trim_end_matches('>');
                let bits: Vec<String> = rest.split('/').map(|s| s.to_string()).collect();
                c.parts.push(Part {
                    kind,
                    n: bits.first().cloned().unwrap_or_else(|| "1".into()),
                    spec: bits.get(1).cloned().unwrap_or_default(),
                    bits,
                });
            } else if is_mana_tok(&tok) {
                c.mana.extend(parse_mana_cost(&tok));
            } else if tok == "0" || tok == "or" || tok == "and" {
                continue;
            } else {
                c.parts.push(Part { kind: format!("?{}", tok), n: String::new(), spec: String::new(), bits: vec![] });
            }
        }
        c
    }
    pub fn mana_value(&self) -> i64 {
        self.mana.iter().map(|s| if is_num(s) { s.parse().unwrap_or(0) } else if s == "X" { 0 } else { 1 }).sum()
    }
}

pub fn is_num(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

// ============================================================================ mana sources
#[derive(Clone)]
pub struct Src {
    pub o: Oid,
    pub p: Option<Params>, // None: convoke
    pub cost: Rc<Cost>,
    pub units: Vec<String>,
    pub pri: f64,
    pub ch: Option<Chain>,
}

/// Mana abilities the player could activate now (cached per game version; `exclude` filtered after).
pub fn mana_sources(g: &mut Game, me: Pid, exclude: Option<Oid>, convoke: bool) -> Vec<Src> {
    let (all, _) = sources_cached(g, me, convoke);
    all.iter().filter(|s| Some(s.o) != exclude && (s.p.is_none() || !g.activating.contains(&s.o))).cloned().collect()
}

fn sorted_sources(g: &mut Game, me: Pid, exclude: Option<Oid>, convoke: bool) -> Vec<Src> {
    let (_, sorted) = sources_cached(g, me, convoke);
    sorted.iter().filter(|s| Some(s.o) != exclude && (s.p.is_none() || !g.activating.contains(&s.o))).cloned().collect()
}

fn sources_cached(g: &mut Game, me: Pid, convoke: bool) -> (Rc<Vec<Src>>, Rc<Vec<Src>>) {
    if let Some((v, p, c, a, b)) = &g.src_cache {
        if *v == g.stamp() && *p == me && *c == convoke {
            let (a, b) = (a.clone(), b.clone());
            if std::env::var("DS_CHECK").is_ok() {
                let fresh = mana_sources_raw(g, me, convoke);
                let fa: Vec<(Oid, u64, Vec<String>)> = fresh.iter().map(|s| (s.o, s.p.as_ref().map(|p| p.id).unwrap_or(0), s.units.clone())).collect();
                let ca: Vec<(Oid, u64, Vec<String>)> = a.iter().map(|s| (s.o, s.p.as_ref().map(|p| p.id).unwrap_or(0), s.units.clone())).collect();
                if fa != ca {
                    let names = |v: &Vec<(Oid, u64, Vec<String>)>| v.iter().map(|x| format!("{}{:?}", g.objs[x.0].name(), x.2)).collect::<Vec<_>>().join(", ");
                    eprintln!("STALE T{} {} ver {}\n cached: {}\n fresh:  {}", g.turn, g.phase, g.ver, names(&ca), names(&fa));
                    for (o, _, _) in ca.iter().chain(fa.iter()) {
                        let ob = &g.objs[*o];
                        eprintln!("   {} tapped {} sick {} zone {:?}", ob.name(), ob.tapped, ob.sick, ob.zone);
                    }
                    eprintln!("{}", std::backtrace::Backtrace::force_capture());
                    std::process::exit(3);
                }
            }
            return (a, b);
        }
    }
    let ver = g.stamp();
    let all = mana_sources_raw(g, me, convoke);
    let keyed: Vec<(f64, usize)> = all
        .iter()
        .map(|s| {
            let mut m = 0u32;
            for u in &s.units {
                for ch in u.chars() {
                    m |= 1 << ((ch as u32) & 31);
                }
            }
            (s.pri, m.count_ones() as usize)
        })
        .collect();
    let mut idx: Vec<usize> = (0..all.len()).collect();
    idx.sort_by(|a, b| keyed[*a].0.partial_cmp(&keyed[*b].0).unwrap_or(std::cmp::Ordering::Equal).then(keyed[*a].1.cmp(&keyed[*b].1)));
    let sorted: Vec<Src> = idx.into_iter().map(|i| all[i].clone()).collect();
    let (a, b) = (Rc::new(all), Rc::new(sorted));
    if g.stamp() == ver {
        g.src_cache = Some((ver, me, convoke, a.clone(), b.clone()));
    }
    (a, b)
}

fn mana_sources_raw(g: &mut Game, me: Pid, convoke: bool) -> Vec<Src> {
    let exclude: Option<Oid> = None;
    let mut out = Vec::new();
    if convoke {
        for o in g.bf() {
            if g.objs[o].controller == me && !g.objs[o].tapped && Some(o) != exclude && g.ch(o).is(CREATURE) {
                let mut cols = colors_sorted(g.ch(o).colors);
                if cols.is_empty() {
                    cols = "C".into();
                }
                let u = if cols != "C" { cols + "C" } else { cols };
                out.push(Src { o, p: None, cost: Rc::new(Cost::new("T")), units: vec![u], pri: 5.0, ch: None });
            }
        }
    }
    let mut objs = g.bf();
    objs.extend(g.players[me].hand.iter());
    for o in objs {
        if g.objs[o].controller != me && g.objs[o].zone == Zone::Battlefield {
            continue;
        }
        if Some(o) == exclude {
            continue;
        }
        let c = g.ch(o);
        for ch in c.abilities.iter() {
            let Some(p) = ch.first() else { continue };
            if !matches!(p.api(), "Mana" | "ManaReflected") || p.s("_kind") != "AB" {
                continue;
            }
            let az = p.or("ActivationZone", "Battlefield");
            if g.objs[o].zone.name() != az {
                continue;
            }
            let cost = Rc::new(Cost::new(p.s("Cost")));
            let ob = &g.objs[o];
            if cost.tap && (ob.tapped || (ob.sick && c.is(CREATURE) && !kw_has(&c, "Haste") && ob.zone == Zone::Battlefield)) {
                continue;
            }
            if cost.untap {
                continue;
            }
            let mut ok = true;
            let mut pri: f64 = 0.0;
            for part in &cost.parts {
                let (kind, n, spec) = (part.kind.as_str(), part.n.as_str(), part.spec.as_str());
                if kind == "Sac" && (spec == "CARDNAME" || spec == "Self" || spec.starts_with("CARDNAME")) {
                    pri = pri.max(3.0);
                } else if kind == "PayLife" {
                    pri = pri.max(1.0);
                    if g.players[me].life <= 5 {
                        ok = false;
                    }
                } else if kind == "SubCounter" {
                    let need = if is_num(n) { n.parse().unwrap_or(1) } else { 1 };
                    if ob.counters.get(part.bit1()).copied().unwrap_or(0) < need {
                        ok = false;
                    }
                    pri = pri.max(2.0);
                } else if kind == "ExileFromHand" && az == "Hand" {
                    pri = pri.max(4.0);
                } else {
                    ok = false;
                }
            }
            if !ok {
                continue;
            }
            if p.has("ActivationLimit") {
                let lim: i64 = p.s("ActivationLimit").parse().unwrap_or(0);
                if ob.activations.get(&format!("abp:{}", p.id)).copied().unwrap_or(0) >= lim {
                    continue;
                }
            }
            let ctx = Ctx::new(Some(o), me, c.svars.clone());
            if !g.check_conditions(p, &ctx, "") {
                continue;
            }
            let units = produced_units(g, p, &ctx);
            if units.is_empty() {
                continue;
            }
            if !cost.mana.is_empty() {
                pri = pri.max(1.0);
            }
            if !c.is(LAND) {
                pri += 0.5;
            }
            if c.is(CREATURE) {
                pri += 0.25;
            }
            out.push(Src { o, p: Some(p.clone()), cost, units, pri, ch: Some(ch.clone()) });
        }
    }
    out
}

fn can_pay_color(unit: &str, shard: char) -> bool {
    if shard == 'C' {
        return unit == "C";
    }
    unit.contains(shard)
}

#[derive(Clone)]
struct Shard {
    cols: String,
    life: bool,
    two: bool,
}
impl Shard {
    fn len(&self) -> usize {
        self.cols.len() + self.life as usize + self.two as usize
    }
}

fn shards_of(g: &mut Game, me: Pid, mana: &[String]) -> (Vec<Shard>, i64) {
    let mut colored = Vec::new();
    let mut generic = 0;
    let mk = |cols: &str| {
        let mut s = String::new();
        for c in cols.chars() {
            if "WUBRGC".contains(c) && !s.contains(c) {
                s.push(c);
            }
        }
        s
    };
    for s in mana {
        if is_num(s) {
            generic += s.parse::<i64>().unwrap_or(0);
        } else if s == "X" {
            continue;
        } else if s.contains("/P") {
            colored.push(Shard { cols: mk(s.split('/').next().unwrap_or("")), life: true, two: false });
        } else if let Some(c) = s.strip_prefix("2/") {
            colored.push(Shard { cols: mk(c), life: false, two: true });
        } else if s.contains('/') {
            colored.push(Shard { cols: mk(&s.replace('/', "")), life: false, two: false });
        } else if s == "S" {
            colored.push(Shard { cols: "WUBRGC".into(), life: false, two: false });
        } else {
            colored.push(Shard { cols: mk(s), life: false, two: false });
        }
    }
    if !g.static_mode("ManaConvert", Some(me)).is_empty() {
        for sh in colored.iter_mut() {
            sh.cols = "WUBRGC".into();
        }
    }
    colored.sort_by_key(|s| s.len());
    (colored, generic)
}

pub struct Plan {
    pub pool: Vec<usize>,
    pub acts: Vec<Src>,
    pub life: i64,
}

struct PlanState {
    pool_by: IndexMap<String, Vec<usize>>,
    used_pool: Vec<usize>,
    acts: Vec<Src>,
    float_units: Vec<String>,
    avail: Vec<Src>,
}

impl PlanState {
    fn take_unit(&mut self, pred: &dyn Fn(&str) -> bool) -> bool {
        let mut best: Option<String> = None;
        for (u, idxs) in &self.pool_by {
            if !idxs.is_empty() && pred(u) && best.as_ref().map(|b| u.len() < b.len()).unwrap_or(true) {
                best = Some(u.clone());
            }
        }
        if let Some(b) = best {
            let i = self.pool_by.get_mut(&b).unwrap().pop().unwrap();
            self.used_pool.push(i);
            return true;
        }
        if let Some(j) = self.float_units.iter().position(|u| pred(u)) {
            self.float_units.remove(j);
            return true;
        }
        // activate the cheapest source that can make it
        for si in 0..self.avail.len() {
            let s = &self.avail[si];
            if !s.units.iter().any(|u| pred(u)) || !s.cost.mana.is_empty() {
                continue;
            }
            let s = self.avail.remove(si);
            let o = s.o;
            self.avail.retain(|a| !(a.o == o && a.cost.tap));
            let mut us = s.units.clone();
            let k = us.iter().position(|u| pred(u)).unwrap();
            us.remove(k);
            self.float_units.extend(us);
            self.acts.push(s);
            return true;
        }
        // a filter source (Signet) paid by other mana
        for si in 0..self.avail.len() {
            let s = &self.avail[si];
            if s.cost.mana.is_empty() || !s.units.iter().any(|u| pred(u)) {
                continue;
            }
            let s = self.avail.remove(si);
            let o = s.o;
            self.avail.retain(|a| !(a.o == o && a.cost.tap));
            let need: i64 = s.cost.mana.iter().map(|x| if is_num(x) { x.parse().unwrap_or(0) } else { 1 }).sum();
            for _ in 0..need {
                if !self.take_unit(&|_| true) {
                    return false;
                }
            }
            let mut us = s.units.clone();
            let k = us.iter().position(|u| pred(u)).unwrap();
            us.remove(k);
            self.float_units.extend(us);
            self.acts.push(s);
            return true;
        }
        false
    }
}

/// Work out which pool mana and mana abilities pay `mana`. Returns a plan or None.
pub fn plan_payment(g: &mut Game, me: Pid, mana: &[String], restrict_for: Option<Oid>, exclude: Option<Oid>) -> Option<Plan> {
    let (colored, mut generic) = shards_of(g, me, mana);
    let mut life = 0;
    let mut pool_by: IndexMap<String, Vec<usize>> = IndexMap::new();
    let pool = g.pool.clone();
    for (i, (u, r, _)) in pool.iter().enumerate() {
        let ok = match r {
            None => true,
            Some(r) => match restrict_for {
                Some(rf) => {
                    let ctx = Ctx::plain(Some(rf), me);
                    g.match_(Ent::O(rf), r, &ctx)
                }
                None => false,
            },
        };
        if ok {
            pool_by.entry(u.clone()).or_default().push(i);
        }
    }
    let mut convoke = false;
    if let Some(rf) = restrict_for {
        if matches!(g.objs[rf].zone, Zone::Hand | Zone::Stack | Zone::Command | Zone::Graveyard) {
            convoke = g.base_cached(rf).keywords.iter().any(|k| k == "Convoke");
        }
    }
    let srcs = sorted_sources(g, me, exclude, convoke);
    let mut st = PlanState { pool_by, used_pool: vec![], acts: vec![], float_units: vec![], avail: srcs };
    for shard in colored {
        let cols: Vec<char> = shard.cols.chars().collect();
        if st.take_unit(&|u| cols.iter().any(|c| can_pay_color(u, *c))) {
            continue;
        }
        if shard.life && g.players[me].life - life > 2 {
            life += 2;
            continue;
        }
        if shard.two {
            generic += 2;
            continue;
        }
        return None;
    }
    for _ in 0..generic {
        if !st.take_unit(&|_| true) {
            return None;
        }
    }
    let mut used = st.used_pool;
    used.sort();
    Some(Plan { pool: used, acts: st.acts, life })
}

/// Activate the planned mana abilities (they resolve at once, rule 605.3).
pub fn execute_plan(g: &mut Game, me: Pid, plan: &Plan) -> bool {
    let mut acts = plan.acts.clone();
    acts.sort_by_key(|a| !a.cost.mana.is_empty());
    for s in &acts {
        if !activate_mana(g, me, s) {
            return false;
        }
    }
    true
}

pub fn activate_mana(g: &mut Game, me: Pid, s: &Src) -> bool {
    let o = s.o;
    let Some(p) = &s.p else {
        g.objs[o].tapped = true;
        let mut cols = colors_sorted(g.ch(o).colors);
        if cols.is_empty() {
            cols = "C".into();
        }
        let u = if cols != "C" { cols + "C" } else { cols };
        g.add_mana(&u, 1, None, Some(o));
        return true;
    };
    if !s.cost.mana.is_empty() {
        g.activating.push(o); // filter sources can't pay for each other forever
        let sub = plan_payment(g, me, &s.cost.mana, None, Some(o));
        if let Some(sub) = &sub {
            execute_plan(g, me, sub);
        }
        if let Some(i) = g.activating.iter().rposition(|x| *x == o) {
            g.activating.remove(i);
        }
        if sub.is_none() || !spend_pool(g, me, &s.cost.mana, None) {
            return false;
        }
    }
    if s.cost.tap {
        g.objs[o].tapped = true;
    }
    for part in &s.cost.parts {
        match part.kind.as_str() {
            "Sac" => g.sacrifice(o),
            "PayLife" => g.lose_life(me, if is_num(&part.n) { part.n.parse().unwrap_or(1) } else { 1 }),
            "SubCounter" => {
                let k = part.bit1().to_string();
                *g.objs[o].counters.entry(k).or_insert(0) -= if is_num(&part.n) { part.n.parse().unwrap_or(1) } else { 1 };
            }
            "ExileFromHand" => {
                g.mv(o, Zone::Exile, None);
            }
            _ => {}
        }
    }
    let sv = if g.objs[o].zone == Zone::Battlefield { g.ch(o).svars.clone() } else { g.base_cached(o).svars.clone() };
    let mut ctx = Ctx::new(Some(o), me, sv);
    *g.objs[o].activations.entry(format!("abp:{}", p.id)).or_insert(0) += 1;
    if let Some(ch) = &s.ch {
        run_ability(g, ch, &mut ctx);
    }
    let mut t = Trig::new("TapsForMana");
    t.card = Some(o);
    g.fire(t);
    g.bump();
    true
}

/// Remove mana from the pool to pay these shards (after the plan's activations).
pub fn spend_pool(g: &mut Game, me: Pid, mana: &[String], restrict_for: Option<Oid>) -> bool {
    let (need, mut generic) = {
        let mut colored = Vec::new();
        let mut generic = 0;
        for s in mana {
            if is_num(s) {
                generic += s.parse::<i64>().unwrap_or(0);
            } else if s == "X" {
                continue;
            } else if s.contains("/P") {
                colored.push(Shard { cols: s[..1].to_string(), life: true, two: false });
            } else if let Some(c) = s.strip_prefix("2/") {
                colored.push(Shard { cols: c.to_string(), life: false, two: true });
            } else if s.contains('/') {
                let mut cs = String::new();
                for ch in s.split('/') {
                    if ch.len() == 1 && "WUBRGC".contains(ch) && !cs.contains(ch) {
                        cs.push_str(ch);
                    }
                }
                colored.push(Shard { cols: cs, life: false, two: false });
            } else {
                let cs: String = s.chars().filter(|c| "WUBRGC".contains(*c)).collect();
                colored.push(Shard { cols: cs, life: false, two: false });
            }
        }
        if !g.static_mode("ManaConvert", Some(me)).is_empty() {
            for sh in colored.iter_mut() {
                sh.cols = "WUBRGC".into();
            }
        }
        colored.sort_by_key(|s| s.len());
        (colored, generic)
    };
    let pool = g.pool.clone();
    let mut by: IndexMap<String, Vec<usize>> = IndexMap::new();
    for (i, (u, r, _)) in pool.iter().enumerate() {
        let ok = match r {
            None => true,
            Some(r) => match restrict_for {
                Some(rf) => {
                    let ctx = Ctx::plain(Some(rf), me);
                    g.match_(Ent::O(rf), r, &ctx)
                }
                None => false,
            },
        };
        if ok {
            by.entry(u.clone()).or_default().push(i);
        }
    }
    let mut used: std::collections::HashSet<usize> = std::collections::HashSet::new();
    for shard in need {
        let cols: Vec<char> = shard.cols.chars().collect();
        let mut best: Option<String> = None;
        for (u, idxs) in &by {
            if !idxs.is_empty() && cols.iter().any(|c| can_pay_color(u, *c)) && best.as_ref().map(|b| u.len() < b.len()).unwrap_or(true) {
                best = Some(u.clone());
            }
        }
        if let Some(b) = best {
            used.insert(by.get_mut(&b).unwrap().pop().unwrap());
            continue;
        }
        if shard.life {
            g.lose_life(me, 2);
            continue;
        }
        if shard.two {
            generic += 2;
            continue;
        }
        return false;
    }
    let mut rest: Vec<usize> = by.values().flatten().copied().collect();
    rest.sort_by_key(|i| (pool[*i].0 != "C", pool[*i].0.len()));
    if (rest.len() as i64) < generic {
        return false;
    }
    for i in rest.iter().take(generic.max(0) as usize) {
        used.insert(*i);
    }
    g.pool = pool.into_iter().enumerate().filter(|(i, _)| !used.contains(i)).map(|(_, x)| x).collect();
    g.bump();
    true
}

/// How much mana could be made right now (a planning estimate).
pub fn available_mana(g: &mut Game, me: Pid) -> i64 {
    let mut n = g.pool.len() as i64;
    let mut seen = std::collections::HashSet::new();
    for s in mana_sources(g, me, None, false) {
        if !seen.insert(s.o) {
            continue;
        }
        n += s.units.len() as i64 - if s.cost.mana.is_empty() { 0 } else { s.cost.mana_value() };
    }
    n
}

pub fn pay_mana(g: &mut Game, me: Pid, mana: &[String], restrict_for: Option<Oid>) -> bool {
    if mana.is_empty() {
        return true;
    }
    let Some(plan) = plan_payment(g, me, mana, restrict_for, None) else { return false };
    if !execute_plan(g, me, &plan) {
        return false;
    }
    spend_pool(g, me, mana, restrict_for)
}

// ============================================================================ non-mana costs
fn part_k(g: &mut Game, part: &Part, ctx: &Ctx) -> i64 {
    if part.n != "X" && !part.n.is_empty() {
        g.amount(&part.n, ctx)
    } else {
        ctx.x
    }
}

pub fn can_pay_parts(g: &mut Game, me: Pid, cost: &Cost, src: Oid, ctx: &Ctx) -> bool {
    if cost.tap {
        let c = g.ch(src);
        let ob = &g.objs[src];
        if ob.tapped || (ob.zone == Zone::Battlefield && ob.sick && c.is(CREATURE) && !kw_has(&c, "Haste")) {
            return false;
        }
    }
    if cost.untap && !g.objs[src].tapped {
        return false;
    }
    for part in &cost.parts {
        let k = part_k(g, part, ctx);
        let (kind, spec) = (part.kind.as_str(), part.spec.as_str());
        if kind.starts_with('?') {
            return false;
        }
        match kind {
            "Sac" => {
                if spec == "CARDNAME" || spec == "Self" || spec.starts_with("CARDNAME") {
                    if g.objs[src].zone != Zone::Battlefield {
                        return false;
                    }
                } else {
                    let sp = spec.replace(';', ",");
                    let mut n = 0;
                    for o in g.bf() {
                        if g.objs[o].controller == me && g.match_(Ent::O(o), &sp, ctx) {
                            n += 1;
                        }
                    }
                    if n < k {
                        return false;
                    }
                }
            }
            "Discard" => {
                if spec == "Hand" {
                    continue;
                }
                if spec == "CARDNAME" {
                    if g.objs[src].zone != Zone::Hand {
                        return false;
                    }
                    continue;
                }
                let mut n = 0;
                for o in g.players[me].hand.clone() {
                    if o == src {
                        continue;
                    }
                    let ok = matches!(spec, "Card" | "Random" | "") || {
                        let b = g.base_cached(o);
                        g.match_with(Ent::O(o), spec, ctx, Some(&b))
                    };
                    if ok {
                        n += 1;
                    }
                }
                if n < k {
                    return false;
                }
            }
            "PayLife" => {
                if g.players[me].life < k {
                    return false;
                }
            }
            "SubCounter" => {
                let t = if part.bits.len() > 1 { part.bit1() } else { "P1P1" };
                if part.n == "X" {
                    continue;
                }
                if g.objs[src].counters.get(t).copied().unwrap_or(0) < k {
                    return false;
                }
            }
            "AddCounter" => continue,
            "tapXType" | "TapType" => {
                let mut n = 0;
                for o in g.bf() {
                    if g.objs[o].controller == me && !g.objs[o].tapped && o != src && g.match_(Ent::O(o), spec, ctx) {
                        n += 1;
                    }
                }
                if n < k {
                    return false;
                }
            }
            "ExileFromGrave" | "ExileFromHand" | "Exile" | "ExileFromTop" => {
                let zone = match kind {
                    "ExileFromGrave" => g.players[me].graveyard.clone(),
                    "ExileFromHand" => g.players[me].hand.clone(),
                    "Exile" => g.bf(),
                    _ => g.players[me].library.clone(),
                };
                if spec == "CARDNAME" || spec == "Self" {
                    continue;
                }
                let sp = if spec.is_empty() { "Card" } else { spec };
                let mut n = 0;
                for o in zone {
                    if o == src {
                        continue;
                    }
                    let b = g.base_cached(o);
                    if g.match_with(Ent::O(o), sp, ctx, Some(&b)) {
                        n += 1;
                    }
                }
                if n < k {
                    return false;
                }
            }
            "Return" => {
                if spec == "CARDNAME" {
                    continue;
                }
                let mut n = 0;
                for o in g.bf() {
                    if g.objs[o].controller == me && g.match_(Ent::O(o), spec, ctx) {
                        n += 1;
                    }
                }
                if n < k {
                    return false;
                }
            }
            "Draw" | "Mill" | "Reveal" | "Exert" | "PutCardToLib" | "RemoveAnyCounter" | "Untap" | "UnattachCost" | "CollectEvidence"
            | "Forage" | "Behold" | "Waterbend" | "Blight" => {
                if kind == "Mill" && (g.players[me].library.len() as i64) < k {
                    return false;
                }
                if matches!(kind, "CollectEvidence" | "Forage" | "Behold" | "Waterbend" | "Blight" | "RemoveAnyCounter") {
                    return false;
                }
            }
            "PayEnergy" => {
                if g.players[me].energy < k {
                    return false;
                }
            }
            _ => return false,
        }
    }
    true
}

pub fn pay_parts(g: &mut Game, me: Pid, cost: &Cost, src: Oid, ctx: &mut Ctx) {
    if cost.tap {
        g.objs[src].tapped = true;
        let mut t = Trig::new("Taps");
        t.card = Some(src);
        g.fire(t);
    }
    if cost.untap {
        g.objs[src].tapped = false;
    }
    if ctx.sac_cost.is_none() {
        ctx.sac_cost = Some(vec![]);
    }
    for part in &cost.parts {
        let mut k = part_k(g, part, ctx);
        let (kind, spec) = (part.kind.as_str(), part.spec.as_str());
        match kind {
            "Sac" => {
                if spec == "CARDNAME" || spec == "Self" || spec.starts_with("CARDNAME") {
                    ctx.sac_cost.as_mut().unwrap().push(src);
                    g.sacrifice(src);
                } else {
                    let sp = spec.replace(';', ",");
                    let mut pool = Vec::new();
                    for o in g.bf() {
                        if g.objs[o].controller == me && g.match_(Ent::O(o), &sp, ctx) {
                            pool.push(o);
                        }
                    }
                    for o in ai::choose_sacrifice(g, &pool, k.max(0) as usize, Some(ctx)) {
                        ctx.sac_cost.as_mut().unwrap().push(o);
                        g.sacrifice(o);
                    }
                }
            }
            "Discard" => {
                let pick: Vec<Oid> = if spec == "Hand" {
                    g.players[me].hand.clone()
                } else if spec == "CARDNAME" {
                    vec![src]
                } else {
                    let mut pool = Vec::new();
                    for o in g.players[me].hand.clone() {
                        if o == src {
                            continue;
                        }
                        let ok = matches!(spec, "Card" | "Random" | "") || {
                            let b = g.base_cached(o);
                            g.match_with(Ent::O(o), spec, ctx, Some(&b))
                        };
                        if ok {
                            pool.push(o);
                        }
                    }
                    ai::choose_discard(g, &pool, k.max(0) as usize)
                };
                ctx.discarded = Some(pick.clone());
                for o in pick {
                    g.mv(o, Zone::Graveyard, Some(ctx));
                    let mut t = Trig::new("Discarded");
                    t.card = Some(o);
                    g.fire(t);
                }
            }
            "PayLife" => g.lose_life(me, k),
            "SubCounter" => {
                let t = if part.bits.len() > 1 { part.bit1() } else { "P1P1" }.to_string();
                if part.n == "X" {
                    k = ctx.x;
                }
                *g.objs[src].counters.entry(t).or_insert(0) -= k;
                g.bump();
            }
            "AddCounter" => {
                let t = if part.bits.len() > 1 { part.bit1() } else { "P1P1" }.to_string();
                g.add_counters(src, &t, k);
            }
            "tapXType" | "TapType" => {
                let mut pool = Vec::new();
                for o in g.bf() {
                    if g.objs[o].controller == me && !g.objs[o].tapped && o != src && g.match_(Ent::O(o), spec, ctx) {
                        pool.push(o);
                    }
                }
                let pw: Vec<i64> = pool.iter().map(|o| g.ch(*o).power.unwrap_or(0)).collect();
                let mut idx: Vec<usize> = (0..pool.len()).collect();
                idx.sort_by_key(|i| pw[*i]);
                let pool: Vec<Oid> = idx.into_iter().map(|i| pool[i]).collect();
                let take: Vec<Oid> = pool.into_iter().take(k.max(0) as usize).collect();
                for &o in &take {
                    g.objs[o].tapped = true;
                }
                ctx.tapped_cost = Some(take);
            }
            "ExileFromGrave" | "ExileFromHand" | "Exile" | "ExileFromTop" => {
                if spec == "CARDNAME" || spec == "Self" {
                    g.mv(src, Zone::Exile, Some(ctx));
                    continue;
                }
                let zone = match kind {
                    "ExileFromGrave" => g.players[me].graveyard.clone(),
                    "ExileFromHand" => g.players[me].hand.clone(),
                    "Exile" => g.bf(),
                    _ => g.players[me].library.clone(),
                };
                let sp = if spec.is_empty() { "Card" } else { spec };
                let mut pool = Vec::new();
                for o in zone {
                    if o == src {
                        continue;
                    }
                    let b = g.base_cached(o);
                    if g.match_with(Ent::O(o), sp, ctx, Some(&b)) {
                        pool.push(o);
                    }
                }
                let pick = ai::choose_exile_cost(g, &pool, k.max(0) as usize);
                ctx.exiled_cost = Some(pick.clone());
                for o in pick {
                    g.mv(o, Zone::Exile, Some(ctx));
                }
            }
            "Return" => {
                if spec == "CARDNAME" {
                    g.mv(src, Zone::Hand, Some(ctx));
                    continue;
                }
                let mut pool = Vec::new();
                for o in g.bf() {
                    if g.objs[o].controller == me && g.match_(Ent::O(o), spec, ctx) {
                        pool.push(o);
                    }
                }
                for o in ai::choose_sacrifice(g, &pool, k.max(0) as usize, Some(ctx)) {
                    g.mv(o, Zone::Hand, Some(ctx));
                }
            }
            "Draw" => g.draw(me, k),
            "Mill" => {
                for _ in 0..k {
                    if let Some(&o) = g.players[me].library.first() {
                        g.mv(o, Zone::Graveyard, Some(ctx));
                    }
                }
            }
            "PayEnergy" => g.players[me].energy -= k,
            "Exert" => {
                g.objs[src].chosen.insert("exerted", CV::B(true));
            }
            _ => {}
        }
    }
    g.bump();
}

/// 'Unless you pay X' and reflexive costs: the AI pays when it's cheap and worth it.
pub fn try_pay_unless(g: &mut Game, raw: &str, ctx: &mut Ctx, _optional: bool) -> bool {
    let me = ctx.me;
    let cost = Cost::new(raw);
    if !ai::want_pay_unless(g, &cost) {
        return false;
    }
    let Some(src) = ctx.src else { return false };
    if !can_pay_parts(g, me, &cost, src, ctx) {
        return false;
    }
    if !cost.mana.is_empty() && plan_payment(g, me, &cost.mana, Some(src), None).is_none() {
        return false;
    }
    if !cost.mana.is_empty() && !pay_mana(g, me, &cost.mana, Some(src)) {
        return false;
    }
    pay_parts(g, me, &cost, src, ctx);
    true
}

// ============================================================================ casting (rule 601)
/// The spell ability of a card: its first SP$ line, or nothing for permanents without one.
pub fn spell_chain(g: &mut Game, o: Oid) -> Chain {
    let c = if g.objs[o].zone != Zone::Battlefield { g.base_cached(o) } else { g.ch(o) };
    for ch in c.abilities.iter() {
        if ch.first().map(|p| p.is("_kind", "SP")).unwrap_or(false) {
            return ch.clone();
        }
    }
    Rc::new(vec![])
}

pub fn cost_reduction(g: &mut Game, me: Pid, o: Oid, c: &Chars) -> (i64, IndexMap<String, i64>) {
    let mut red = 0;
    let mut by_col: IndexMap<String, i64> = IndexMap::new();
    for src in g.bf() {
        if g.objs[src].controller != me {
            continue;
        }
        let sc = g.ch(src);
        for st in sc.statics.iter() {
            if !st.is("Mode", "ReduceCost") {
                continue;
            }
            let ctx = Ctx::new(Some(src), me, sc.svars.clone());
            if matches!(st.s("Type"), "Ability" | "Foretell" | "Crew" | "Equip" | "Ninjutsu") {
                continue;
            }
            if st.has("Activator") && st.s("Activator") != "You" {
                continue;
            }
            if st.has("ValidCard") && !g.match_with(Ent::O(o), st.s("ValidCard"), &ctx, Some(c)) {
                continue;
            }
            if st.has("ValidSpell") && !g.match_with(Ent::O(o), &st.s("ValidSpell").replace("Spell", "Card"), &ctx, Some(c)) {
                continue;
            }
            if !g.check_conditions(st, &ctx, "") {
                continue;
            }
            let amt = g.amount(st.or("Amount", "1"), &ctx);
            if st.has("Color") {
                for col in st.s("Color").split_whitespace() {
                    *by_col.entry(col.to_string()).or_insert(0) += amt;
                }
            } else {
                red += amt;
            }
        }
    }
    (red, by_col)
}

pub fn total_cost(g: &mut Game, me: Pid, o: Oid, how: &str, x: i64, kick: bool, free: bool) -> Option<Cost> {
    let c = g.base_cached(o);
    let chain = spell_chain(g, o);
    let joined = c.mana_cost.join(" ");
    let base = if free || how == "plotted" {
        Cost::new("")
    } else if how == "alt0" {
        let fs = free_source(g, me, o)?;
        let alt = fs.1.get("MayPlayAltManaCost").map(|v| v.to_string()).unwrap_or_else(|| "0".into());
        Cost::new(if alt == "0" || alt.is_empty() { "" } else { &alt })
    } else if how == "flashback" {
        let live = g.ch(o).keywords.clone(); // live: granted (Snapcaster)
        let kw = live.iter().find(|k| k.starts_with("Flashback"));
        match kw {
            Some(k) if k.contains(':') => Cost::new(k.split_once(':').unwrap().1),
            _ => Cost::new(&joined),
        }
    } else if how == "escape" {
        let live = g.ch(o).keywords.clone(); // live: granted (Underworld Breach)
        let kw = live.iter().find(|k| k.starts_with("Escape:"))?;
        let raw = kw.split_once(':').unwrap().1.to_string();
        Cost::new(&raw.replace("CardManaCost", &joined))
    } else if how == "jumpstart" {
        Cost::new(&format!("{} Discard<1/Card>", joined))
    } else if how == "retrace" {
        Cost::new(&format!("{} Discard<1/Land>", joined))
    } else if matches!(
        how,
        "warp" | "dash" | "evoke" | "surge" | "spectacle" | "emerge" | "prowl" | "blitz" | "madness" | "overload" | "plot" | "foretell" | "harmonize"
            | "miracle"
    ) {
        let pre = format!("{}:", how);
        // granted in hand (Tannuk's warp)
        let kws = if g.objs[o].zone != Zone::Battlefield { g.ch(o).keywords.clone() } else { c.keywords.clone() };
        let kw = kws.iter().find(|k| k.to_lowercase().starts_with(&pre))?;
        Cost::new(kw.split(':').nth(1).unwrap_or(""))
    } else if chain.first().map(|p| p.has("Cost")).unwrap_or(false) {
        let mut b = Cost::new(chain[0].s("Cost"));
        if b.mana.is_empty() && !c.mana_cost.is_empty() && !b.parts.iter().any(|p| p.kind == "?") {
            b.mana = (*c.mana_cost).clone();
        }
        b
    } else {
        Cost::new(&joined)
    };
    let mut cost = base;
    if cost.mana.iter().any(|s| s == "X") {
        let nx = cost.mana.iter().filter(|s| *s == "X").count() as i64;
        let mut m: Vec<String> = cost.mana.iter().filter(|s| *s != "X").cloned().collect();
        if x != 0 {
            m.push((x * nx).to_string());
        }
        cost.mana = m;
        cost.x = x;
    }
    if kick {
        if let Some(k) = c.keywords.iter().find(|k| k.starts_with("Kicker:")) {
            let kc = Cost::new(k.split_once(':').unwrap().1);
            cost.mana.extend(kc.mana);
            cost.parts.extend(kc.parts);
        }
    }
    if g.objs[o].commander && g.objs[o].zone == Zone::Command {
        let tax = 2 * g.cmd_tax.get(&o).copied().unwrap_or(0);
        if tax != 0 {
            cost.mana.push(tax.to_string());
        }
    }
    if !free {
        let (mut red, by_col) = cost_reduction(g, me, o, &c);
        if c.keywords.iter().any(|k| k == "Delve") {
            red += g.players[me].graveyard.iter().filter(|x| **x != o).count() as i64;
        }
        if c.keywords.iter().any(|k| k.starts_with("Undaunted")) {
            red += g.alive_opps().len() as i64;
        }
        if c.keywords.iter().any(|k| k == "Improvise") {
            for p in g.bf() {
                if g.objs[p].controller == me && !g.objs[p].tapped && g.ch(p).is(ARTIFACT) {
                    red += 1;
                }
            }
        }
        for k in (*c.keywords).clone() {
            if let Some(spec) = k.strip_prefix("Affinity:") {
                let sp = if spec.contains('.') { spec.to_string() } else { format!("{}.YouCtrl", spec) };
                let ctx = Ctx::plain(Some(o), me);
                for p in g.bf() {
                    if g.objs[p].controller == me && g.match_(Ent::O(p), &sp, &ctx) {
                        red += 1;
                    }
                }
            }
        }
        cost.mana = reduce(&cost.mana, red, &by_col);
    }
    Some(cost)
}

fn reduce(mana: &[String], red: i64, by_col: &IndexMap<String, i64>) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut gen = 0i64;
    for s in mana {
        if is_num(s) {
            gen += s.parse::<i64>().unwrap_or(0);
        } else {
            out.push(s.clone());
        }
    }
    for (col, n) in by_col {
        for _ in 0..*n {
            if let Some(i) = out.iter().position(|x| x == col) {
                out.remove(i);
            } else if gen > 0 {
                gen -= 1;
            }
        }
    }
    let gen = (gen - red).max(0);
    let mut r = if gen > 0 { vec![gen.to_string()] } else { vec![] };
    r.extend(out);
    r
}

/// Ways this object could be cast right now.
pub fn castable_zones(g: &mut Game, _me: Pid, o: Oid) -> Vec<String> {
    let c = g.base_cached(o);
    let ob = &g.objs[o];
    if c.is(LAND) && !(ob.cd.faces.len() > 1 && ob.cd.alternate.as_deref() == Some("Modal")) {
        return vec![];
    }
    let mut hows: Vec<String> = Vec::new();
    match ob.zone {
        Zone::Hand => {
            hows.push("hand".into());
            let live = g.ch(o); // live: keywords granted in hand count (Tannuk's warp)
            for k in live.keywords.iter() {
                let kl = k.to_lowercase();
                for h in ["warp", "dash", "evoke", "blitz"] {
                    if kl.starts_with(&format!("{}:", h)) {
                        hows.push(h.into());
                    }
                }
            }
        }
        Zone::Command if ob.commander => hows.push("command".into()),
        Zone::Graveyard => {
            let cc = g.ch(o);
            if cc.keywords.iter().any(|k| k.starts_with("Flashback")) {
                hows.push("flashback".into());
            }
            if cc.keywords.iter().any(|k| k.starts_with("Escape:")) {
                hows.push("escape".into());
            }
            if cc.may_play.is_some() {
                hows.push("mayplay".into());
            }
        }
        Zone::Exile => {
            let ob = &g.objs[o];
            if ob.warped && ob.cast_turn < g.turn {
                hows.push("exile".into());
            }
            if ob.chosen_true("adventure") {
                hows.push("exile".into());
            }
            if g.ch(o).may_play.is_some() {
                hows.push("mayplay".into());
            }
        }
        Zone::Library => {
            let owner = ob.owner;
            if g.players[owner].library.first() == Some(&o) && g.ch(o).may_play.is_some() {
                hows.push("mayplay".into());
            }
        }
        _ => {}
    }
    hows.extend(crate::keywords::extra_cast_hows(g, o, &c));
    if !hows.is_empty() && free_source(g, _me, o).is_some() {
        hows.push("alt0".into());
    }
    hows
}

/// An unused 'pay {0} rather than pay the mana cost' permission for this card (Dragon's Smile,
/// Warped Space, Darksteel Monolith): (source id, static) or None. Only on your own cards.
pub fn free_source(g: &mut Game, me: Pid, o: Oid) -> Option<(Oid, Params)> {
    if g.objs[o].owner != me {
        return None;
    }
    let turn = g.turn;
    for (sid, p) in g.ch(o).free_play.iter() {
        let lim: i64 = p.get("MayPlayLimit").and_then(|v| v.parse().ok()).unwrap_or(99);
        if *g.free_used.get(&(*sid, turn)).unwrap_or(&0) < lim {
            return Some((*sid, p.clone()));
        }
    }
    None
}

pub fn sorcery_ok(g: &Game, me: Pid, c: &Chars) -> bool {
    if c.is(INSTANT) || kw_has(c, "Flash") {
        return true;
    }
    g.active == me && (g.phase == "Main1" || g.phase == "Main2") && g.stack.is_empty()
}

pub fn can_cast(g: &mut Game, o: Oid, how: &str, x: i64, kick: bool, free: bool) -> Option<Cost> {
    let me = g.objs[o].owner;
    let c = g.base_cached(o);
    if !free && !sorcery_ok(g, me, &c) {
        return None;
    }
    let cost = total_cost(g, me, o, how, x, kick, free)?;
    let mut ctx = Ctx::new(Some(o), me, c.svars.clone());
    ctx.x = x;
    let chain = spell_chain(g, o);
    if let Some(p) = chain.first() {
        if (p.has("ValidTgts") || p.has("TargetType")) && !c.subtypes.contains("aura") && !targets_exist(g, p, &ctx) {
            return None;
        }
        if matches!(p.api(), "Counter" | "ChangeTargets" | "CopySpellAbility") {
            return None;
        }
    }
    if c.subtypes.contains("aura") {
        if let Some(p) = chain.first() {
            if p.has("ValidTgts") && !targets_exist(g, p, &ctx) {
                return None;
            }
        }
    }
    if !can_pay_parts(g, me, &cost, o, &ctx) {
        return None;
    }
    if !cost.mana.is_empty() && plan_payment(g, me, &cost.mana, Some(o), None).is_none() {
        return None;
    }
    Some(cost)
}

pub fn targets_exist(g: &mut Game, p: &P, ctx: &Ctx) -> bool {
    let saved = g.ai_override;
    g.ai_override = 1;
    let t = choose_targets(g, p, ctx);
    g.ai_override = saved;
    let Some(t) = t else { return false };
    if harmful(p) && t.iter().all(|x| crate::effects::is_mine(g, *x)) {
        return false; // accept_self_target is always False
    }
    true
}

/// Cast a spell: announce, choose targets and X, pay, put it on the stack, trigger 'cast' (rule 601).
pub fn cast(g: &mut Game, o: Oid, how: Option<&str>, free: bool, x: Option<i64>, kick: Option<bool>, from_effect: bool) -> bool {
    let me = g.objs[o].owner;
    let c = g.base_cached(o);
    let mut hows: Vec<String> = match how {
        None => castable_zones(g, me, o),
        Some(h) => vec![h.to_string()],
    };
    if free && hows.is_empty() {
        hows = vec!["free".into()];
    }
    if hows.is_empty() {
        return false;
    }
    let how = hows[0].clone();
    let x = match x {
        Some(x) => x,
        None => {
            let ch = spell_chain(g, o);
            let has_x = c.mana_cost.iter().any(|s| s == "X") || ch.first().map(|p| p.s("Cost").contains('X')).unwrap_or(false);
            if has_x {
                ai::choose_x(g, o, &how)
            } else {
                0
            }
        }
    };
    let kick = match kick {
        Some(k) => k,
        None => c.keywords.iter().any(|k| k.starts_with("Kicker:")) && ai::want_kick(),
    };
    if !from_effect && !sorcery_ok(g, me, &c) {
        return false;
    }
    let how_tc = if how == "free" { "hand" } else { how.as_str() };
    let Some(mut cost) = total_cost(g, me, o, how_tc, x, kick, free) else {
        if kick {
            return cast(g, o, Some(&how), free, Some(x), Some(false), from_effect);
        }
        return false;
    };
    let mut ctx = Ctx::new(Some(o), me, c.svars.clone());
    ctx.x = x;
    let extra = if !free { extra_costs(g, me, o, &c, &mut cost) } else { IndexMap::new() };
    let chain = spell_chain(g, o);
    let mut targets = None;
    if let Some(p0) = chain.first() {
        if p0.has("ValidTgts") || p0.has("TargetType") {
            let t = if how == "overload" {
                let saved = g.ai_override;
                g.ai_override = 2;
                let q = p0.with(&[("TargetMin", "0"), ("TargetMax", "999")]);
                let t = choose_targets(g, &q, &ctx);
                g.ai_override = saved;
                t
            } else {
                choose_targets(g, p0, &ctx)
            };
            let Some(t) = t else { return false };
            if harmful(p0) && t.iter().all(|x| crate::effects::is_mine(g, *x)) {
                return false;
            }
            targets = Some(t);
        }
    }
    if !can_pay_parts(g, me, &cost, o, &ctx) {
        if kick {
            return cast(g, o, Some(&how), free, Some(x), Some(false), from_effect);
        }
        return false;
    }
    if !cost.mana.is_empty() && plan_payment(g, me, &cost.mana, Some(o), None).is_none() {
        if kick {
            return cast(g, o, Some(&how), free, Some(x), Some(false), from_effect);
        }
        return false;
    }
    // move to the stack first (rule 601.2a), then pay
    let origin = g.objs[o].zone;
    g.remove_from(o, origin);
    g.objs[o].zone = Zone::Stack;
    g.objs[o].cast_from = Some(match how.as_str() {
        "hand" => Zone::Hand,
        "command" => Zone::Command,
        "flashback" | "escape" => Zone::Graveyard,
        "exile" => Zone::Exile,
        _ => origin,
    });
    let fsrc = if how == "alt0" { free_source(g, me, o) } else { None };
    if !cost.mana.is_empty() && !pay_mana(g, me, &cost.mana, Some(o)) {
        g.objs[o].zone = origin;
        if origin == Zone::Battlefield {
            g.battlefield.push(o);
        } else if let Some(z) = g.players[me].zone_mut(origin) {
            z.push(o);
        }
        g.bump();
        return false;
    }
    pay_parts(g, me, &cost, o, &mut ctx);
    pay_reductions(g, me, o, &c, &cost);
    for (k, v) in &extra {
        g.objs[o].chosen.insert(k, v.clone());
    }
    let mk = match extra.get("multikicker") {
        Some(CV::I(n)) => *n,
        _ => 0,
    };
    let turn = g.turn;
    {
        let ob = &mut g.objs[o];
        ob.paid_mana = cost.mana_value();
        ob.xpaid = x;
        ob.kicked = kick as i64 + mk;
        ob.was_cast = true;
        ob.cast_by_me = true;
        ob.cast_turn = turn;
        ob.flashback = how == "flashback" || how == "jumpstart";
        if how == "blitz" {
            ob.chosen.insert("blitz", CV::B(true));
        }
        ob.escaped = how == "escape";
        ob.casts += 1;
    }
    if let Some((sid, _)) = &fsrc {
        *g.free_used.entry((*sid, turn)).or_insert(0) += 1;
    }
    g.bump();
    let live_kws: Vec<String> =
        g.ch(o).keywords.iter().filter(|k| (*k == "Cascade" || *k == "Storm") && !c.keywords.contains(k)).cloned().collect(); // Wild-Magic Sorcerer
    if g.objs[o].commander && origin == Zone::Command {
        *g.cmd_tax.entry(o).or_insert(0) += 1;
    }
    let mut ictx = ctx.clone();
    ictx.targets = targets;
    ictx.host = Some(o);
    let item = SpellItem { obj: o, chain: chain.clone(), ctx: ictx, dash: how == "dash", warp: how == "warp", copy: false };
    if how == "evoke" {
        g.objs[o].evoked = true;
    }
    g.stack.push(StackItem::Spell(item.clone()));
    if g.disruption != 0.0 && !free && opponent_counters(g, o, &c) {
        g.remove_from_stack(o);
        g.spells_cast_turn += 1;
        g.cast_log.push(o);
        let mut t = Trig::new("SpellCast");
        t.card = Some(o);
        t.activator = Some(Ent::P(me));
        g.fire(t);
        g.mv_cause(o, Zone::Graveyard, "countered");
        g.say(|g| format!("opponent counters {}", g.objs[o].name()));
        return true;
    }
    g.spells_cast_turn += 1;
    g.cast_log.push(o);
    g.bump();
    let m = cost.mana.join(" ");
    g.say(|g| format!("cast {} for {} ({})", g.objs[o].name(), if m.is_empty() { "0".to_string() } else { m.clone() }, how));
    let mut t = Trig::new("SpellCast");
    t.card = Some(o);
    t.activator = Some(Ent::P(me));
    g.fire(t);
    cast_keywords(g, o, &c, &item, &live_kws);
    true
}

fn opponent_counters(g: &mut Game, o: Oid, c: &Chars) -> bool {
    if c.keywords.iter().any(|k| k == "Split second") || g.ch(o).hidden.iter().any(|h| h.to_lowercase().contains("can't be countered")) {
        return false;
    }
    let worth = ai::value(g, o) >= 3.0 || g.objs[o].commander || ai::combo_bonus(g, o) > 0.0;
    if !worth {
        return false;
    }
    for op in g.alive_opps() {
        let held = g.answers.entry(op).or_default();
        let Some(i) = held.iter().position(|a| *a == "counter") else { continue };
        held.remove(i);
        let me = g.objs[o].owner;
        for x in g.players[me].hand.clone() {
            let ch = spell_chain(g, x);
            if ch.first().map(|p| p.api() == "Counter").unwrap_or(false) {
                if let Some(cost) = total_cost(g, me, x, "hand", 0, false, false) {
                    let cx = Ctx::plain(Some(x), me);
                    if can_pay_parts(g, me, &cost, x, &cx) && (cost.mana.is_empty() || plan_payment(g, me, &cost.mana, Some(x), None).is_some()) {
                        if !cost.mana.is_empty() {
                            pay_mana(g, me, &cost.mana, Some(x));
                        }
                        let mut cx = Ctx::plain(Some(x), me);
                        pay_parts(g, me, &cost, x, &mut cx);
                        g.mv_cause(x, Zone::Graveyard, "counterspell");
                        return false;
                    }
                }
            }
        }
        return true;
    }
    false
}

/// Optional and alternative additional costs the AI pays when it can.
fn extra_costs(g: &mut Game, me: Pid, o: Oid, c: &Chars, cost: &mut Cost) -> IndexMap<&'static str, CV> {
    let mut out: IndexMap<&'static str, CV> = IndexMap::new();
    for k in (*c.keywords).clone() {
        let p: Vec<&str> = k.split(':').collect();
        let name = p[0];
        let afford = |g: &mut Game, cost: &Cost, extra: &[String]| -> bool {
            let mut m = cost.mana.clone();
            m.extend(extra.iter().cloned());
            plan_payment(g, me, &m, Some(o), None).is_some()
        };
        if name == "Gift" {
            out.insert("gift", CV::B(true));
        } else if name == "AlternateAdditionalCost" && p.len() > 2 {
            let ctx = Ctx::plain(Some(o), me);
            for alt in &p[1..] {
                let ac = Cost::new(alt);
                if can_pay_parts(g, me, &ac, o, &ctx) && (ac.mana.is_empty() || afford(g, cost, &ac.mana)) {
                    cost.parts.extend(ac.parts);
                    cost.mana.extend(ac.mana);
                    break;
                }
            }
        } else if name == "Bargain" {
            let mut tok = false;
            for x in g.bf() {
                if g.objs[x].controller == me {
                    let isok = g.objs[x].token || g.ch(x).types & (ARTIFACT | ENCHANTMENT) != 0;
                    if isok && (g.objs[x].token || ai::value(g, x) < 1.0) {
                        tok = true;
                        break;
                    }
                }
            }
            if tok {
                cost.parts.push(Part {
                    kind: "Sac".into(),
                    n: "1".into(),
                    spec: "Card.token,Artifact,Enchantment".into(),
                    bits: vec![],
                });
                out.insert("bargain", CV::B(true));
            }
        } else if (name == "Multikicker" || name == "Squad") && p.len() > 1 {
            let add = Cost::new(p[1]);
            let mut n = 0;
            while n < 4 {
                let mut m = Vec::new();
                for _ in 0..n + 1 {
                    m.extend(add.mana.iter().cloned());
                }
                if !afford(g, cost, &m) {
                    break;
                }
                n += 1;
            }
            if n > 0 {
                for _ in 0..n {
                    cost.mana.extend(add.mana.iter().cloned());
                }
                out.insert(if name == "Multikicker" { "multikicker" } else { "squad" }, CV::I(n));
            }
        } else if (name == "Buyback" || name == "Offspring") && p.len() > 1 {
            let add = Cost::new(p[1]);
            let ctx = Ctx::plain(Some(o), me);
            if (add.mana.is_empty() || afford(g, cost, &add.mana)) && can_pay_parts(g, me, &add, o, &ctx) {
                cost.mana.extend(add.mana);
                cost.parts.extend(add.parts);
                out.insert(if name == "Buyback" { "buyback" } else { "offspring" }, CV::I(1));
            }
        }
    }
    out
}

/// Delve and improvise pay with cards and artifacts.
fn pay_reductions(g: &mut Game, me: Pid, o: Oid, c: &Chars, cost: &Cost) {
    let base_generic: i64 = c.mana_cost.iter().filter(|s| is_num(s)).map(|s| s.parse::<i64>().unwrap_or(0)).sum();
    let paid_generic: i64 = cost.mana.iter().filter(|s| is_num(s)).map(|s| s.parse::<i64>().unwrap_or(0)).sum();
    let n = (base_generic - paid_generic).max(0) as usize;
    if c.keywords.iter().any(|k| k == "Delve") {
        let pool: Vec<Oid> = g.players[me].graveyard.iter().copied().filter(|x| *x != o).collect();
        let vals: Vec<f64> = pool.iter().map(|x| ai::value(g, *x)).collect();
        let mut idx: Vec<usize> = (0..pool.len()).collect();
        idx.sort_by(|a, b| vals[*a].partial_cmp(&vals[*b]).unwrap_or(std::cmp::Ordering::Equal));
        for i in idx.into_iter().take(n) {
            g.mv(pool[i], Zone::Exile, None);
        }
    }
    if c.keywords.iter().any(|k| k == "Improvise") {
        let mut arts = Vec::new();
        for x in g.bf() {
            if g.objs[x].controller == me && !g.objs[x].tapped && g.ch(x).is(ARTIFACT) {
                arts.push(x);
            }
        }
        for x in arts.into_iter().take(n) {
            g.objs[x].tapped = true;
        }
    }
}

fn cast_keywords(g: &mut Game, o: Oid, c: &Chars, item: &SpellItem, extra_kws: &[String]) {
    let me = g.objs[o].owner;
    let kws: Vec<String> = c.keywords.iter().cloned().chain(extra_kws.iter().cloned()).collect();
    if kws.iter().any(|k| k == "Storm") {
        let n = g.spells_cast_turn - 1;
        for _ in 0..n.max(0) {
            let mut cx = item.ctx.clone();
            cx.targets = None;
            g.stack.push(StackItem::Spell(SpellItem { obj: o, chain: item.chain.clone(), ctx: cx, dash: false, warp: false, copy: true }));
        }
    }
    for k in kws {
        if k == "Cascade" {
            cascade(g, o, c);
        }
    }
    if !c.is(CREATURE) {
        for x in g.bf() {
            if g.objs[x].controller == me && kw_has(&g.ch(x), "Prowess") {
                let ts = g.next_ts();
                g.effects.push(Rc::new(Eff::pump(vec![x], 1, 1, vec![], ts, x, "eot")));
            }
        }
        g.bump();
    }
    for x in g.bf() {
        let xc = g.ch(x);
        if g.objs[x].controller == me {
            for k in xc.keywords.iter() {
                if k == "Extort" && plan_payment(g, me, &["W/B".to_string()], None, None).is_some() && ai::want_extort() {
                    pay_mana(g, me, &["W/B".to_string()], None);
                    for op in g.alive_opps() {
                        g.lose_life(op, 1);
                        g.dmg_dealt_turn += 1;
                        g.total_damage += 1;
                    }
                    let n = g.alive_opps().len() as i64;
                    g.gain_life(me, n);
                }
            }
        }
    }
}

fn cascade(g: &mut Game, o: Oid, c: &Chars) {
    let me = g.objs[o].owner;
    let mut exiled = Vec::new();
    while !g.players[me].library.is_empty() {
        let t = g.players[me].library.remove(0);
        g.objs[t].zone = Zone::Exile;
        g.players[me].exile.push(t);
        let tc = g.base_cached(t);
        if !tc.is(LAND) && tc.cmc < c.cmc {
            if !cast(g, t, Some("free"), true, None, None, true) {
                exiled.push(t);
            }
            break;
        }
        exiled.push(t);
    }
    for t in exiled {
        if let Some(i) = g.players[me].exile.iter().position(|x| *x == t) {
            g.players[me].exile.remove(i);
            g.objs[t].zone = Zone::Library;
            g.players[me].library.push(t);
        }
    }
    g.bump();
}

// ============================================================================ activated abilities (rule 602)
pub type Act = (Oid, Chain, Cost, String);

fn synth(pairs: &[(&str, &str)]) -> Chain {
    Rc::new(vec![P::from(pairs)])
}

/// Every non-mana activated ability the player could activate now, plus keyword abilities.
pub fn activatable(g: &mut Game, me: Pid) -> Vec<Act> {
    let mut out = Vec::new();
    let mut objs = g.bf();
    objs.extend(g.players[me].hand.iter());
    objs.extend(g.players[me].graveyard.iter());
    objs.extend(g.players[me].command.iter());
    for o in objs {
        if g.objs[o].zone == Zone::Battlefield && g.objs[o].controller != me {
            continue;
        }
        let c = if g.objs[o].zone == Zone::Battlefield { g.ch(o) } else { g.base_cached(o) };
        let zone = g.objs[o].zone;
        for (i, ch) in c.abilities.iter().enumerate() {
            let Some(p) = ch.first() else { continue };
            if p.s("_kind") != "AB" || matches!(p.api(), "Mana" | "ManaReflected") {
                continue;
            }
            if !zone.in_list(p.or("ActivationZone", "Battlefield")) {
                continue;
            }
            out.push((o, ch.clone(), Cost::new(p.s("Cost")), format!("ab:{}", i)));
        }
        if zone == Zone::Battlefield {
            for k in c.keywords.iter() {
                if k.starts_with("Equip:") || k.starts_with("Equip ") {
                    let raw = if k.contains(':') { k.split_once(':').unwrap().1.split(':').next().unwrap_or("").to_string() } else { k[6..].to_string() };
                    out.push((
                        o,
                        synth(&[("_kind", "AB"), ("_api", "Attach"), ("ValidTgts", "Creature.YouCtrl"), ("SorcerySpeed", "True"), ("_equip", "True")]),
                        Cost::new(&raw),
                        "equip".into(),
                    ));
                } else if let Some(rest) = k.strip_prefix("Crew:") {
                    let n = rest.split(':').next().unwrap_or("");
                    out.push((
                        o,
                        synth(&[("_kind", "AB"), ("_api", "Animate"), ("Defined", "Self"), ("Types", "Creature,Artifact"), ("_crew", "True")]),
                        Cost::new(&format!("tapXType<{}/Creature.Other>", n)),
                        "crew".into(),
                    ));
                }
            }
        }
        for (ch, raw, key) in crate::keywords::keyword_abilities(g, me, o, &c) {
            out.push((o, ch, Cost::new(&raw), key));
        }
        if zone == Zone::Hand {
            for k in c.keywords.iter() {
                if let Some(rest) = k.strip_prefix("Cycling:") {
                    out.push((
                        o,
                        synth(&[("_kind", "AB"), ("_api", "Draw"), ("NumCards", "1"), ("ActivationZone", "Hand"), ("_cycle", "True")]),
                        Cost::new(&format!("{} Discard<1/CARDNAME>", rest)),
                        "cycling".into(),
                    ));
                } else if k.starts_with("TypeCycling:") {
                    let parts: Vec<&str> = k.split(':').collect();
                    out.push((
                        o,
                        synth(&[
                            ("_kind", "AB"),
                            ("_api", "ChangeZone"),
                            ("Origin", "Library"),
                            ("Destination", "Hand"),
                            ("ChangeType", parts.get(1).copied().unwrap_or("")),
                            ("ChangeNum", "1"),
                            ("ActivationZone", "Hand"),
                            ("_cycle", "True"),
                        ]),
                        Cost::new(&format!("{} Discard<1/CARDNAME>", parts.get(2).copied().unwrap_or(""))),
                        "typecycling".into(),
                    ));
                }
            }
        }
    }
    out
}

fn x_cost(cost: &Cost, x: i64) -> Cost {
    let mut cst = cost.clone();
    if cst.mana.iter().any(|s| s == "X") {
        cst.mana.retain(|s| s != "X");
        if x != 0 {
            cst.mana.push(x.to_string());
        }
    }
    cst
}

pub fn can_activate(g: &mut Game, me: Pid, o: Oid, ch: &Chain, cost: &Cost, key: &str, x: i64) -> bool {
    let p = &ch[0];
    let c = if g.objs[o].zone == Zone::Battlefield { g.ch(o) } else { g.base_cached(o) };
    let main = g.active == me && (g.phase == "Main1" || g.phase == "Main2") && g.stack.is_empty();
    if (p.is("SorcerySpeed", "True") || p.is("Planeswalker", "True") || p.has("_equip")) && !main {
        return false;
    }
    if p.is("Planeswalker", "True") && g.objs[o].loyalty_used {
        return false;
    }
    if p.is("PlayerTurn", "True") && g.active != me {
        return false;
    }
    if p.has("ActivationLimit") {
        let lim: i64 = p.s("ActivationLimit").parse().unwrap_or(0);
        if g.objs[o].activations.get(key).copied().unwrap_or(0) >= lim {
            return false;
        }
    }
    if p.has("GameActivationLimit") {
        let lim: i64 = p.s("GameActivationLimit").parse().unwrap_or(0);
        if g.objs[o].activations.get(&format!("game:{}", key)).copied().unwrap_or(0) >= lim {
            return false;
        }
    }
    let mut ctx = Ctx::new(Some(o), me, c.svars.clone());
    ctx.x = x;
    if !g.check_conditions(p, &ctx, "") {
        return false;
    }
    if p.has("ActivationCardsInHand") && g.players[me].hand.len() as i64 != p.s("ActivationCardsInHand").parse::<i64>().unwrap_or(-1) {
        return false;
    }
    if (p.has("ValidTgts") || p.has("TargetType")) && !targets_exist(g, p, &ctx) {
        return false;
    }
    if p.has("_equip") {
        let att = g.objs[o].attached;
        let mut any = false;
        for x2 in g.bf() {
            if g.objs[x2].controller == me && g.ch(x2).is(CREATURE) && Some(x2) != att {
                any = true;
                break;
            }
        }
        if !any {
            return false;
        }
    }
    let cst = x_cost(cost, x);
    if !can_pay_parts(g, me, &cst, o, &ctx) {
        return false;
    }
    if !cst.mana.is_empty() && plan_payment(g, me, &cst.mana, Some(o), None).is_none() {
        return false;
    }
    true
}

pub fn activate(g: &mut Game, me: Pid, o: Oid, ch: &Chain, cost: &Cost, key: &str, x: i64) -> bool {
    if !can_activate(g, me, o, ch, cost, key, x) {
        return false;
    }
    let p = ch[0].clone();
    let c = if g.objs[o].zone == Zone::Battlefield { g.ch(o) } else { g.base_cached(o) };
    let mut ctx = Ctx::new(Some(o), me, c.svars.clone());
    ctx.x = x;
    let mut targets = None;
    if p.has("ValidTgts") || p.has("TargetType") {
        match choose_targets(g, &p, &ctx) {
            Some(t) => targets = Some(t),
            None => return false,
        }
    }
    let cst = x_cost(cost, x);
    if !cst.mana.is_empty() && !pay_mana(g, me, &cst.mana, Some(o)) {
        return false;
    }
    pay_parts(g, me, &cst, o, &mut ctx);
    *g.objs[o].activations.entry(key.to_string()).or_insert(0) += 1;
    if p.has("GameActivationLimit") {
        *g.objs[o].activations.entry(format!("game:{}", key)).or_insert(0) += 1;
    }
    if p.is("Planeswalker", "True") {
        g.objs[o].loyalty_used = true;
    }
    let api = p.api().to_string();
    g.say(|g| format!("activate {} {}", g.objs[o].name(), api));
    if p.has("_crew") {
        let ts = g.next_ts();
        let mut e = Eff::pump(vec![o], 0, 0, vec![], ts, o, "eot");
        e.types = vec!["creature".into()];
        g.effects.push(Rc::new(e));
        g.bump();
        return true;
    }
    if p.has("_equip") {
        if let Some(Ent::O(t)) = targets.as_ref().and_then(|t| t.first().copied()) {
            g.objs[o].attached = Some(t);
        }
        g.bump();
        return true;
    }
    let item = Item {
        chain: ch.clone(),
        src: o,
        me,
        svars: ctx.svars.clone(),
        trig: Rc::new(Trig::default()),
        t: None,
        remembered: None,
        targets,
        x,
        sac_cost: ctx.sac_cost.clone(),
        discarded: ctx.discarded.clone(),
        exiled_cost: ctx.exiled_cost.clone(),
        tapped_cost: ctx.tapped_cost.clone(),
        py: None,
    };
    g.stack.push(StackItem::Ability(item));
    let mut t = Trig::new("AbilityCast");
    t.card = Some(o);
    t.activator = Some(Ent::P(me));
    t.ability = true;
    g.fire(t);
    if p.has("_cycle") {
        let mut t = Trig::new("Cycled");
        t.card = Some(o);
        g.fire(t);
    }
    g.bump();
    true
}

// ============================================================================ lands (rule 305)
pub fn play_land(g: &mut Game, o: Oid, free_drop: bool) -> bool {
    let me = g.objs[o].owner;
    if !free_drop && (g.lands_played >= g.land_drops || g.active != me || !(g.phase == "Main1" || g.phase == "Main2") || !g.stack.is_empty()) {
        return false;
    }
    let c = g.base_cached(o);
    if !c.is(LAND) {
        let cd = g.objs[o].cd.clone();
        if cd.faces.len() > 1 && cd.alternate.as_deref() == Some("Modal") && cd.faces[1].types.to_lowercase().contains("land") {
            g.objs[o].cd = face_def(&cd, 1);
            g.objs[o].face = 1;
            g.bump();
        } else {
            return false;
        }
    }
    if !free_drop {
        g.lands_played += 1;
    }
    g.move_obj(o, Zone::Battlefield, None, MoveOpts::default());
    let mut t = Trig::new("LandPlayed");
    t.card = Some(o);
    g.fire(t);
    g.say(|g| format!("land {}", g.objs[o].name()));
    true
}
