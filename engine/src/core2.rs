//! Port of goldfish/rules/core.py, second half: moving cards (with replacements and triggers), simple game
//! actions, triggers, the stack, state-based actions and the mana pool.

use crate::core::*;
use crate::data::*;
use std::rc::Rc;

pub struct MoveOpts {
    pub tapped: bool,
    pub position: i64,
    pub attacking: bool,
    pub cause: Option<&'static str>,
    pub quiet: bool,
    pub gain_control: Option<Pid>,
}
impl Default for MoveOpts {
    fn default() -> Self {
        MoveOpts { tapped: false, position: 0, attacking: false, cause: None, quiet: false, gain_control: None }
    }
}

impl Game {
    pub fn mv(&mut self, o: Oid, dest: Zone, ctx: Option<&Ctx>) -> Option<Oid> {
        self.move_obj(o, dest, ctx, MoveOpts::default())
    }
    pub fn mv_cause(&mut self, o: Oid, dest: Zone, cause: &'static str) -> Option<Oid> {
        self.move_obj(o, dest, None, MoveOpts { cause: Some(cause), ..Default::default() })
    }

    /// Move an object to a zone. Tokens leaving the battlefield cease to exist. Returns the object in its new zone.
    pub fn move_obj(&mut self, o: Oid, dest: Zone, ctx: Option<&Ctx>, opts: MoveOpts) -> Option<Oid> {
        let origin = self.objs[o].zone;
        let mut dest = dest;
        if self.objs[o].commander
            && matches!(dest, Zone::Graveyard | Zone::Exile)
            && origin != Zone::Command
            && !(dest == Zone::Exile && ctx.map(|c| c.src == Some(o)).unwrap_or(false))
        {
            dest = Zone::Command; // rule 903.9a: the owner may move it to the command zone
        }
        if origin == Zone::Battlefield && dest != Zone::Battlefield {
            let c = self.ch(o);
            self.objs[o].lki = Some(Rc::new(c.copy()));
        }
        let etb: EtbRef = Rc::new(std::cell::RefCell::new(Etb { tapped: opts.tapped, counters: Default::default() }));
        if !opts.quiet {
            dest = self.replace_move(o, origin, dest, &etb);
        }
        self.remove_from(o, origin);
        if self.objs[o].token && dest != Zone::Battlefield {
            self.after_leave(o);
            self.bump();
            if !opts.quiet {
                let mut t = Trig::new("ChangesZone");
                t.card = Some(o);
                t.origin = Some(origin);
                t.destination = Some(dest);
                t.cause = opts.cause;
                self.fire(t);
            }
            return None;
        }
        self.objs[o].zone = dest;
        self.bump();
        match dest {
            Zone::Battlefield => {
                let ts = self.next_ts();
                let turn = self.turn;
                {
                    let ob = &mut self.objs[o];
                    ob.controller = opts.gain_control.unwrap_or(ob.owner);
                    ob.tapped = etb.borrow().tapped;
                    ob.sick = true;
                    ob.entered_turn = turn;
                    ob.ts = ts;
                    ob.damage = 0;
                    ob.attacking = opts.attacking;
                }
                self.battlefield.push(o);
                self.entered_log.push(o);
                let cs: Vec<(String, i64)> = etb.borrow().counters.iter().map(|(k, v)| (k.clone(), *v)).collect();
                for (k, v) in cs {
                    *self.objs[o].counters.entry(k).or_insert(0) += v;
                }
                let c = self.ch(o);
                if c.is(PLANESWALKER) && c.loyalty.is_some() && !self.objs[o].counters.contains_key("LOYALTY") {
                    self.objs[o].counters.insert("LOYALTY".into(), c.loyalty.unwrap());
                }
                if c.is(BATTLE) && !self.objs[o].counters.contains_key("DEFENSE") {
                    let d = self.objs[o].cd.defense;
                    self.objs[o].counters.insert("DEFENSE".into(), d);
                }
                if c.subtypes.contains("saga") {
                    self.add_counters(o, "LORE", 1);
                }
                if !opts.quiet {
                    crate::keywords::on_etb(self, o);
                }
            }
            Zone::Library => {
                let owner = self.objs[o].owner;
                let lib = &mut self.players[owner].library;
                if opts.position == -1 || opts.position as usize >= lib.len() {
                    lib.push(o);
                } else {
                    lib.insert(opts.position.max(0) as usize, o);
                }
            }
            Zone::Stack | Zone::None | Zone::Limbo => {}
            z => {
                let owner = self.objs[o].owner;
                if let Some(v) = self.players[owner].zone_mut(z) {
                    v.push(o);
                }
            }
        }
        if origin == Zone::Battlefield {
            self.after_leave(o);
        }
        if dest != Zone::Battlefield {
            let ob = &mut self.objs[o];
            ob.tapped = false;
            if origin == Zone::Battlefield {
                ob.last_counters = ob.counters.clone();
            }
            if dest != Zone::Stack {
                ob.counters.clear();
                ob.attached = None;
            }
            ob.attacking = false;
        }
        if dest == Zone::Graveyard && origin == Zone::Battlefield {
            self.objs[o].died_at = self.turn;
            self.died_log.push(o);
            if let Some(lki) = self.objs[o].lki.clone() {
                if lki.keywords.iter().any(|k| matches!(kw_base(k), "Persist" | "Undying" | "Modular" | "Afterlife")) {
                    let owner = self.objs[o].owner;
                    self.pending.push_back(Item {
                        chain: Rc::new(vec![]),
                        src: o,
                        me: owner,
                        svars: new_svars(),
                        trig: Rc::new(Trig::default()),
                        t: None,
                        remembered: None,
                        targets: None,
                        x: 0,
                        sac_cost: None,
                        discarded: None,
                        exiled_cost: None,
                        tapped_cost: None,
                        py: Some(PyAct::OnDies(o, lki)),
                    });
                }
            }
        }
        self.say(|g| format!("moved {} {} -> {}", g.objs[o].name(), origin.name(), dest.name()));
        if dest == Zone::Exile && !opts.quiet {
            let mut t = Trig::new("Exiled");
            t.card = Some(o);
            self.fire(t);
        }
        if !opts.quiet {
            let mut t = Trig::new("ChangesZone");
            t.card = Some(o);
            t.origin = Some(origin);
            t.destination = Some(dest);
            t.cause = opts.cause;
            self.fire(t);
        }
        Some(o)
    }

    pub fn remove_from(&mut self, o: Oid, origin: Zone) {
        match origin {
            Zone::Battlefield => {
                if let Some(i) = self.battlefield.iter().position(|x| *x == o) {
                    self.battlefield.remove(i);
                }
            }
            Zone::Stack => self.stack.retain(|s| s.obj() != Some(o)),
            Zone::Library | Zone::Hand | Zone::Graveyard | Zone::Exile | Zone::Command => {
                let owner = self.objs[o].owner;
                let z = self.players[owner].zone_mut(origin).unwrap();
                if let Some(i) = z.iter().position(|x| *x == o) {
                    z.remove(i);
                }
            }
            _ => {}
        }
    }

    fn after_leave(&mut self, o: Oid) {
        for x in self.battlefield.clone() {
            if self.objs[x].attached == Some(o) {
                self.objs[x].attached = None;
            }
        }
        self.objs[o].attached = None;
        self.effects.retain(|e| !(e.pump && e.ids.contains(&o) && e.ids.len() == 1) && !(e.until == "leaves" && e.src == o));
    }

    fn replace_move(&mut self, o: Oid, origin: Zone, dest: Zone, etb: &EtbRef) -> Zone {
        let mut dest = dest;
        let c = if origin == Zone::Battlefield { self.ch(o) } else { self.base_cached(o) };
        if dest == Zone::Battlefield {
            let owner = self.objs[o].owner;
            let xpaid = self.objs[o].xpaid;
            for k in (*c.keywords).clone() {
                if k.starts_with("etbCounter:") {
                    let parts: Vec<&str> = k.split(':').collect();
                    let kind = parts[1].to_string();
                    let n = parts.get(2).copied().unwrap_or("1");
                    let mut ctx = Ctx::new(Some(o), owner, c.svars.clone());
                    ctx.x = xpaid;
                    let amt = self.amount(n, &ctx);
                    let amt = self.replace_counter(o, &kind, amt);
                    *etb.borrow_mut().counters.entry(kind).or_insert(0) += amt;
                } else if k.starts_with("ETBReplacement:") {
                    let parts: Vec<&str> = k.split(':').collect();
                    let sv = parts.get(2).copied().unwrap_or("");
                    if let Some(body) = c.sv(sv) {
                        let ch = chain_of(rparams(&body), &c.svars);
                        let mut ctx = Ctx::new(Some(o), owner, c.svars.clone());
                        ctx.etb = Some(etb.clone());
                        ctx.x = xpaid;
                        self.run_chain(&Rc::new(ch), &mut ctx);
                    }
                }
            }
            for r in (*c.replacements).clone() {
                if r.is("Event", "Moved") && r.s("Destination").contains("Battlefield") && r.s("ValidCard").starts_with("Card.Self") {
                    let ex = r.exec.clone().unwrap_or_default();
                    let mut ctx = Ctx::new(Some(o), owner, c.svars.clone());
                    ctx.etb = Some(etb.clone());
                    ctx.x = xpaid;
                    if self.check_conditions(&r, &ctx, "") {
                        self.run_chain(&ex, &mut ctx);
                    }
                }
            }
        }
        for src in self.bf() {
            if src == o {
                continue;
            }
            let sc = self.ch(src);
            for r in sc.replacements.iter() {
                if !r.is("Event", "Moved") {
                    continue;
                }
                if r.has("Destination") && !dest.in_list(r.s("Destination")) && r.s("Destination") != "Any" {
                    continue;
                }
                if r.has("Origin") && !origin.in_list(r.s("Origin")) && r.s("Origin") != "Any" {
                    continue;
                }
                let mut ctx = Ctx::new(Some(src), self.objs[src].controller, sc.svars.clone());
                ctx.etb = Some(etb.clone());
                let vc = if r.has("ValidCard") { r.s("ValidCard") } else { r.s("ValidLKI") };
                if !vc.is_empty() && !self.match_with(Ent::O(o), vc, &ctx, Some(&c)) {
                    continue;
                }
                let ex = r.exec.clone().unwrap_or_default();
                for p in ex.iter() {
                    let api = p.api();
                    if api == "ChangeZone" && p.has("Destination") {
                        if let Some(z) = Zone::parse(p.s("Destination")) {
                            dest = z;
                        }
                    } else if api == "Tap" && p.has("ETB") {
                        etb.borrow_mut().tapped = true;
                    } else if api == "PutCounter" && p.has("ETB") {
                        let kind = p.or("CounterType", "P1P1").to_string();
                        let n = self.amount(p.or("CounterNum", "1"), &ctx);
                        *etb.borrow_mut().counters.entry(kind).or_insert(0) += n;
                    }
                }
            }
        }
        dest
    }

    pub fn replace_counter(&mut self, o: Oid, kind: &str, n: i64) -> i64 {
        let mut n = n;
        for src in self.bf() {
            let sc = self.ch(src);
            for r in sc.replacements.iter() {
                if !r.is("Event", "AddCounter") {
                    continue;
                }
                let mut ctx = Ctx::new(Some(src), self.objs[src].controller, sc.svars.clone());
                ctx.repl = Some(Rc::new(Repl { counter_num: Some(n), ..Default::default() }));
                let vc = r.or("ValidCard", "Card");
                let vc = if vc.is_empty() { "Card".to_string() } else { vc.replace("+inZoneBattlefield", "") };
                if !self.match_(Ent::O(o), &vc, &ctx) {
                    continue;
                }
                if r.has("ValidCounterType") && r.s("ValidCounterType") != kind {
                    continue;
                }
                for p in r.exec.clone().unwrap_or_default().iter() {
                    if p.api() == "ReplaceCounter" {
                        let mut c2 = ctx.clone();
                        c2.repl = Some(Rc::new(Repl { counter_num: Some(n), ..Default::default() }));
                        n = self.amount(p.or("Amount", "0"), &c2);
                    }
                }
            }
        }
        n
    }

    // ------------------------------------------------------------------ simple game actions
    pub fn draw(&mut self, p: Pid, n: i64) {
        for _ in 0..n {
            if self.players[p].library.is_empty() {
                if p == 0 && self.win_on_empty_draw() {
                    self.win("drew from an empty library with a win replacement");
                    return;
                }
                self.players[p].drew_from_empty = true;
                return;
            }
            let o = self.players[p].library.remove(0);
            self.objs[o].zone = Zone::Hand;
            self.players[p].hand.push(o);
            self.players[p].drawn_turn += 1;
            self.bump();
            let mut t = Trig::new("Drawn");
            t.card = Some(o);
            t.player = Some(Ent::P(p));
            t.number = Some(self.players[p].drawn_turn);
            self.fire(t);
            if p == 0 && self.base_cached(o).keywords.iter().any(|k| k.starts_with("Miracle")) {
                let first = self.players[p].drawn_turn == 1;
                crate::keywords::on_draw(self, o, first);
            }
        }
    }

    fn win_on_empty_draw(&mut self) -> bool {
        for src in self.bf() {
            for r in self.ch(src).replacements.iter() {
                if r.is("Event", "Draw") && r.exec.as_ref().map(|e| e.iter().any(|x| x.api() == "WinsGame")).unwrap_or(false) {
                    return true;
                }
            }
        }
        false
    }

    pub fn win(&mut self, why: &str) {
        if !self.won && !self.lost {
            self.won = true;
            self.win_turn = Some(self.turn);
            self.win_why = why.to_string();
            let w = why.to_string();
            self.say(move |_| format!("WIN: {}", w));
        }
    }

    pub fn lose_life(&mut self, p: Pid, n: i64) {
        if n <= 0 {
            return;
        }
        self.players[p].life -= n;
        self.players[p].life_lost_turn += n;
        self.bump();
        let mut t = Trig::new("LifeLost");
        t.player = Some(Ent::P(p));
        t.life_amount = Some(n);
        self.fire(t);
    }

    pub fn gain_life(&mut self, p: Pid, n: i64) {
        if n <= 0 {
            return;
        }
        let mut n = n;
        for s in self.bf() {
            let sc = self.ch(s);
            for r in sc.replacements.iter() {
                if r.is("Event", "GainLife") && (p == 0) == (r.or("ValidPlayer", "You") == "You") {
                    for x in r.exec.clone().unwrap_or_default().iter() {
                        if x.api() == "ReplaceEffect" && sc.sv(x.s("VarValue")).unwrap_or_default().contains("Twice") {
                            n *= 2;
                        }
                    }
                }
            }
        }
        self.players[p].life += n;
        self.players[p].life_gained_turn += n;
        self.bump();
        let mut t = Trig::new("LifeGained");
        t.player = Some(Ent::P(p));
        t.life_amount = Some(n);
        self.fire(t);
    }

    /// Deal damage (rule 120): to players it's life loss (or poison with infect), to creatures marked damage.
    pub fn damage(&mut self, src: Oid, target: Ent, n: i64, combat: bool) -> i64 {
        if n <= 0 {
            return 0;
        }
        let sc = if matches!(self.objs[src].zone, Zone::Battlefield | Zone::Stack) {
            self.ch(src)
        } else {
            match self.objs[src].lki.clone() {
                Some(l) => l,
                None => self.base_cached(src),
            }
        };
        let n = self.replace_damage(src, target, n, combat);
        if n <= 0 {
            return 0;
        }
        let infect = kw_has(&sc, "Infect");
        match target {
            Ent::P(p) => {
                if infect {
                    self.players[p].poison += n;
                } else {
                    self.players[p].life -= n;
                    self.players[p].life_lost_turn += n;
                }
                self.players[p].damage_taken_turn += n;
                if combat && self.objs[src].commander {
                    *self.players[p].cmd_damage.entry(src).or_insert(0) += n;
                }
                if p != 0 {
                    self.dmg_dealt_turn += n;
                    self.total_damage += n;
                }
                for k in sc.keywords.iter() {
                    if k.starts_with("Toxic:") && combat {
                        self.players[p].poison += k.split(':').nth(1).and_then(|v| v.parse::<i64>().ok()).unwrap_or(0);
                    }
                }
            }
            Ent::O(t) => {
                let tc = self.ch(t);
                if tc.is(PLANESWALKER) {
                    *self.objs[t].counters.entry("LOYALTY".into()).or_insert(0) -= n;
                } else if tc.is(BATTLE) {
                    *self.objs[t].counters.entry("DEFENSE".into()).or_insert(0) -= n;
                } else if infect || kw_has(&sc, "Wither") {
                    *self.objs[t].counters.entry("M1M1".into()).or_insert(0) += n;
                } else {
                    self.objs[t].damage += n;
                }
                if kw_has(&sc, "Deathtouch") {
                    self.objs[t].deathtouched = true;
                }
            }
        }
        if kw_has(&sc, "Lifelink") {
            let c = self.objs[src].controller;
            self.gain_life(c, n);
        }
        self.bump();
        let mut t = Trig::new("DamageDone");
        t.source = Some(src);
        t.target = Some(target);
        t.damage_amount = Some(n);
        t.combat = combat;
        self.fire(t);
        n
    }

    fn replace_damage(&mut self, src: Oid, target: Ent, n: i64, combat: bool) -> i64 {
        let mut n = n;
        for s in self.bf() {
            let sc = self.ch(s);
            for r in sc.replacements.iter() {
                if !r.is("Event", "DamageDone") {
                    continue;
                }
                let mut ctx = Ctx::new(Some(s), self.objs[s].controller, sc.svars.clone());
                ctx.repl = Some(Rc::new(Repl { damage_amount: Some(n), ..Default::default() }));
                if r.has("ValidSource") && !self.match_(Ent::O(src), r.s("ValidSource"), &ctx) {
                    continue;
                }
                if r.has("ValidTarget") && !self.match_(target, r.s("ValidTarget"), &ctx) {
                    continue;
                }
                if r.is("IsCombat", "True") && !combat {
                    continue;
                }
                if r.is("Prevent", "True") || r.has("PreventionEffect") {
                    continue;
                }
                for x in r.exec.clone().unwrap_or_default().iter() {
                    if x.api() == "ReplaceEffect" && x.is("VarName", "DamageAmount") {
                        n = self.amount(x.s("VarValue"), &ctx);
                    } else if x.api() == "ReplaceDamage" {
                        n = self.amount(x.or("Amount", "0"), &ctx);
                    }
                }
            }
        }
        n
    }

    pub fn add_counters(&mut self, o: Oid, kind: &str, n: i64) {
        if n <= 0 {
            return;
        }
        let n = self.replace_counter(o, kind, n);
        if n <= 0 {
            return;
        }
        *self.objs[o].counters.entry(kind.to_string()).or_insert(0) += n;
        if kind == "P1P1" || kind == "M1M1" {
            let (a, b) = (self.objs[o].counters.get("P1P1").copied().unwrap_or(0), self.objs[o].counters.get("M1M1").copied().unwrap_or(0));
            if a != 0 && b != 0 {
                let m = a.min(b);
                self.objs[o].counters.insert("P1P1".into(), a - m);
                self.objs[o].counters.insert("M1M1".into(), b - m);
            }
        }
        self.bump();
        let mut t = Trig::new("CounterAdded");
        t.card = Some(o);
        t.counter_type = Some(kind.to_string());
        t.amount = Some(n);
        self.fire(t);
    }

    #[allow(clippy::too_many_arguments)]
    pub fn create_tokens(
        &mut self,
        script: &str,
        n: i64,
        ctx: &Ctx,
        tapped: bool,
        attacking: bool,
        owner: Option<Pid>,
        pump_kws: Option<Vec<String>>,
        counters: Option<(String, i64)>,
    ) -> Vec<Oid> {
        let Some(td) = token_def(script) else {
            let nm = self.src_name(ctx.src);
            self.flag(&nm, &format!("token {}", script));
            return vec![];
        };
        let owner = owner.unwrap_or(ctx.me);
        let mut n = self.replace_tokens(n, owner, &td);
        if self.battlefield.len() as i64 + n > 300 {
            n = (300 - self.battlefield.len() as i64).max(0);
            let nm = self.src_name(ctx.src);
            self.flag(&nm, "token cap");
        }
        let mut out = Vec::new();
        for _ in 0..n {
            let o = self.new_obj(td.clone(), owner, Zone::None, true);
            self.move_obj(o, Zone::Battlefield, Some(ctx), MoveOpts { tapped, attacking, ..Default::default() });
            if let Some((k, v)) = &counters {
                self.add_counters(o, k, *v);
            }
            if let Some(kws) = &pump_kws {
                let ts = self.next_ts();
                self.effects.push(Rc::new(Eff::pump(vec![o], 0, 0, kws.clone(), ts, o, "perm")));
            }
            out.push(o);
            let mut t = Trig::new("TokenCreated");
            t.card = Some(o);
            self.fire(t);
        }
        out
    }

    pub fn replace_tokens(&mut self, n: i64, owner: Pid, td: &CardDef) -> i64 {
        let mut n = n;
        for s in self.bf() {
            let sc = self.ch(s);
            for r in sc.replacements.iter() {
                if !r.is("Event", "CreateToken") {
                    continue;
                }
                if self.objs[s].controller != owner {
                    continue;
                }
                let vt = r.or("ValidToken", "Card.YouCtrl");
                if vt.split('.').next().unwrap_or("").contains("Creature") && td.types & CREATURE == 0 {
                    continue;
                }
                for x in r.exec.clone().unwrap_or_default().iter() {
                    if x.api() == "ReplaceToken" && x.or("Type", "Amount") == "Amount" {
                        let amt = x.s("Amount");
                        if amt.is_empty() {
                            n *= 2;
                        } else {
                            let mut ctx = Ctx::new(Some(s), self.objs[s].controller, sc.svars.clone());
                            ctx.repl = Some(Rc::new(Repl { token_num: Some(n), ..Default::default() }));
                            n = self.amount(amt, &ctx);
                        }
                    }
                }
            }
        }
        n
    }

    pub fn sacrifice(&mut self, o: Oid) {
        if self.objs[o].zone != Zone::Battlefield {
            return;
        }
        let mut t = Trig::new("Sacrificed");
        t.card = Some(o);
        self.fire(t);
        self.mv_cause(o, Zone::Graveyard, "sacrifice");
    }

    pub fn destroy(&mut self, o: Oid) {
        if self.objs[o].zone != Zone::Battlefield || kw_has(&self.ch(o), "Indestructible") {
            return;
        }
        self.mv_cause(o, Zone::Graveyard, "destroy");
    }

    // ------------------------------------------------------------------ triggers
    /// Check every trigger for an event and queue the ones that fire (rule 603).
    pub fn fire(&mut self, data: Trig) {
        if self.won {
            return;
        }
        if let Some(dl) = self.deadline {
            if now_secs() > dl {
                return;
            }
        }
        let data = Rc::new(data);
        let mode = data.mode.clone();
        let mut cands: Vec<Oid> = self.battlefield.clone();
        let mut seen: FxSet<Oid> = cands.iter().copied().collect();
        let mover = data.card;
        if mode == "ChangesZone" {
            if let Some(m) = mover {
                if seen.insert(m) {
                    cands.push(m);
                }
            }
        }
        let me = &self.players[0];
        for z in [&me.graveyard, &me.hand, &me.command, &me.exile] {
            for &o in z.iter() {
                if seen.insert(o) {
                    cands.push(o);
                }
            }
        }
        for e in self.effects.clone() {
            for t in e.triggers.iter() {
                self.try_trigger(t, e.src, &data, Some(&e), None);
            }
        }
        for src in cands {
            let ob = &self.objs[src];
            let c = if Some(src) == mover && ob.zone != Zone::Battlefield && ob.lki.is_some() && data.origin == Some(Zone::Battlefield) {
                ob.lki.clone().unwrap()
            } else if ob.zone == Zone::Battlefield {
                self.ch(src)
            } else {
                self.base_cached(src)
            };
            for t in c.triggers.iter() {
                let tz = t.or("TriggerZones", "Battlefield");
                let szone = self.objs[src].zone;
                let zone_ok = if Some(src) == mover && mode == "ChangesZone" {
                    szone.in_list(tz)
                        || data.origin.map(|z| z.in_list(tz)).unwrap_or(false)
                        || (t.s("ValidCard").starts_with("Card.Self") && (data.destination == Some(szone) || data.origin == Some(Zone::Battlefield)))
                } else {
                    szone.in_list(tz)
                };
                if !zone_ok {
                    continue;
                }
                self.try_trigger(t, src, &data, None, Some(&c));
            }
        }
        let mut i = 0;
        while i < self.delayed.len() {
            let dl = self.delayed[i].clone();
            if dl.t.or("Mode", "Phase") != mode {
                i += 1;
                continue;
            }
            let mut ctx = Ctx::new(Some(dl.src), dl.me, dl.svars.clone());
            ctx.remembered = dl.remembered.clone();
            if self.trigger_matches(&dl.t, dl.src, &data, &ctx) {
                self.pending.push_back(Item {
                    chain: dl.chain.clone(),
                    src: dl.src,
                    me: dl.me,
                    svars: dl.svars.clone(),
                    trig: data.clone(),
                    t: None,
                    remembered: dl.remembered.clone(),
                    targets: None,
                    x: 0,
                    sac_cost: None,
                    discarded: None,
                    exiled_cost: None,
                    tapped_cost: None,
                    py: None,
                });
                if !dl.persist {
                    self.delayed.remove(i);
                    continue;
                }
            }
            i += 1;
        }
    }

    fn try_trigger(&mut self, t: &Params, src: Oid, data: &Rc<Trig>, eff: Option<&Rc<Eff>>, c: Option<&Rc<Chars>>) {
        let mode = data.mode.as_str();
        let tm = t.s("Mode");
        let ok = tm == mode
            || (tm == "SpellCastOrCopy" && mode == "SpellCast")
            || (tm == "DamageDoneOnce" && mode == "DamageDone")
            || (tm == "ChangesZoneAll" && mode == "ChangesZone")
            || (tm == "CounterAddedOnce" && mode == "CounterAdded")
            || (tm == "AttackersDeclaredOneTarget" && mode == "AttackersDeclared")
            || (tm == "DiscardedAll" && mode == "Discarded")
            || (tm == "DamageDealtOnce" && mode == "DamageDone")
            || (tm == "LifeLostAll" && mode == "LifeLost")
            || (tm == "TokenCreatedOnce" && mode == "TokenCreated")
            || (tm == "RolledDieOnce" && mode == "RolledDie");
        if !ok {
            return;
        }
        let svars = match eff.and_then(|e| e.svars.clone()) {
            Some(s) => s,
            None => match &t.svars {
                Some(s) => s.clone(),
                None => match c {
                    Some(c) => c.svars.clone(),
                    None => self.base_cached(src).svars.clone(),
                },
            },
        };
        let mut ctx = Ctx::new(Some(src), self.objs[src].controller, svars.clone());
        ctx.trig = Some(data.clone());
        ctx.remembered = eff.map(|e| e.remembered.clone());
        if !self.trigger_matches(t, src, data, &ctx) {
            return;
        }
        if matches!(tm, "ChangesZoneAll" | "DamageDoneOnce" | "CounterAddedOnce" | "DiscardedAll" | "DamageDealtOnce" | "LifeLostAll" | "RolledDieOnce" | "TokenCreatedOnce")
        {
            let key = (t.id, src, self.ver_action);
            if self.once.contains(&key) {
                return;
            }
            self.once.insert(key);
        }
        let chain = t.exec.clone().unwrap_or_default();
        if chain.is_empty() {
            if t.has("Execute") {
                let n = self.objs[src].name().to_string();
                self.flag(&n, &format!("trigger body {}", t.s("Execute")));
            }
            return;
        }
        let item = Item {
            chain,
            src,
            me: self.objs[src].controller,
            svars,
            trig: data.clone(),
            t: Some(t.clone()),
            remembered: ctx.remembered.clone(),
            targets: None,
            x: 0,
            sac_cost: None,
            discarded: None,
            exiled_cost: None,
            tapped_cost: None,
            py: None,
        };
        if t.is("Static", "True") {
            let mut c2 = self.ctx_of(&item);
            let ch = item.chain.clone();
            self.run_chain(&ch, &mut c2);
        } else {
            self.pending.push_back(item);
        }
    }

    pub fn trigger_matches(&mut self, t: &P, src: Oid, data: &Trig, ctx: &Ctx) -> bool {
        let m = data.mode.as_str();
        let me = ctx.me;
        let vc = t.s("ValidCard");
        let card = data.card;
        match m {
            "ChangesZone" => {
                let zn = |z: Option<Zone>| z.map(|z| z.name()).unwrap_or("");
                if t.has("Origin") && t.s("Origin") != "Any" && !t.s("Origin").split(',').any(|x| x == zn(data.origin)) {
                    return false;
                }
                if t.has("Destination") && t.s("Destination") != "Any" && !t.s("Destination").split(',').any(|x| x == zn(data.destination)) {
                    return false;
                }
                if t.has("ExcludedDestinations") && t.s("ExcludedDestinations").split(',').any(|x| x == zn(data.destination)) {
                    return false;
                }
                let spec = if !vc.is_empty() { vc } else { t.s("ValidCards") };
                if !spec.is_empty() {
                    let Some(card) = card else { return false };
                    let cc = if data.origin == Some(Zone::Battlefield) { self.objs[card].lki.clone() } else { None };
                    if !self.match_rc(Ent::O(card), spec, ctx, cc) {
                        return false;
                    }
                }
            }
            "Phase" => {
                if !t.s("Phase").split(',').any(|x| x == self.phase) {
                    return false;
                }
                let vp = t.s("ValidPlayer");
                if !vp.is_empty() && !self.match_(Ent::P(self.active), vp, ctx) {
                    return false;
                }
            }
            "SpellCast" | "SpellCastOrCopy" | "AbilityCast" => {
                if !vc.is_empty() && !card.map(|c| self.match_(Ent::O(c), vc, ctx)).unwrap_or(false) {
                    return false;
                }
                let vap = t.s("ValidActivatingPlayer");
                if !vap.is_empty() && !data.activator.map(|a| self.match_(a, vap, ctx)).unwrap_or(false) {
                    return false;
                }
                if t.has("ValidSA") {
                    let sa = t.s("ValidSA");
                    if sa.contains("Spell") && data.ability {
                        return false;
                    }
                    if let Some(i) = sa.find("cmc") {
                        let r = &sa[i + 3..];
                        if r.len() > 2 && matches!(&r[..2], "GE" | "LE" | "EQ") {
                            let digits: String = r[2..].chars().take_while(|c| c.is_ascii_digit()).collect();
                            if !digits.is_empty() {
                                if let Some(card) = card {
                                    let cm = self.base_cached(card).cmc;
                                    if !cmp(cm, &r[..2], digits.parse().unwrap_or(0)) {
                                        return false;
                                    }
                                }
                            }
                        }
                    }
                }
                if t.has("ActivatorThisTurnCast") {
                    let n = self.spells_cast_turn;
                    if !compare(n, t.s("ActivatorThisTurnCast"), self, ctx) {
                        return false;
                    }
                }
            }
            "Attacks" => {
                if !vc.is_empty() && !data.attacker.map(|a| self.match_(Ent::O(a), vc, ctx)).unwrap_or(false) {
                    return false;
                }
                if t.is("Alone", "True") && self.attackers_declared != 1 {
                    return false;
                }
            }
            "AttackersDeclared" | "AttackersDeclaredOneTarget" => {
                let ap = t.s("AttackingPlayer");
                if !ap.is_empty() && !self.match_(Ent::P(me), ap, ctx) {
                    return false;
                }
            }
            "DamageDone" | "DamageDoneOnce" => {
                let vs = t.s("ValidSource");
                if !vs.is_empty() && !data.source.map(|s| self.match_(Ent::O(s), vs, ctx)).unwrap_or(false) {
                    return false;
                }
                let vt = t.s("ValidTarget");
                if !vt.is_empty() && !data.target.map(|s| self.match_(s, vt, ctx)).unwrap_or(false) {
                    return false;
                }
                if t.is("CombatDamage", "True") && !data.combat {
                    return false;
                }
                if t.is("CombatDamage", "False") && data.combat {
                    return false;
                }
            }
            "Drawn" => {
                if !vc.is_empty() && !card.map(|c| self.match_(Ent::O(c), vc, ctx)).unwrap_or(false) {
                    return false;
                }
                if t.has("Number") && data.number.map(|n| n.to_string()).unwrap_or_else(|| "None".into()) != t.s("Number") {
                    return false;
                }
            }
            "LifeGained" | "LifeLost" | "LifeLostAll" => {
                let vp = t.s("ValidPlayer");
                if !vp.is_empty() && !data.player.map(|p| self.match_(p, vp, ctx)).unwrap_or(false) {
                    return false;
                }
            }
            "TurnFaceUp" | "Scry" | "Surveil" | "ClassLevelGained" | "Exiled" | "RolledDie" | "FlippedCoin" => {
                if !vc.is_empty() {
                    if let Some(c) = card {
                        if !self.match_(Ent::O(c), vc, ctx) {
                            return false;
                        }
                    }
                }
            }
            "Sacrificed" | "Discarded" | "TapsForMana" | "Taps" | "Untaps" | "TokenCreated" | "TokenCreatedOnce" | "Cycled" | "LandPlayed"
            | "CounterAdded" | "CounterAddedOnce" | "Exploited" | "SearchedLibrary" | "Transformed" | "Milled" => {
                if !vc.is_empty() {
                    if let Some(c) = card {
                        if !self.match_(Ent::O(c), vc, ctx) {
                            return false;
                        }
                    }
                }
                if m.starts_with("CounterAdded") && t.has("CounterType") && Some(t.s("CounterType")) != data.counter_type.as_deref() {
                    return false;
                }
                if m == "SearchedLibrary" && t.has("ValidPlayer") && !self.match_(Ent::P(me), t.s("ValidPlayer"), ctx) {
                    return false;
                }
            }
            "Always" => {}
            _ => return false,
        }
        if !self.check_conditions(t, ctx, "") {
            return false;
        }
        if t.is("PlayerTurn", "True") && self.active != me {
            return false;
        }
        if t.is("OpponentTurn", "True") && self.active == me {
            return false;
        }
        if t.has("ActivationLimit") {
            let lim: i64 = t.s("ActivationLimit").parse().unwrap_or(0);
            let key = format!("trig:{}", t.id);
            let cur = self.objs[src].activations.get(&key).copied().unwrap_or(0);
            if cur >= lim {
                return false;
            }
            self.objs[src].activations.insert(key, cur + 1);
        }
        true
    }

    pub fn ctx_of(&self, item: &Item) -> Ctx {
        let mut c = Ctx::new(Some(item.src), item.me, item.svars.clone());
        c.trig = Some(item.trig.clone());
        c.remembered = item.remembered.clone();
        c.x = item.x;
        c.sac_cost = item.sac_cost.clone();
        c.discarded = item.discarded.clone();
        c.exiled_cost = item.exiled_cost.clone();
        c.tapped_cost = item.tapped_cost.clone();
        c
    }

    // ------------------------------------------------------------------ the stack
    /// Put waiting triggers on the stack, then resolve everything: opponents always pass priority.
    pub fn flush_triggers(&mut self) {
        let mut guard = 0;
        while (!self.pending.is_empty() || !self.stack.is_empty()) && !self.won && guard < 3000 {
            guard += 1;
            if guard % 100 == 0 {
                if let Some(dl) = self.deadline {
                    if now_secs() > dl {
                        break;
                    }
                }
            }
            while let Some(it) = self.pending.pop_front() {
                if let Some(t) = &it.t {
                    if t.has("OptionalDecider") && !crate::ai::want_trigger(self, &it) {
                        continue;
                    }
                }
                self.stack.push(StackItem::Ability(it));
            }
            if !self.stack.is_empty() {
                self.resolve_top();
            }
            self.sba();
        }
        if guard >= 3000 {
            self.flag("(loop)", "stack did not settle");
            self.stack.clear();
            self.pending.clear();
        }
    }

    pub fn resolve_top(&mut self) {
        let Some(s) = self.stack.pop() else { return };
        self.ver_action += 1;
        if self.once.len() > 64 {
            self.once.clear();
        }
        match s {
            StackItem::Ability(it) => {
                if let Some(py) = &it.py {
                    match py {
                        PyAct::OnDies(o, lki) => crate::keywords::on_dies(self, *o, lki.clone()),
                    }
                    self.bump();
                    return;
                }
                let mut ctx = self.ctx_of(&it);
                ctx.targets = it.targets.clone();
                self.run_chain(&it.chain, &mut ctx);
            }
            StackItem::Spell(sp) => self.resolve_spell(sp),
        }
        self.bump();
    }

    fn resolve_spell(&mut self, s: SpellItem) {
        let o = s.obj;
        let c = self.ch(o);
        let mut ctx = s.ctx.clone();
        if c.types & PERMANENT_TYPES != 0 {
            self.remove_from_stack(o);
            self.objs[o].zone = Zone::Stack;
            let tg = ctx.targets.as_ref().and_then(|t| t.first().copied());
            if c.subtypes.contains("aura") {
                let bad = match tg {
                    None => true,
                    Some(Ent::O(t)) => self.objs[t].zone != Zone::Battlefield,
                    _ => false,
                };
                if bad {
                    self.mv(o, Zone::Graveyard, None);
                    return;
                }
            }
            let new = self.mv(o, Zone::Battlefield, Some(&ctx));
            if let Some(n) = new {
                if c.subtypes.contains("aura") {
                    if let Some(Ent::O(t)) = tg {
                        self.objs[n].attached = Some(t);
                    }
                }
                if s.dash {
                    self.objs[n].temp = Some("hand".into());
                    self.objs[n].dashed = true;
                }
                if s.warp {
                    self.objs[n].temp = Some("exile_warp".into());
                    self.objs[n].warped = true;
                }
            }
            return;
        }
        if s.copy {
            self.run_chain(&s.chain, &mut ctx);
            self.remove_from_stack(o);
            return;
        }
        self.run_chain(&s.chain, &mut ctx);
        self.remove_from_stack(o);
        if self.objs[o].zone == Zone::Stack {
            let ob = &self.objs[o];
            if ob.flashback || ob.escaped {
                self.mv(o, Zone::Exile, None);
            } else if ob.chosen_true("buyback") {
                self.objs[o].chosen.shift_remove("buyback");
                self.mv(o, Zone::Hand, None);
            } else if c.keywords.iter().any(|k| k == "Rebound") && ob.cast_from == Some(Zone::Hand) {
                self.mv(o, Zone::Exile, None);
                let me = self.objs[o].controller;
                self.delayed.push(Delayed {
                    t: P::from(&[("Mode", "Phase"), ("Phase", "Upkeep"), ("ValidPlayer", "You")]),
                    src: o,
                    me,
                    svars: c.svars.clone(),
                    chain: Rc::new(vec![P::from(&[("_api", "Play"), ("Defined", "Self"), ("WithoutManaCost", "True"), ("Optional", "True")])]),
                    remembered: None,
                    persist: false,
                });
            } else {
                self.mv(o, Zone::Graveyard, None);
            }
        }
    }

    pub fn remove_from_stack(&mut self, o: Oid) {
        self.stack.retain(|x| x.obj() != Some(o));
    }

    pub fn run_chain(&mut self, chain: &Chain, ctx: &mut Ctx) {
        crate::effects::run_ability(self, chain, ctx);
    }

    // ------------------------------------------------------------------ state-based actions (rule 704)
    pub fn sba(&mut self) {
        let mut changed = true;
        let mut n = 0;
        while changed && n < 50 {
            n += 1;
            changed = false;
            for p in 0..self.players.len() {
                if self.players[p].lost {
                    continue;
                }
                if p == 0 && self.cant_lose() {
                    continue;
                }
                let pl = &self.players[p];
                if pl.life <= 0 || pl.poison >= 10 || pl.cmd_damage.values().any(|v| *v >= 21) || (p == 0 && pl.drew_from_empty) {
                    self.players[p].lost = true;
                    changed = true;
                    if p == 0 {
                        self.lost = true;
                    }
                }
            }
            if !self.won && self.players.len() > 1 && self.opps().all(|p| self.players[p].lost) {
                self.win("all opponents lost");
                return;
            }
            if self.lost {
                return;
            }
            for o in self.bf() {
                if self.objs[o].zone != Zone::Battlefield {
                    continue;
                }
                let c = self.ch(o);
                if c.is(CREATURE) {
                    if let Some(t) = c.toughness {
                        if t <= 0 {
                            self.mv_cause(o, Zone::Graveyard, "sba");
                            changed = true;
                            continue;
                        }
                        let ob = &self.objs[o];
                        if ((ob.damage >= t && ob.damage > 0) || (ob.deathtouched && ob.damage > 0)) && !kw_has(&c, "Indestructible") {
                            self.mv_cause(o, Zone::Graveyard, "sba");
                            changed = true;
                            continue;
                        }
                    }
                }
                if c.is(PLANESWALKER) && self.objs[o].counters.get("LOYALTY").copied().unwrap_or(0) <= 0 {
                    self.mv_cause(o, Zone::Graveyard, "sba");
                    changed = true;
                    continue;
                }
                if c.subtypes.contains("aura") {
                    let a = self.objs[o].attached;
                    if a.is_none() || !self.battlefield.contains(&a.unwrap()) {
                        self.mv_cause(o, Zone::Graveyard, "sba");
                        changed = true;
                        continue;
                    }
                }
                if let Some(a) = self.objs[o].attached {
                    if c.subtypes.contains("equipment") && !(self.battlefield.contains(&a) && self.ch(a).is(CREATURE)) {
                        self.objs[o].attached = None;
                        self.bump();
                    }
                }
                if c.subtypes.contains("saga") && self.stack.is_empty() && self.pending.is_empty() {
                    let chapters: Vec<&String> = c.keywords.iter().filter(|k| k.starts_with("Chapter:")).collect();
                    let fin: i64 = chapters.first().and_then(|k| k.split(':').nth(1)).and_then(|v| v.parse().ok()).unwrap_or(3);
                    if self.objs[o].counters.get("LORE").copied().unwrap_or(0) >= fin {
                        self.mv_cause(o, Zone::Graveyard, "sba");
                        changed = true;
                        continue;
                    }
                }
            }
            // legend rule
            let mut seen: indexmap::IndexMap<String, Oid> = indexmap::IndexMap::new();
            let ignore = {
                let mut ig = false;
                for x in self.bf() {
                    if self.ch(x).statics.iter().any(|st| st.is("Mode", "IgnoreLegendRule")) {
                        ig = true;
                        break;
                    }
                }
                ig
            };
            for o in self.bf() {
                if self.objs[o].zone != Zone::Battlefield {
                    continue;
                }
                let c = self.ch(o);
                if c.supertypes & LEGENDARY != 0 && self.objs[o].controller == 0 && !ignore {
                    if let Some(&keep) = seen.get(&c.name) {
                        let drop_new = crate::ai::legend_keep(self, keep, o);
                        let drop = if drop_new { o } else { keep };
                        seen.insert(c.name.clone(), if drop == o { keep } else { o });
                        self.mv_cause(drop, Zone::Graveyard, "legend rule");
                        changed = true;
                    } else {
                        seen.insert(c.name.clone(), o);
                    }
                }
            }
            if changed {
                self.bump();
            }
        }
    }

    fn cant_lose(&mut self) -> bool {
        for o in self.bf() {
            if self.objs[o].controller == 0 {
                for r in self.ch(o).replacements.iter() {
                    if r.is("Event", "GameLoss") && r.is("Layer", "CantHappen") && r.or("ValidPlayer", "You").contains("You") {
                        return true;
                    }
                }
            }
        }
        false
    }

    pub fn static_mode(&mut self, mode: &str, me: Option<Pid>) -> Vec<(Oid, Params)> {
        let mut out = Vec::new();
        for o in self.bf() {
            if me.is_none() || self.objs[o].controller == me.unwrap() {
                for st in self.ch(o).statics.iter() {
                    if st.is("Mode", mode) {
                        out.push((o, st.clone()));
                    }
                }
            }
        }
        out
    }

    // ------------------------------------------------------------------ mana
    pub fn add_mana(&mut self, sym: &str, n: i64, restrict: Option<String>, src: Option<Oid>) {
        for _ in 0..n {
            self.pool.push((sym.to_string(), restrict.clone(), src));
        }
        self.bump();
    }

    pub fn empty_pool(&mut self) {
        if self.pool.is_empty() {
            return;
        }
        for o in self.bf() {
            if self.objs[o].controller == 0 && self.ch(o).replacements.iter().any(|r| r.is("Event", "LoseMana")) {
                return; // Omnath, Kruphix, Upwelling: mana doesn't empty
            }
        }
        for o in self.bf() {
            if self.ch(o).statics.iter().any(|st| st.is("Mode", "UnspentMana")) {
                return;
            }
        }
        self.pool.clear();
    }
}
