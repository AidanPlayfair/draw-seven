//! What each Forge ability type does (port of goldfish/rules/effects.py).

use crate::actions as A;
use crate::ai;
use crate::core::*;
use crate::core2::MoveOpts;
use crate::data::*;
use std::rc::Rc;

pub enum Res {
    Ok,
    Stop,
    Err(String),
}

pub const NOOP: [&str; 63] = [
    "Cleanup", "TargetOnly", "Bookkeeping", "Regenerate", "Goad", "ChangeTargets", "Phases", "RearrangeTopOfLibrary", "RevealHand", "Reveal",
    "ReplaceToken", "ReplaceCounter", "ReplaceEffect", "ReplaceDamage", "ReplaceMana", "AlterAttribute", "PreventDamage", "PreventDamageAll",
    "Protection", "ProtectionAll", "MustBlock", "Detain", "Block", "Shuffle", "ChooseDirection", "Pump", "Debuff", "DebuffAll", "TapOrUntap",
    "PlayLandVariant", "ControlPlayer", "Vote", "StoreMap", "Camouflage", "Clash", "Subgame", "AssignGroup", "AnimateAll", "Fog",
    "RemoveFromCombat", "GainControlVariant", "DamageResolve", "Radiation", "Empower", "ChooseEvenOdd", "PermanentCreature",
    "PermanentNoncreature", "Nothing", "ChangeCombatants", "VillainousChoice", "Meld", "OpenAttraction", "EndTurn", "TimeTravel", "PutSticker",
    "Assimilate", "ExchangeLifeVariant", "ExchangeLife", "", "", "", "", "",
];
pub const NEED_OPPONENT: [&str; 9] =
    ["Counter", "GainControl", "Fight", "ExchangeControl", "ControlGain", "ControlExchange", "ControlSpell", "CopySpellAbility", "ChangeText"];

pub const HANDLERS: [&str; 96] = [
    "Mana", "ManaReflected", "ChangeZone", "ChangeZoneAll", "Draw", "Mill", "Discard", "Dig", "DigUntil", "Scry", "Surveil", "PeekAndReveal",
    "Token", "Investigate", "Amass", "PutCounter", "PutCounterAll", "RemoveCounter", "RemoveCounterAll", "Proliferate", "DealDamage", "DamageAll",
    "GainLife", "LoseLife", "SetLife", "WinsGame", "LosesGame", "Pump", "PumpAll", "Animate", "AnimateAll", "Effect", "Destroy", "DestroyAll",
    "Sacrifice", "SacrificeAll", "Tap", "Untap", "TapAll", "UntapAll", "Charm", "GenericChoice", "Branch", "NameCard", "ChooseType",
    "ChooseColor", "ChooseNumber", "ChoosePlayer", "ChooseCard", "StoreSVar", "CopyPermanent", "Clone", "Play", "AddPhase", "AddTurn", "Repeat",
    "RepeatEach", "DelayedTrigger", "ImmediateTrigger", "Attach", "SetState", "Seek", "Explore", "Connive", "Discover", "Manifest", "Cloak",
    "Monarch", "BecomeMonarch", "MakeCard", "RollDice", "Unattach", "AddOrRemoveCounter", "DigMultiple", "EachDamage", "Blight",
    "MultiplyCounter", "MoveCounter", "Earthbend", "Poison", "TwoPiles", "ManifestDread", "Recruit", "FlipCoin", "FlipACoin", "Mutate",
    "Incubate", "Endure", "Venture", "TakeInitiative", "Initiative", "RingTemptsYou", "Learn", "Airbend", "ChooseSource", "Reorder",
];
const UNSUPPORTED_SIMPLE: [&str; 12] = [
    "Venture", "TakeInitiative", "Initiative", "RingTemptsYou", "Learn", "Airbend", "ChooseSource", "Reorder", "ExchangePower",
    "ManaReflectedEffect", "Abandon", "Dungeon",
];

pub fn has_handler(api: &str) -> bool {
    HANDLERS.contains(&api) || UNSUPPORTED_SIMPLE.contains(&api)
}
pub fn is_noop(api: &str) -> bool {
    !api.is_empty() && NOOP.contains(&api)
}
pub fn needs_opponent(api: &str) -> bool {
    NEED_OPPONENT.contains(&api)
}

pub fn harmful(p: &P) -> bool {
    let api = p.api();
    if matches!(api, "Destroy" | "DealDamage" | "LoseLife" | "Discard" | "Mill" | "Tap" | "Sacrifice" | "Counter" | "GainControl" | "Fight" | "Debuff" | "SacrificeAll")
    {
        return true;
    }
    if api == "ChangeZone" && p.is("Origin", "Battlefield") && matches!(p.s("Destination"), "Exile" | "Hand" | "Library" | "Graveyard") {
        return true;
    }
    if api == "Pump" && (p.s("NumAtt").starts_with('-') || p.is("IsCurse", "True")) {
        return true;
    }
    p.is("IsCurse", "True")
}

// ============================================================================ running an ability chain
/// Resolve an ability and its sub-abilities in order (rule 608.2).
pub fn run_ability(g: &mut Game, chain: &Chain, ctx: &mut Ctx) {
    g.depth += 1;
    run_inner(g, chain, ctx);
    g.depth -= 1;
}

fn run_inner(g: &mut Game, chain: &Chain, ctx: &mut Ctx) {
    if g.depth > 40 {
        let n = g.src_name(ctx.src);
        g.flag(&n, "recursion limit");
        return;
    }
    let targets = ctx.targets.clone();
    for (i, p) in chain.iter().enumerate() {
        if g.won {
            return;
        }
        let mut c2 = ctx.clone();
        if p.has("ValidTgts") || p.has("TargetType") || (p.has("TgtPrompt") && !p.has("Defined")) {
            if i == 0 && targets.is_some() {
                c2.targets = targets.clone();
            } else {
                match choose_targets(g, p, &c2) {
                    None => {
                        if i == 0 {
                            return; // no legal target: the ability does nothing
                        }
                        continue;
                    }
                    Some(t) => {
                        c2.targets = Some(t.clone());
                        let keep = matches!(&ctx.targets, Some(v) if !v.is_empty());
                        if i == 0 || !keep {
                            ctx.targets = Some(t);
                        }
                    }
                }
            }
            ctx.parent_targets = c2.targets.clone();
        } else if ctx.targets.is_some() {
            c2.targets = ctx.targets.clone();
        }
        if !g.check_conditions(p, &c2, "Condition") {
            continue;
        }
        if p.has("UnlessCost") {
            let payer = p.or("UnlessPayer", "You");
            if (payer == "You" || payer == "Player.You") && A::try_pay_unless(g, p.s("UnlessCost"), &mut c2, true) {
                continue;
            }
        }
        if p.has("OptionalDecider") && matches!(p.s("OptionalDecider"), "You" | "Player.You") && !ai::want_optional(g, p, &c2) {
            continue;
        }
        let api = p.api().to_string();
        if api.starts_with('_') {
            crate::keywords::run_keyword_api(g, p, &mut c2);
            continue;
        }
        let res = dispatch(g, &api, p, &mut c2);
        let res = match res {
            None => {
                if is_noop(&api) {
                    remember(g, p, &c2, &[]);
                    continue;
                }
                if needs_opponent(&api) {
                    continue;
                }
                let n = g.src_name(c2.src);
                g.flag(&n, &format!("ability {}", api));
                continue;
            }
            Some(Res::Err(e)) => {
                let n = g.src_name(c2.src);
                g.flag(&n, &e);
                Res::Ok
            }
            Some(r) => r,
        };
        if c2.sacrificed.is_some() {
            ctx.sacrificed = c2.sacrificed.clone();
        }
        if c2.discarded.is_some() {
            ctx.discarded = c2.discarded.clone();
        }
        ctx.x = c2.x;
        if c2.trig_remembered.is_some() {
            ctx.trig_remembered = c2.trig_remembered.clone();
        }
        if let Res::Stop = res {
            return;
        }
    }
}

fn dispatch(g: &mut Game, api: &str, p: &Params, ctx: &mut Ctx) -> Option<Res> {
    Some(match api {
        "Mana" | "ManaReflected" => mana(g, p, ctx),
        "ChangeZone" => {
            change_zone(g, p, ctx);
            Res::Ok
        }
        "ChangeZoneAll" => change_zone_all(g, p, ctx),
        "Draw" => draw(g, p, ctx),
        "Mill" => mill(g, p, ctx),
        "Discard" => discard(g, p, ctx),
        "Dig" | "DigMultiple" => dig(g, p, ctx),
        "DigUntil" => dig_until(g, p, ctx),
        "Scry" | "Surveil" => scry(g, p, ctx),
        "PeekAndReveal" => peek(g, p, ctx),
        "Token" => {
            token(g, p, ctx);
            Res::Ok
        }
        "Investigate" => {
            let n = g.amount(p.or("Num", "1"), ctx);
            g.create_tokens("c_a_clue_draw", n, ctx, false, false, None, None, None);
            Res::Ok
        }
        "Amass" => amass(g, p, ctx),
        "PutCounter" => put_counter(g, p, ctx),
        "PutCounterAll" => put_counter_all(g, p, ctx),
        "RemoveCounter" | "RemoveCounterAll" => remove_counter(g, p, ctx),
        "Proliferate" => proliferate(g, ctx),
        "DealDamage" => deal_damage(g, p, ctx),
        "DamageAll" => damage_all(g, p, ctx),
        "GainLife" => {
            let n = g.amount(p.or("LifeAmount", "0"), ctx);
            for pl in players_of(g, p, ctx, "You") {
                g.gain_life(pl, n);
            }
            Res::Ok
        }
        "LoseLife" => {
            let n = g.amount(p.or("LifeAmount", "0"), ctx);
            for pl in players_of(g, p, ctx, "You") {
                g.lose_life(pl, n);
                if pl != 0 {
                    g.dmg_dealt_turn += n;
                    g.total_damage += n;
                }
            }
            Res::Ok
        }
        "SetLife" => {
            let n = g.amount(p.or("LifeAmount", "0"), ctx);
            for pl in players_of(g, p, ctx, "You") {
                g.players[pl].life = n;
            }
            g.bump();
            Res::Ok
        }
        "WinsGame" => {
            for e in g.defined(p.or("Defined", "You"), ctx) {
                if e == Ent::P(0) {
                    let n = g.src_name(ctx.src);
                    g.win(&format!("{} wins the game", n));
                    return Some(Res::Stop);
                }
            }
            Res::Ok
        }
        "LosesGame" => {
            for e in g.defined(p.or("Defined", "TargetedPlayer"), ctx) {
                if let Ent::P(pl) = e {
                    g.players[pl].lost = true;
                }
            }
            g.bump();
            g.sba();
            Res::Ok
        }
        "Pump" => pump(g, p, ctx),
        "PumpAll" => pump_all(g, p, ctx),
        "Animate" => animate(g, p, ctx),
        "AnimateAll" => animate_all(g, p, ctx),
        "Effect" => effect(g, p, ctx),
        "Destroy" => {
            for e in objs_of(g, p, ctx, "Defined", "Self") {
                if let Ent::O(o) = e {
                    g.destroy(o);
                }
            }
            Res::Ok
        }
        "DestroyAll" => {
            let spec = p.or("ValidCards", "Card").to_string();
            for o in valid_bf(g, &spec, ctx) {
                g.destroy(o);
            }
            Res::Ok
        }
        "Sacrifice" => sacrifice(g, p, ctx),
        "SacrificeAll" => {
            let spec = p.or("ValidCards", "Card").to_string();
            for o in valid_bf(g, &spec, ctx) {
                g.sacrifice(o);
            }
            Res::Ok
        }
        "Tap" | "Untap" => tap(g, p, ctx),
        "TapAll" | "UntapAll" => {
            let t = api == "TapAll";
            let spec = p.or("ValidCards", "Card").to_string();
            for o in valid_bf(g, &spec, ctx) {
                g.objs[o].tapped = t;
            }
            g.bump();
            Res::Ok
        }
        "Charm" => charm(g, p, ctx),
        "GenericChoice" => generic_choice(g, p, ctx),
        "Branch" => {
            let v = g.amount(p.or("BranchConditionSVar", "0"), ctx);
            let ok = compare(v, p.or("BranchConditionSVarCompare", "GE1"), g, ctx);
            let name = if ok { p.s("TrueSubAbility") } else { p.s("FalseSubAbility") };
            let body = ctx.svars.borrow().get(name).cloned();
            if let Some(b) = body.filter(|_| !name.is_empty()) {
                let ch = Rc::new(chain_of(rparams(&b), &ctx.svars));
                run_ability(g, &ch, ctx);
            }
            Res::Ok
        }
        "NameCard" => {
            let n = ai::name_card(g);
            if let Some(s) = ctx.src {
                g.objs[s].chosen.insert("name", CV::S(n));
            }
            Res::Ok
        }
        "ChooseType" => {
            let t = ai::choose_type(g);
            if let Some(s) = ctx.src {
                g.objs[s].chosen.insert("type", CV::S(t));
            }
            g.bump();
            Res::Ok
        }
        "ChooseColor" => {
            let t = ai::choose_color(g);
            if let Some(s) = ctx.src {
                g.objs[s].chosen.insert("color", CV::S(t));
            }
            g.bump();
            Res::Ok
        }
        "ChooseNumber" => {
            let n = g.amount(p.or("Max", "1"), ctx);
            if let Some(s) = ctx.src {
                g.objs[s].chosen.insert("number", CV::I(n));
            }
            Res::Ok
        }
        "ChoosePlayer" => {
            let pl = g.alive_opps().first().copied().unwrap_or(ctx.me);
            if let Some(s) = ctx.src {
                g.objs[s].chosen.insert("player", CV::P(pl));
            }
            Res::Ok
        }
        "ChooseCard" => choose_card(g, p, ctx),
        "StoreSVar" => store_svar(g, p, ctx),
        "CopyPermanent" => {
            copy_permanent(g, p, ctx);
            Res::Ok
        }
        "Clone" => clone(g, p, ctx),
        "Play" => play(g, p, ctx),
        "AddPhase" => {
            let ph = p.or("ExtraPhase", "Combat");
            if ph.contains("Combat") || ph.contains("BeginCombat") {
                g.extra_combats += g.amount(p.or("NumPhases", "1"), ctx);
            } else {
                let n = g.src_name(ctx.src);
                g.flag(&n, &format!("extra phase {}", ph));
            }
            Res::Ok
        }
        "AddTurn" => {
            for e in g.defined(p.or("Defined", "You"), ctx) {
                if e == Ent::P(0) {
                    g.extra_turns += g.amount(p.or("NumTurns", "1"), ctx);
                }
            }
            Res::Ok
        }
        "Repeat" => repeat(g, p, ctx),
        "RepeatEach" => repeat_each(g, p, ctx),
        "DelayedTrigger" => delayed(g, p, ctx),
        "ImmediateTrigger" => immediate(g, p, ctx),
        "Attach" => attach(g, p, ctx),
        "SetState" => {
            for e in objs_of(g, p, ctx, "Defined", "Self") {
                if let Ent::O(o) = e {
                    if g.objs[o].cd.faces.len() > 1 {
                        let f = 1 - g.objs[o].face;
                        g.objs[o].face = f;
                        let nd = face_def(&g.objs[o].cd, f);
                        g.objs[o].cd = nd;
                        let mut t = Trig::new("Transformed");
                        t.card = Some(o);
                        g.fire(t);
                    }
                }
            }
            g.bump();
            Res::Ok
        }
        "Seek" => {
            let me = ctx.me;
            let spec = p.or("Type", "Card").to_string();
            let mut pool = Vec::new();
            for o in g.players[me].library.clone() {
                let b = g.base_cached(o);
                if g.match_with(Ent::O(o), &spec, ctx, Some(&b)) {
                    pool.push(o);
                }
            }
            let n = g.amount(p.or("Num", "1"), ctx).max(0) as usize;
            let k = pool.len().min(n);
            let pick = g.rng.sample(&pool, k);
            for o in pick {
                g.mv(o, Zone::Hand, Some(ctx));
            }
            Res::Ok
        }
        "Explore" => {
            let me = ctx.me;
            if let Some(&top) = g.players[me].library.first() {
                if g.base_cached(top).is(LAND) {
                    g.mv(top, Zone::Hand, Some(ctx));
                } else {
                    for e in objs_of(g, p, ctx, "Defined", "Self") {
                        if let Ent::O(o) = e {
                            g.add_counters(o, "P1P1", 1);
                        }
                    }
                }
            }
            Res::Ok
        }
        "Connive" => {
            let me = ctx.me;
            g.draw(me, 1);
            let hand = g.players[me].hand.clone();
            let pick = ai::choose_discard(g, &hand, 1);
            for o in pick {
                g.mv(o, Zone::Graveyard, Some(ctx));
                if !g.base_cached(o).is(LAND) {
                    for e in objs_of(g, p, ctx, "Defined", "Self") {
                        if let Ent::O(x) = e {
                            g.add_counters(x, "P1P1", 1);
                        }
                    }
                }
            }
            Res::Ok
        }
        "Discover" => discover(g, p, ctx),
        "Manifest" | "Cloak" => {
            let me = ctx.me;
            let n = g.amount(p.or("Amount", "1"), ctx);
            for _ in 0..n {
                let Some(&o) = g.players[me].library.first() else { return Some(Res::Ok) };
                g.objs[o].face_down = true;
                g.mv(o, Zone::Battlefield, Some(ctx));
            }
            Res::Ok
        }
        "Monarch" | "BecomeMonarch" => {
            g.monarch = true;
            Res::Ok
        }
        "MakeCard" => {
            if p.has("Name") {
                if let Some(cd) = card_def(p.s("Name")) {
                    let o = g.new_obj(cd, ctx.me, Zone::Hand, false);
                    g.players[ctx.me].hand.push(o);
                    g.bump();
                }
            }
            Res::Ok
        }
        "RollDice" => roll(g, p, ctx),
        "Unattach" => {
            for e in objs_of(g, p, ctx, "Defined", "Self") {
                if let Ent::O(o) = e {
                    g.objs[o].attached = None;
                }
            }
            g.bump();
            Res::Ok
        }
        "AddOrRemoveCounter" => {
            let kind = p.or("CounterType", "P1P1").to_string();
            for e in objs_of(g, p, ctx, "Defined", "Self") {
                if let Ent::O(o) = e {
                    let n = g.amount(p.or("CounterNum", "1"), ctx);
                    g.add_counters(o, &kind, n);
                }
            }
            Res::Ok
        }
        "EachDamage" => {
            let spec = p.or("ValidCards", "Creature.YouCtrl").to_string();
            let srcs = valid_bf(g, &spec, ctx);
            let dspec = if p.has("DefinedPlayers") { p.s("DefinedPlayers") } else if p.has("Defined") { p.s("Defined") } else { "Opponent" };
            let mut tgts = g.defined(dspec, ctx);
            if tgts.is_empty() {
                tgts = g.alive_opps().into_iter().take(1).map(Ent::P).collect();
            }
            for o in srcs {
                let n = if p.has("NumDmg") {
                    let mut c2 = ctx.clone();
                    c2.src = Some(o);
                    g.amount(p.s("NumDmg"), &c2)
                } else {
                    g.ch(o).power.unwrap_or(0)
                };
                if let Some(&t) = tgts.first() {
                    g.damage(o, t, n, false);
                }
            }
            Res::Ok
        }
        "Blight" => {
            let n = g.amount(p.or("Num", "1"), ctx);
            let mut mine = Vec::new();
            for o in g.bf() {
                if g.objs[o].controller == ctx.me && g.ch(o).is(CREATURE) {
                    mine.push(o);
                }
            }
            if !mine.is_empty() {
                let vals: Vec<f64> = mine.iter().map(|o| ai::value(g, *o)).collect();
                let i = argmin_first(&vals);
                g.add_counters(mine[i], "M1M1", n);
            }
            Res::Ok
        }
        "MultiplyCounter" => {
            let kind = p.or("CounterType", "P1P1").to_string();
            let m = g.amount(p.or("Multiplier", "2"), ctx);
            for e in objs_of(g, p, ctx, "Defined", "Self") {
                if let Ent::O(o) = e {
                    let cur = g.objs[o].counters.get(&kind).copied().unwrap_or(0);
                    if cur != 0 {
                        g.add_counters(o, &kind, cur * (m - 1));
                    }
                }
            }
            Res::Ok
        }
        "MoveCounter" => move_counter(g, p, ctx),
        "Earthbend" => {
            let mut lands = Vec::new();
            for o in g.bf() {
                if g.objs[o].controller == ctx.me {
                    let c = g.ch(o);
                    if c.is(LAND) && !c.is(CREATURE) {
                        lands.push(o);
                    }
                }
            }
            if let Some(&o) = lands.last() {
                let ts = g.next_ts();
                let mut e = Eff::pump(vec![o], 0, 0, vec!["Haste".into()], ts, ctx.src.unwrap_or(o), "perm");
                e.types = vec!["creature".into()];
                e.set_pt = Some((0, 0));
                g.effects.push(Rc::new(e));
                let n = g.amount(p.or("Num", "1"), ctx);
                g.add_counters(o, "P1P1", n);
            }
            Res::Ok
        }
        "Poison" => {
            let n = g.amount(p.or("Num", "1"), ctx);
            for pl in players_of(g, p, ctx, "Opponent") {
                if pl != 0 {
                    g.players[pl].poison += n;
                }
            }
            g.bump();
            Res::Ok
        }
        "TwoPiles" => two_piles(g, p, ctx),
        "ManifestDread" => {
            let me = ctx.me;
            let top: Vec<Oid> = g.players[me].library.iter().take(2).copied().collect();
            if top.is_empty() {
                return Some(Res::Ok);
            }
            let pw: Vec<f64> = top.iter().map(|o| g.base_cached(*o).power.unwrap_or(0) as f64).collect();
            let best = top[argmax_first(&pw)];
            for &o in &top {
                if o != best {
                    g.mv(o, Zone::Graveyard, Some(ctx));
                }
            }
            g.objs[best].face_down = true;
            g.mv(best, Zone::Battlefield, Some(ctx));
            Res::Ok
        }
        "Recruit" => {
            let q = P::from(&[("Valid", p.or("Valid", "Creature")), ("FoundDestination", "Hand"), ("RevealedDestination", "Library"), ("Amount", "1")]);
            dig_until(g, &q, ctx)
        }
        "FlipCoin" | "FlipACoin" => {
            let won = g.rng.random() < 0.5;
            let mut t = Trig::new("FlippedCoin");
            t.player = Some(Ent::P(ctx.me));
            t.won = Some(won);
            g.fire(t);
            let name = if won { p.s("WinSubAbility") } else { p.s("LoseSubAbility") };
            let body = ctx.svars.borrow().get(name).cloned();
            if let Some(b) = body.filter(|_| !name.is_empty()) {
                let ch = Rc::new(chain_of(rparams(&b), &ctx.svars));
                run_ability(g, &ch, ctx);
            }
            Res::Ok
        }
        "Mutate" => Res::Err("mutate".into()),
        "Incubate" => {
            let n = g.amount(p.or("Amount", "1"), ctx);
            let times = g.amount(p.or("Times", "1"), ctx);
            for _ in 0..times {
                for t in g.create_tokens("c_0_0_a_phyrexian", 1, ctx, false, false, None, None, None) {
                    g.add_counters(t, "P1P1", n);
                }
            }
            Res::Ok
        }
        "Endure" => {
            let n = g.amount(p.or("Num", "1"), ctx);
            let src = ctx.src.unwrap();
            if g.objs[src].zone == Zone::Battlefield && g.ch(src).is(CREATURE) {
                g.add_counters(src, "P1P1", n);
            } else {
                for t in g.create_tokens("w_x_x_spirit", 1, ctx, false, false, None, None, None) {
                    g.add_counters(t, "P1P1", n);
                }
            }
            Res::Ok
        }
        a if UNSUPPORTED_SIMPLE.contains(&a) => Res::Err(format!("ability {}", a)),
        _ => return None,
    })
}

pub fn argmin_first(v: &[f64]) -> usize {
    let mut b = 0;
    for i in 1..v.len() {
        if v[i] < v[b] {
            b = i;
        }
    }
    b
}
pub fn argmax_first(v: &[f64]) -> usize {
    let mut b = 0;
    for i in 1..v.len() {
        if v[i] > v[b] {
            b = i;
        }
    }
    b
}

fn valid_bf(g: &mut Game, spec: &str, ctx: &Ctx) -> Vec<Oid> {
    let mut out = Vec::new();
    for o in g.bf() {
        if g.match_(Ent::O(o), spec, ctx) {
            out.push(o);
        }
    }
    out
}

pub fn choose_targets(g: &mut Game, p: &P, ctx: &Ctx) -> Option<Vec<Ent>> {
    let vt = p.s("ValidTgts").to_string();
    let tz = p.or("TgtZone", "Battlefield").to_string();
    let mn = g.amount(p.or("TargetMin", "1"), ctx);
    let dflt = if p.has("TargetMin") { mn.to_string() } else { "1".to_string() };
    let mut mx = match p.get("TargetMax") {
        Some(v) => g.amount(v, ctx),
        None => g.amount(&dflt, ctx),
    };
    if p.is("TargetMin", "0") && !p.has("TargetMax") {
        mx = 1;
    }
    let alts: Vec<String> = vt.split(',').map(|a| a.trim().to_string()).collect();
    let head = |a: &str| a.split('.').next().unwrap_or("").to_string();
    let wants_players = alts.iter().any(|a| matches!(head(a).as_str(), "Player" | "Opponent" | "Any" | "You"));
    let mut cands: Vec<Ent> = Vec::new();
    if wants_players {
        for pl in 0..g.players.len() {
            if g.players[pl].lost {
                continue;
            }
            for a in &alts {
                if a == "Any" || g.match_(Ent::P(pl), a, ctx) {
                    cands.push(Ent::P(pl));
                    break;
                }
            }
        }
    }
    let obj_alts: Vec<String> = alts
        .iter()
        .filter(|a| !matches!(head(a).as_str(), "Player" | "Opponent" | "You"))
        .map(|a| if a == "Any" { "Creature,Planeswalker,Battle".to_string() } else { a.clone() })
        .collect();
    if !obj_alts.is_empty() {
        let spec = obj_alts.join(",");
        for o in g.objects(&zones_of(&tz), None) {
            if g.match_(Ent::O(o), &spec, ctx) {
                let c = g.ch(o);
                if kw_has(&c, "Shroud") || (g.objs[o].controller != ctx.me && kw_has(&c, "Hexproof")) {
                    continue;
                }
                cands.push(Ent::O(o));
            }
        }
    }
    if (cands.len() as i64) < mn {
        return None;
    }
    let hm = harmful(p);
    let chosen = match g.ai_override {
        1 => {
            let mut c = cands.clone();
            if hm {
                c.sort_by_key(|x| is_mine(g, *x));
            }
            let k = (mn.max(1) as usize).min(c.len());
            Some(c[..k].to_vec())
        }
        2 => {
            let f: Vec<Ent> = cands.iter().copied().filter(|t| !hm || !is_mine(g, *t)).collect();
            Some(if f.is_empty() { cands.clone() } else { f })
        }
        _ => ai::choose_targets(g, p, &cands, mn, mx, ctx, hm),
    };
    match chosen {
        Some(c) if c.len() as i64 >= mn => Some(c),
        _ => None,
    }
}

pub fn is_mine(g: &Game, e: Ent) -> bool {
    match e {
        Ent::P(p) => p == 0,
        Ent::O(o) => g.objs[o].controller == 0,
    }
}

pub fn remember(g: &mut Game, p: &P, ctx: &Ctx, objs: &[Ent]) {
    let Some(src) = ctx.src else { return };
    let t = |k: &str| p.is(k, "True");
    if t("RememberChanged")
        || t("RememberTargets")
        || t("RememberTokens")
        || t("RememberDiscarded")
        || t("RememberDestroyed")
        || t("RememberMilled")
        || t("RememberRevealed")
        || t("RememberChosen")
        || t("RememberFound")
    {
        g.objs[src].remembered.extend_from_slice(objs);
    }
    if t("Imprint") {
        g.objs[src].imprinted.extend_from_slice(objs);
    }
    if p.has("RememberObjects") {
        let d = g.defined(p.s("RememberObjects"), ctx);
        g.objs[src].remembered.extend(d);
    }
}

pub fn objs_of(g: &mut Game, p: &P, ctx: &Ctx, key: &str, default: &str) -> Vec<Ent> {
    if p.has("ValidTgts") {
        if let Some(t) = &ctx.targets {
            return t.clone();
        }
    }
    let d = if p.has(key) { p.s(key) } else { default };
    if d.is_empty() {
        vec![]
    } else {
        g.defined(d, ctx)
    }
}

pub fn players_of(g: &mut Game, p: &P, ctx: &Ctx, default: &str) -> Vec<Pid> {
    if p.has("ValidTgts") {
        if let Some(t) = &ctx.targets {
            let mut out: Vec<Pid> = t.iter().filter_map(|e| e.pl()).collect();
            if p.is("Defined", "TargetedController") {
                out.extend(t.iter().filter_map(|e| e.obj()).map(|o| g.objs[o].controller));
            }
            if !out.is_empty() {
                return out;
            }
        }
    }
    let d = if p.has("Defined") { p.s("Defined") } else { default };
    let v: Vec<Pid> = g.defined(d, ctx).into_iter().filter_map(|e| e.pl()).collect();
    if !v.is_empty() {
        v
    } else if p.has("Defined") {
        vec![]
    } else {
        vec![ctx.me]
    }
}

// ============================================================================ mana
/// Mana an ability makes, as allowed-colour strings ('R', 'WU', 'WUBRG', 'C').
pub fn produced_units(g: &mut Game, p: &P, ctx: &Ctx) -> Vec<String> {
    let prod_s = if p.has("Produced") { p.s("Produced") } else { "C" };
    let prod = prod_s.trim();
    let amt = g.amount(p.or("Amount", "1"), ctx);
    let rep = |u: &str, n: i64| -> Vec<String> { (0..n.max(0)).map(|_| u.to_string()).collect() };
    if p.api() == "ManaReflected" {
        return rep("WUBRG", amt.max(1));
    }
    let words: Vec<&str> = prod.split_whitespace().collect();
    if words.first() == Some(&"Combo") {
        let rest = &words[1..];
        let cols = if rest.first() == Some(&"ColorIdentity") {
            colors_wubrg(g.color_identity())
        } else if matches!(rest.first(), Some(&"Any") | Some(&"AnyDifferent")) {
            COLORS.to_string()
        } else {
            rest.iter().filter(|x| COLORS.contains(**x) && x.len() == 1 || **x == "C").map(|x| x.to_string()).collect::<String>()
        };
        if p.has("Amount") && prod.contains("Different") {
            return rep(&cols, amt);
        }
        return rep(if cols.is_empty() { "C" } else { &cols }, amt);
    }
    if prod == "Any" || prod == "AnyDifferent" || prod == "Special" {
        return rep("WUBRG", amt);
    }
    if prod == "Chosen" || prod == "ChosenColor" {
        let col = ctx.src.and_then(|s| g.objs[s].chosen_s("color")).filter(|c| !c.is_empty()).unwrap_or_else(|| "WUBRG".into());
        return rep(&col, amt);
    }
    let mut out = Vec::new();
    for w in &words {
        if (w.len() == 1 && COLORS.contains(*w)) || *w == "C" {
            out.push(w.to_string());
        } else if !w.is_empty() && w.bytes().all(|b| b.is_ascii_digit()) {
            for _ in 0..w.parse::<i64>().unwrap_or(0) {
                out.push("C".into());
            }
        }
    }
    if out.is_empty() {
        return rep("C", amt);
    }
    let mut r = Vec::new();
    for _ in 0..amt.max(0) {
        r.extend(out.iter().cloned());
    }
    r
}

fn mana(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let units = produced_units(g, p, ctx);
    let restrict = p.get("RestrictValid").filter(|s| !s.is_empty()).map(|s| s.to_string());
    for u in units {
        g.add_mana(&u, 1, restrict.clone(), ctx.src);
    }
    Res::Ok
}

// ============================================================================ zones
pub fn change_zone(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Vec<Oid> {
    let origin = p.s("Origin").to_string();
    let dest = p.s("Destination").to_string();
    let me = ctx.me;
    let o0 = origin.split(',').next().unwrap_or("");
    let hidden = p.is("Hidden", "True")
        || (matches!(o0, "Library" | "Hand" | "Sideboard") && !p.has("ValidTgts") && !(p.has("Defined") && o0 == "Hand"));
    let mut moved = Vec::new();
    let mut objs: Vec<Oid>;
    let in_origin = |g: &Game, o: Oid| origin.is_empty() || origin == "Any" || g.objs[o].zone.in_list(&origin);
    if p.has("Defined") && !p.has("ValidTgts") && !p.has("ChangeType") {
        objs = g.defined(p.s("Defined"), ctx).into_iter().filter_map(|e| e.obj()).collect();
        objs.retain(|o| in_origin(g, *o));
    } else if p.has("ValidTgts") {
        objs = ctx.targets.iter().flatten().filter_map(|e| e.obj()).collect();
        objs.retain(|o| in_origin(g, *o));
    } else if hidden || p.has("ChangeType") {
        let mut who: Vec<Pid> = g.defined(p.or("DefinedPlayer", "You"), ctx).into_iter().filter_map(|e| e.pl()).collect();
        if who.is_empty() {
            who = vec![me];
        }
        who.retain(|w| *w == 0);
        objs = Vec::new();
        for w in who {
            let mut pool = Vec::new();
            for z in origin.split(',') {
                if let Some(zz) = Zone::parse(z).filter(|z| matches!(z, Zone::Library | Zone::Hand | Zone::Graveyard | Zone::Exile)) {
                    pool.extend(g.players[w].zone(zz).iter().copied());
                }
            }
            let ct = if p.has("ChangeType") { p.s("ChangeType").to_string() } else { "Card".to_string() };
            let mut pool2 = Vec::new();
            for o in pool {
                let chx = if g.objs[o].zone != Zone::Battlefield { Some(g.base_cached(o)) } else { None };
                if g.match_rc(Ent::O(o), &ct, ctx, chx) {
                    pool2.push(o);
                }
            }
            let n = p.or("ChangeNum", "1");
            let k = if n == "All" || n == "Any" { pool2.len() as i64 } else { g.amount(n, ctx) };
            let k = k.min(pool2.len() as i64).max(0) as usize;
            let mandatory = p.is("Mandatory", "True") || origin != "Library";
            let purpose = if dest == "Battlefield" && ct.contains("Land") { "ramp".to_string() } else { dest.clone() };
            let pick = ai::choose_cards(g, &pool2, k, &purpose, Some(ctx), Some(p), if mandatory { k } else { 0 });
            objs.extend(pick);
            if origin.split(',').any(|z| z == "Library") {
                let mut t = Trig::new("SearchedLibrary");
                t.player = Some(Ent::P(w));
                g.fire(t);
            }
        }
    } else {
        objs = vec![];
    }
    let destz = Zone::parse(&dest);
    for o in objs {
        if g.objs[o].zone == Zone::Stack {
            g.remove_from_stack(o);
            g.objs[o].zone = Zone::Stack;
        }
        let pos = p.get("LibraryPosition").and_then(parse_int).unwrap_or(0);
        if dest == "Exile" && ctx.src.is_some() && p.or("ExiledWithSource", "True") != "False" {
            g.objs[o].exiled_with = ctx.src;
        }
        if dest == "Battlefield" {
            let new = g.move_obj(
                o,
                Zone::Battlefield,
                Some(ctx),
                MoveOpts {
                    tapped: p.is("Tapped", "True"),
                    attacking: p.is("Attacking", "True"),
                    gain_control: if p.has("GainControl") { Some(me) } else { None },
                    ..Default::default()
                },
            );
            if let Some(n) = new {
                if p.has("AtEOT") {
                    g.objs[n].temp = Some(p.s("AtEOT").to_lowercase());
                }
                if p.has("WithCountersType") {
                    let a = g.amount(p.or("WithCountersAmount", "1"), ctx);
                    g.add_counters(n, p.s("WithCountersType"), a);
                }
                if p.has("AttachedTo") {
                    if let Some(Ent::O(t)) = g.defined(p.s("AttachedTo"), ctx).first().copied() {
                        g.objs[n].attached = Some(t);
                    }
                }
                moved.push(n);
            }
        } else if let Some(dz) = destz {
            let new = g.move_obj(o, dz, Some(ctx), MoveOpts { position: pos, ..Default::default() });
            if let Some(n) = new {
                moved.push(n);
            }
        }
    }
    if hidden && origin.split(',').any(|z| z == "Library") && !p.is("Shuffle", "False") {
        let mut lib = std::mem::take(&mut g.players[me].library);
        g.rng.shuffle(&mut lib);
        g.players[me].library = lib;
    }
    let ents: Vec<Ent> = moved.iter().map(|o| Ent::O(*o)).collect();
    remember(g, p, ctx, &ents);
    if p.is("RememberChanged", "True") {
        if let Some(r) = &ctx.remembered {
            r.borrow_mut().extend(ents);
        }
    }
    moved
}

fn change_zone_all(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let origin = p.or("Origin", "Battlefield").to_string();
    let dest = p.or("Destination", "Graveyard").to_string();
    let ct = if p.has("ChangeType") { p.s("ChangeType").to_string() } else { "Card".to_string() };
    let mut objs = Vec::new();
    for o in g.objects(&zones_of(&origin), None) {
        let chx = if matches!(g.objs[o].zone, Zone::Battlefield | Zone::Stack) { None } else { Some(g.base_cached(o)) };
        if g.match_rc(Ent::O(o), &ct, ctx, chx) {
            objs.push(o);
        }
    }
    if p.has("Defined") {
        let who: Vec<Pid> = g.defined(p.s("Defined"), ctx).into_iter().filter_map(|e| e.pl()).collect();
        objs.retain(|o| who.contains(&g.objs[*o].owner) || who.contains(&g.objs[*o].controller));
    }
    let mut moved = Vec::new();
    if let Some(dz) = Zone::parse(&dest) {
        let pos: i64 = p.or("LibraryPosition", "0").parse().unwrap_or(0);
        for o in objs {
            if let Some(n) = g.move_obj(o, dz, Some(ctx), MoveOpts { tapped: p.is("Tapped", "True"), position: pos, ..Default::default() }) {
                moved.push(Ent::O(n));
            }
        }
    }
    if origin.starts_with("Library") || p.is("Shuffle", "True") {
        let me = ctx.me;
        let mut lib = std::mem::take(&mut g.players[me].library);
        g.rng.shuffle(&mut lib);
        g.players[me].library = lib;
    }
    remember(g, p, ctx, &moved);
    Res::Ok
}

fn draw(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let n = g.amount(p.or("NumCards", "1"), ctx);
    for pl in players_of(g, p, ctx, "You") {
        if pl == 0 {
            g.draw(pl, n);
        }
    }
    Res::Ok
}

fn mill(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let n = g.amount(p.or("NumCards", "1"), ctx);
    let mut out = Vec::new();
    let dest = Zone::parse(p.or("Destination", "Graveyard")).unwrap_or(Zone::Graveyard);
    for pl in players_of(g, p, ctx, "You") {
        if pl == 0 {
            for _ in 0..n {
                let Some(&o) = g.players[pl].library.first() else { break };
                g.mv(o, dest, Some(ctx));
                out.push(Ent::O(o));
            }
        } else {
            let m = g.players[pl].counters.entry("milled".into()).or_insert(0);
            *m += n;
            if *m >= g.opp_library {
                g.players[pl].lost = true;
                g.bump();
            }
        }
    }
    remember(g, p, ctx, &out);
    Res::Ok
}

fn discard(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let mode = p.or("Mode", "TgtChoose").to_string();
    let mut out = Vec::new();
    for pl in players_of(g, p, ctx, "You") {
        if pl != 0 {
            continue;
        }
        let cards: Vec<Oid> = if mode == "Hand" {
            g.players[pl].hand.clone()
        } else {
            let n = g.amount(p.or("NumCards", "1"), ctx).max(0) as usize;
            let valid = p.s("DiscardValid").to_string();
            let mut pool = Vec::new();
            for o in g.players[pl].hand.clone() {
                let b = g.base_cached(o);
                if valid.is_empty() || g.match_with(Ent::O(o), &valid, ctx, Some(&b)) {
                    pool.push(o);
                }
            }
            if mode == "Random" {
                g.rng.shuffle(&mut pool);
                pool.into_iter().take(n).collect()
            } else {
                ai::choose_discard(g, &pool, n)
            }
        };
        for o in cards {
            g.mv(o, Zone::Graveyard, Some(ctx));
            let mut t = Trig::new("Discarded");
            t.card = Some(o);
            g.fire(t);
            out.push(o);
            crate::keywords::on_discard(g, o);
        }
    }
    ctx.discarded = Some(out.clone());
    let ents: Vec<Ent> = out.iter().map(|o| Ent::O(*o)).collect();
    remember(g, p, ctx, &ents);
    Res::Ok
}

fn dig(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let me = ctx.me;
    let who: Vec<Pid> = g.defined(p.or("Defined", "You"), ctx).into_iter().filter_map(|e| e.pl()).collect();
    if who.first().map(|w| *w != 0).unwrap_or(me != 0) {
        return Res::Ok;
    }
    let n = g.amount(p.or("DigNum", "1"), ctx).max(0) as usize;
    let top: Vec<Oid> = g.players[me].library.iter().take(n).copied().collect();
    if top.is_empty() {
        return Res::Ok;
    }
    let cn = p.or("ChangeNum", "1").to_string();
    let valid = if p.has("ChangeValid") { p.s("ChangeValid").to_string() } else { "Card".to_string() };
    let mut pool = Vec::new();
    for &o in &top {
        let b = g.base_cached(o);
        if g.match_with(Ent::O(o), &valid, ctx, Some(&b)) {
            pool.push(o);
        }
    }
    let k = if cn == "All" || cn == "Any" { pool.len() } else { (g.amount(&cn, ctx).max(0) as usize).min(pool.len()) };
    let optional = p.is("Optional", "True") || cn == "Any";
    let dz = p.or("DestinationZone", "Hand").to_string();
    let chosen: Vec<Oid> = if cn == "All" || p.is("NoMove", "True") {
        if cn == "All" {
            pool.clone()
        } else {
            vec![]
        }
    } else {
        ai::choose_cards(g, &pool, k, &dz, Some(ctx), Some(p), if optional { 0 } else { k })
    };
    let rest: Vec<Oid> = top.iter().copied().filter(|o| !chosen.contains(o)).collect();
    let mut moved = Vec::new();
    let lp = p.or("LibraryPosition", "0");
    let lp = if lp.is_empty() { "0" } else { lp };
    let pos: i64 = parse_int(lp).unwrap_or(0);
    for &o in &chosen {
        if dz == "Library" {
            let lib = &mut g.players[me].library;
            if let Some(i) = lib.iter().position(|x| *x == o) {
                lib.remove(i);
            }
            if pos == 0 || pos == -1 {
                let at = if pos == 0 { 0 } else { lib.len() };
                lib.insert(at, o);
            } else {
                let at = (pos as usize).min(lib.len());
                lib.insert(at, o);
            }
            moved.push(Ent::O(o));
        } else if let Some(z) = Zone::parse(&dz) {
            if let Some(nw) = g.move_obj(o, z, Some(ctx), MoveOpts { tapped: p.is("Tapped", "True"), ..Default::default() }) {
                moved.push(Ent::O(nw));
            }
        }
    }
    let dz2 = p.or("DestinationZone2", "Library").to_string();
    let lp2 = p.or("LibraryPosition2", "-1");
    let pos2: i64 = if lp2.is_empty() { -1 } else { lp2.parse().unwrap_or(-1) };
    let mut rest = rest;
    if p.is("RestRandomOrder", "True") {
        g.rng.shuffle(&mut rest);
    }
    for o in rest {
        if dz2 == "Library" {
            let lib = &mut g.players[me].library;
            if let Some(i) = lib.iter().position(|x| *x == o) {
                lib.remove(i);
                if pos2 == -1 {
                    lib.push(o);
                } else {
                    lib.insert(0, o);
                }
            }
        } else if let Some(z) = Zone::parse(&dz2) {
            g.mv(o, z, Some(ctx));
        }
    }
    remember(g, p, ctx, &moved);
    g.bump();
    Res::Ok
}

fn dig_until(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let me = ctx.me;
    let valid = if p.has("Valid") { p.s("Valid").to_string() } else { "Card".to_string() };
    let need = g.amount(p.or("Amount", "1"), ctx);
    let mut found = Vec::new();
    let mut revealed = Vec::new();
    while !g.players[me].library.is_empty() && (found.len() as i64) < need {
        let o = g.players[me].library[0];
        let b = g.base_cached(o);
        if g.match_with(Ent::O(o), &valid, ctx, Some(&b)) {
            found.push(o);
        } else {
            revealed.push(o);
        }
        g.players[me].library.remove(0);
        g.objs[o].zone = Zone::Limbo;
    }
    let fd = p.or("FoundDestination", "Hand").to_string();
    let rd = p.or("RevealedDestination", "Graveyard").to_string();
    let mut moved = Vec::new();
    for o in found {
        g.objs[o].zone = Zone::Library;
        g.players[me].library.insert(0, o);
        let nw = if fd != "Library" {
            match Zone::parse(&fd) {
                Some(z) => g.move_obj(o, z, Some(ctx), MoveOpts { tapped: p.is("FoundTapped", "True"), ..Default::default() }),
                None => None,
            }
        } else {
            Some(o)
        };
        if let Some(n) = nw {
            moved.push(Ent::O(n));
        }
    }
    for o in revealed {
        g.objs[o].zone = Zone::Library;
        g.players[me].library.insert(0, o);
        if rd == "Library" {
            let lib = &mut g.players[me].library;
            if let Some(i) = lib.iter().position(|x| *x == o) {
                lib.remove(i);
            }
            lib.push(o);
        } else if let Some(z) = Zone::parse(&rd) {
            g.mv(o, z, Some(ctx));
        }
    }
    if p.is("Shuffle", "True") {
        let mut lib = std::mem::take(&mut g.players[me].library);
        g.rng.shuffle(&mut lib);
        g.players[me].library = lib;
    }
    remember(g, p, ctx, &moved);
    Res::Ok
}

fn scry(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let me = ctx.me;
    let spec = if p.has("ScryNum") { p.s("ScryNum") } else if p.has("Amount") { p.s("Amount") } else { "1" };
    let n = g.amount(spec, ctx).max(0) as usize;
    let top: Vec<Oid> = g.players[me].library.iter().take(n).copied().collect();
    let (keep, away) = ai::scry(g, &top);
    for o in &top {
        let lib = &mut g.players[me].library;
        if let Some(i) = lib.iter().position(|x| x == o) {
            lib.remove(i);
        }
    }
    for o in keep.iter().rev() {
        g.players[me].library.insert(0, *o);
    }
    let surveil = p.api() == "Surveil";
    for o in away {
        if surveil {
            g.objs[o].zone = Zone::Library;
            g.players[me].library.insert(0, o);
            g.mv(o, Zone::Graveyard, Some(ctx));
        } else {
            g.players[me].library.push(o);
        }
    }
    if surveil {
        let mut t = Trig::new("Surveil");
        t.player = Some(Ent::P(me));
        g.fire(t);
    }
    g.bump();
    Res::Ok
}

fn peek(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let me = ctx.me;
    let n = g.amount(p.or("PeekAmount", "1"), ctx).max(0) as usize;
    let top: Vec<Ent> = g.players[me].library.iter().take(n).map(|o| Ent::O(*o)).collect();
    if p.is("RememberRevealed", "True") || p.is("RememberPeeked", "True") {
        if let Some(s) = ctx.src {
            g.objs[s].remembered.extend(top);
        }
    }
    Res::Ok
}

// ============================================================================ tokens and counters
fn token(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Vec<Oid> {
    let mut owner: Vec<Pid> = g.defined(p.or("TokenOwner", "You"), ctx).into_iter().filter_map(|e| e.pl()).collect();
    if owner.is_empty() {
        owner = vec![ctx.me];
    }
    let mut made = Vec::new();
    for script in p.s("TokenScript").split(',') {
        let script = script.trim();
        if script.is_empty() {
            continue;
        }
        let n = g.amount(p.or("TokenAmount", "1"), ctx);
        let kws = if p.has("PumpKeywords") { Some(split_kw(p.s("PumpKeywords"))) } else { None };
        let counters = if p.has("WithCountersType") {
            Some((p.s("WithCountersType").to_string(), g.amount(p.or("WithCountersAmount", "1"), ctx)))
        } else {
            None
        };
        for &ow in &owner {
            if ow != 0 {
                continue;
            }
            let toks = g.create_tokens(
                script,
                n,
                ctx,
                p.is("TokenTapped", "True"),
                p.is("TokenAttacking", "True"),
                Some(ow),
                kws.clone(),
                counters.clone(),
            );
            for &t in &toks {
                if p.has("AtEOT") {
                    g.objs[t].temp = Some(p.s("AtEOT").to_lowercase());
                }
                if p.is("TokenAttacking", "True") {
                    g.objs[t].defending = ai::pick_defender(g, None);
                }
            }
            made.extend(toks);
        }
    }
    let ents: Vec<Ent> = made.iter().map(|o| Ent::O(*o)).collect();
    if let Some(s) = ctx.src {
        if p.is("RememberTokens", "True") {
            g.objs[s].remembered.extend(ents.iter().copied());
        }
        if p.is("ImprintTokens", "True") {
            g.objs[s].imprinted.extend(ents.iter().copied());
        }
    }
    let q = p.with(&[("RememberTokens", "False")]);
    remember(g, &q, ctx, &ents);
    made
}

fn amass(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let n = g.amount(p.or("Num", "1"), ctx);
    let mut army = Vec::new();
    for o in g.bf() {
        if g.objs[o].controller == ctx.me && g.ch(o).subtypes.contains("army") {
            army.push(o);
        }
    }
    if army.is_empty() {
        let kind = if p.has("Type") { p.s("Type").to_lowercase() } else { "zombie".into() };
        army = g.create_tokens(&format!("b_0_0_{}_army", kind), 1, ctx, false, false, None, None, None);
    }
    if let Some(&a) = army.first() {
        g.add_counters(a, "P1P1", n);
    }
    Res::Ok
}

fn put_counter(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let kind = p.or("CounterType", "P1P1").to_string();
    let n = g.amount(p.or("CounterNum", "1"), ctx);
    let etb = ctx.etb.clone();
    for e in objs_of(g, p, ctx, "Defined", "Self") {
        match e {
            Ent::P(pl) => {
                if kind == "POISON" && pl != 0 {
                    g.players[pl].poison += n;
                } else if pl == 0 {
                    if kind == "ENERGY" {
                        g.players[pl].energy += n;
                    }
                    *g.players[pl].counters.entry(kind.clone()).or_insert(0) += n;
                }
                g.bump();
            }
            Ent::O(o) => {
                if let Some(et) = &etb {
                    if p.is("ETB", "True") && Some(o) == ctx.src {
                        let v = g.replace_counter(o, &kind, n);
                        *et.borrow_mut().counters.entry(kind.clone()).or_insert(0) += v;
                        continue;
                    }
                }
                if g.objs[o].zone == Zone::Battlefield {
                    g.add_counters(o, &kind, n);
                }
            }
        }
    }
    Res::Ok
}

fn put_counter_all(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let kind = p.or("CounterType", "P1P1").to_string();
    let n = g.amount(p.or("CounterNum", "1"), ctx);
    let spec = p.or("ValidCards", "Card").to_string();
    for o in valid_bf(g, &spec, ctx) {
        g.add_counters(o, &kind, n);
    }
    Res::Ok
}

fn remove_counter(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let kind = p.or("CounterType", "P1P1").to_string();
    let n = p.or("CounterNum", "1").to_string();
    let objs: Vec<Ent> = if p.api() == "RemoveCounter" {
        objs_of(g, p, ctx, "Defined", "Self")
    } else {
        let spec = p.or("ValidCards", "Card").to_string();
        valid_bf(g, &spec, ctx).into_iter().map(Ent::O).collect()
    };
    for e in objs {
        if let Ent::O(o) = e {
            let cur = g.objs[o].counters.get(&kind).copied().unwrap_or(0);
            let k = if n == "All" { cur } else { g.amount(&n, ctx) };
            g.objs[o].counters.insert(kind.clone(), (cur - k).max(0));
        }
    }
    g.bump();
    Res::Ok
}

fn proliferate(g: &mut Game, ctx: &mut Ctx) -> Res {
    let me = ctx.me;
    for o in g.bf() {
        if g.objs[o].controller == me && !g.objs[o].counters.is_empty() {
            let keys: Vec<String> = g.objs[o].counters.keys().cloned().collect();
            for k in keys {
                if g.objs[o].counters.get(&k).copied().unwrap_or(0) > 0 && k != "M1M1" {
                    g.add_counters(o, &k, 1);
                }
            }
        }
    }
    for op in g.alive_opps() {
        if g.players[op].poison > 0 {
            g.players[op].poison += 1;
        }
    }
    if g.players[me].energy != 0 {
        g.players[me].energy += 1;
    }
    g.bump();
    Res::Ok
}

// ============================================================================ damage
fn deal_damage(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let n = g.amount(p.or("NumDmg", "0"), ctx);
    let srcs = if p.has("DamageSource") { g.defined(p.s("DamageSource"), ctx) } else { ctx.src.map(Ent::O).into_iter().collect() };
    let src = match srcs.first() {
        Some(Ent::O(o)) => *o,
        _ => match ctx.src {
            Some(s) => s,
            None => return Res::Ok,
        },
    };
    let tgts: Vec<Ent> = if p.has("ValidTgts") {
        ctx.targets.clone().unwrap_or_default()
    } else {
        g.defined(p.or("Defined", "TargetedPlayer"), ctx)
    };
    if p.has("DividedAsYouChoose") && !tgts.is_empty() {
        let per = n.div_euclid(tgts.len() as i64);
        for t in tgts {
            g.damage(src, t, per, false);
        }
        return Res::Ok;
    }
    for t in tgts {
        g.damage(src, t, n, false);
    }
    Res::Ok
}

fn damage_all(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let n = g.amount(p.or("NumDmg", "0"), ctx);
    let Some(src) = ctx.src else { return Res::Ok };
    if p.has("ValidCards") {
        let spec = p.s("ValidCards").to_string();
        for o in valid_bf(g, &spec, ctx) {
            g.damage(src, Ent::O(o), n, false);
        }
    }
    if p.has("ValidPlayers") {
        let spec = p.s("ValidPlayers").to_string();
        let mut pls = Vec::new();
        for pl in 0..g.players.len() {
            if !g.players[pl].lost && g.match_(Ent::P(pl), &spec, ctx) {
                pls.push(pl);
            }
        }
        for pl in pls {
            g.damage(src, Ent::P(pl), n, false);
        }
    }
    Res::Ok
}

// ============================================================================ pumps, animation, effects
pub fn until(p: &P, default: &'static str) -> &'static str {
    match p.s("Duration") {
        "Permanent" => "perm",
        "UntilEndOfCombat" => "combat",
        "UntilYourNextTurn" => "next",
        "UntilHostLeavesPlay" | "UntilLoseControlOfHost" => "leaves",
        "UntilUntaps" => "perm",
        "UntilHostLeavesPlayOrEOT" => "eot",
        _ => default,
    }
}

fn pump(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let objs: Vec<Oid> =
        objs_of(g, p, ctx, "Defined", "Self").into_iter().filter_map(|e| e.obj()).filter(|o| g.objs[*o].zone == Zone::Battlefield).collect();
    if objs.is_empty() {
        return Res::Ok;
    }
    let a = g.amount(p.or("NumAtt", "0"), ctx);
    let d = g.amount(p.or("NumDef", "0"), ctx);
    let kws = if p.has("KW") { split_kw(p.s("KW")) } else { vec![] };
    let ts = g.next_ts();
    let src = ctx.src.unwrap_or(objs[0]);
    g.effects.push(Rc::new(Eff::pump(objs, a, d, kws, ts, src, until(p, "eot"))));
    g.bump();
    Res::Ok
}

fn pump_all(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let spec = p.or("ValidCards", "Creature").to_string();
    let objs = valid_bf(g, &spec, ctx);
    if objs.is_empty() {
        return Res::Ok;
    }
    let a = g.amount(p.or("NumAtt", "0"), ctx);
    let d = g.amount(p.or("NumDef", "0"), ctx);
    let kws = if p.has("KW") { split_kw(p.s("KW")) } else { vec![] };
    let ts = g.next_ts();
    let src = ctx.src.unwrap_or(objs[0]);
    g.effects.push(Rc::new(Eff::pump(objs, a, d, kws, ts, src, until(p, "eot"))));
    g.bump();
    Res::Ok
}

fn types_list(s: &str) -> Vec<String> {
    s.split([',', '&']).map(|t| t.trim().to_lowercase()).filter(|t| !t.is_empty()).collect()
}

fn animate(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let objs: Vec<Oid> =
        objs_of(g, p, ctx, "Defined", "Self").into_iter().filter_map(|e| e.obj()).filter(|o| g.objs[*o].zone == Zone::Battlefield).collect();
    if objs.is_empty() {
        return Res::Ok;
    }
    let types = types_list(p.s("Types"));
    let set_pt = match (p.get("Power"), p.get("Toughness")) {
        (Some(a), Some(b)) => Some((g.amount(a, ctx), g.amount(b, ctx))),
        _ => None,
    };
    let kws = if p.has("Keywords") { split_kw(p.s("Keywords")) } else { vec![] };
    let ts = g.next_ts();
    let src = ctx.src.unwrap_or(objs[0]);
    let mut e = Eff::pump(objs, 0, 0, kws, ts, src, until(p, "eot"));
    e.types = types;
    e.set_pt = set_pt;
    if p.is("RemoveCardTypes", "True") {
        e.remove_types = vec!["artifact".into(), "enchantment".into(), "land".into(), "planeswalker".into()];
    }
    g.effects.push(Rc::new(e));
    g.bump();
    Res::Ok
}

fn animate_all(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let spec = p.or("ValidCards", "Card").to_string();
    let objs = valid_bf(g, &spec, ctx);
    if !objs.is_empty() {
        let types = types_list(p.s("Types"));
        let set_pt = if p.has("Power") && p.has("Toughness") {
            Some((g.amount(p.s("Power"), ctx), g.amount(p.s("Toughness"), ctx)))
        } else {
            None
        };
        let ts = g.next_ts();
        let kws = if p.has("Keywords") { split_kw(p.s("Keywords")) } else { vec![] };
        let src = ctx.src.unwrap_or(objs[0]);
        let mut e = Eff::pump(objs, 0, 0, kws, ts, src, until(p, "eot"));
        e.types = types;
        e.set_pt = set_pt;
        g.effects.push(Rc::new(e));
        g.bump();
    }
    Res::Ok
}

fn effect(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let Some(src) = ctx.src else { return Res::Ok };
    let sv: SVars = Rc::new(std::cell::RefCell::new(ctx.svars.borrow().clone()));
    let svm = sv.borrow().clone();
    let statics: Vec<Params> = p.s("StaticAbilities").split(',').filter_map(|n| svm.get(n.trim()).map(|t| rparams(t))).collect();
    let mut trigs = Vec::new();
    for n in p.s("Triggers").split(',') {
        let n = n.trim();
        if let Some(t) = svm.get(n) {
            let mut tp = params(t);
            tp.exec = Some(Rc::new(match tp.get("Execute").and_then(|x| svm.get(x)) {
                Some(b) => chain_of(rparams(b), &sv),
                None => vec![],
            }));
            tp.svars = Some(sv.clone());
            trigs.push(Rc::new(tp));
        }
    }
    let mut repls = Vec::new();
    for n in p.s("ReplacementEffects").split(',') {
        let n = n.trim();
        if let Some(t) = svm.get(n) {
            let mut rp = params(t);
            rp.exec = Some(Rc::new(match rp.get("ReplaceWith").and_then(|x| svm.get(x)) {
                Some(b) => chain_of(rparams(b), &sv),
                None => vec![],
            }));
            repls.push(Rc::new(rp));
        }
    }
    let rem = if p.has("RememberObjects") { g.defined(p.s("RememberObjects"), ctx) } else { vec![] };
    let ts = g.next_ts();
    let mut e = Eff::holder(src, ts, until(p, "eot"), sv);
    e.statics = statics;
    e.triggers = trigs;
    e.replacements = repls;
    e.remembered = Rc::new(std::cell::RefCell::new(rem));
    g.effects.push(Rc::new(e));
    g.bump();
    Res::Ok
}

fn sacrifice(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let valid = p.or("SacValid", "Self").to_string();
    let players: Vec<Pid> = g.defined(p.or("Defined", "You"), ctx).into_iter().filter_map(|e| e.pl()).collect();
    let mut out = Vec::new();
    if matches!(valid.as_str(), "Self" | "Card.Self" | "CARDNAME") {
        if let Some(s) = ctx.src {
            if g.objs[s].zone == Zone::Battlefield && g.objs[s].controller == 0 {
                out.push(s);
                g.sacrifice(s);
            }
        }
    } else {
        for pl in players {
            if pl != 0 {
                continue;
            }
            let n = g.amount(p.or("Amount", "1"), ctx).max(0) as usize;
            let mut pool = Vec::new();
            for o in g.bf() {
                if g.objs[o].controller == pl && g.match_(Ent::O(o), &valid, ctx) {
                    pool.push(o);
                }
            }
            for o in ai::choose_sacrifice(g, &pool, n, Some(ctx)) {
                out.push(o);
                g.sacrifice(o);
            }
        }
    }
    ctx.sacrificed = Some(out.clone());
    let ents: Vec<Ent> = out.iter().map(|o| Ent::O(*o)).collect();
    remember(g, p, ctx, &ents);
    Res::Ok
}

fn tap(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let t = p.api() == "Tap";
    if p.has("UntapType") || p.has("TapType") {
        let spec = if p.has("UntapType") { p.s("UntapType") } else { p.s("TapType") }.to_string();
        let n = g.amount(p.or("Amount", "1"), ctx).max(0) as usize;
        let mut pool = Vec::new();
        for o in g.bf() {
            if g.objs[o].controller == ctx.me && g.objs[o].tapped != t && g.match_(Ent::O(o), &spec, ctx) {
                pool.push(o);
            }
        }
        for o in pool.into_iter().take(n) {
            g.objs[o].tapped = t;
        }
        g.bump();
        return Res::Ok;
    }
    let etb = ctx.etb.clone();
    for e in objs_of(g, p, ctx, "Defined", "Self") {
        let Ent::O(o) = e else { continue };
        if let Some(et) = &etb {
            if p.is("ETB", "True") && Some(o) == ctx.src {
                et.borrow_mut().tapped = t;
                continue;
            }
        }
        if g.objs[o].zone == Zone::Battlefield {
            g.objs[o].tapped = t;
            if !t {
                let mut tr = Trig::new("Untaps");
                tr.card = Some(o);
                g.fire(tr);
            }
        }
    }
    g.bump();
    Res::Ok
}

// ============================================================================ choices
fn opts_of(names: &str, sv: &SVars) -> Vec<(String, Chain)> {
    let m = sv.borrow().clone();
    names
        .split(',')
        .map(|n| n.trim())
        .filter(|n| !n.is_empty())
        .filter_map(|n| m.get(n).map(|t| (n.to_string(), Rc::new(chain_of(rparams(t), sv)))))
        .collect()
}

fn charm(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let opts = opts_of(p.s("Choices"), &ctx.svars);
    let k = g.amount(p.or("CharmNum", "1"), ctx).max(0) as usize;
    let Some(src) = ctx.src else { return Res::Ok };
    let kws: Vec<Vec<String>> = g.base_cached(src).keywords.iter().map(|x| x.split(':').map(|s| s.to_string()).collect()).collect();
    let extra = kws.iter().find(|x| matches!(x[0].as_str(), "Spree" | "Escalate" | "Entwine" | "Tiered" | "Strive")).cloned();
    let picks: Vec<(String, Chain)> = if let Some(extra) = extra {
        let mut ranked = ai::choose_modes(g, &opts, opts.len(), ctx);
        if extra[0] == "Tiered" {
            ranked.truncate(1);
        }
        let mut picks: Vec<(String, Chain)> = Vec::new();
        for (n, ch) in ranked.iter() {
            let mc = ch[0].s("ModeCost").to_string();
            let mut add = if !mc.is_empty() {
                A::Cost::new(&mc).mana
            } else if extra.len() > 1 && !picks.is_empty() {
                A::Cost::new(&extra[1]).mana
            } else {
                vec![]
            };
            if extra[0] == "Entwine" && !picks.is_empty() && extra.len() > 1 {
                add = if picks.len() == 1 { A::Cost::new(&extra[1]).mana } else { vec![] };
            }
            if !picks.is_empty() && ai::value_of_chain(g, ch, ctx) <= 0.3 {
                continue;
            }
            if !add.is_empty() && !A::pay_mana(g, ctx.me, &add, Some(src)) {
                continue;
            }
            picks.push((n.clone(), ch.clone()));
        }
        if picks.is_empty() {
            ranked.into_iter().take(1).collect()
        } else {
            picks
        }
    } else {
        ai::choose_modes(g, &opts, k, ctx)
    };
    for (_, ch) in picks {
        let mut c2 = ctx.clone();
        c2.targets = None;
        run_ability(g, &ch, &mut c2);
    }
    Res::Ok
}

fn generic_choice(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let opts = opts_of(p.s("Choices"), &ctx.svars);
    if opts.is_empty() {
        return Res::Ok;
    }
    for (_, ch) in ai::choose_modes(g, &opts, 1, ctx) {
        let mut c2 = ctx.clone();
        c2.targets = None;
        run_ability(g, &ch, &mut c2);
    }
    Res::Ok
}

fn choose_card(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let zone = p.or("ChoiceZone", "Battlefield").to_string();
    let spec = p.or("Choices", "Card").to_string();
    let mut pool = Vec::new();
    for o in g.objects(&zones_of(&zone), None) {
        if g.match_(Ent::O(o), &spec, ctx) {
            pool.push(o);
        }
    }
    let n = g.amount(p.or("Amount", "1"), ctx).max(0) as usize;
    let pick = ai::choose_cards(g, &pool, n.min(pool.len()), "choose", Some(ctx), Some(p), 0);
    if let Some(s) = ctx.src {
        if let Some(&c) = pick.first() {
            g.objs[s].chosen.insert("card", CV::O(c));
        }
        if p.is("RememberChosen", "True") {
            g.objs[s].remembered.extend(pick.iter().map(|o| Ent::O(*o)));
        }
    }
    Res::Ok
}

fn store_svar(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let name = p.s("SVar").to_string();
    if name.is_empty() {
        return Res::Ok;
    }
    let t = p.or("Type", "Number");
    let expr = p.or("Expression", "0").to_string();
    let v = if t == "Count" {
        g.count(&format!("Count${}", expr), ctx, 0)
    } else if t == "CountSVar" || t == "Calculate" {
        g.amount(expr.split('/').next().unwrap_or(""), ctx)
    } else {
        g.amount(&expr, ctx)
    };
    ctx.svars.borrow_mut().insert(name.clone(), format!("Number${}", v));
    if let Some(s) = ctx.src {
        let b = g.base_cached(s);
        b.svars.borrow_mut().insert(name, format!("Number${}", v));
    }
    Res::Ok
}

// ============================================================================ copies, casting, turns
pub fn copy_permanent(g: &mut Game, p: &P, ctx: &mut Ctx) -> Vec<Oid> {
    let objs: Vec<Oid> = if p.has("ValidTgts") {
        ctx.targets.iter().flatten().filter_map(|e| e.obj()).collect()
    } else if p.has("Defined") {
        g.defined(p.s("Defined"), ctx).into_iter().filter_map(|e| e.obj()).collect()
    } else if p.has("Choices") {
        let spec = p.s("Choices").to_string();
        let pool = valid_bf(g, &spec, ctx);
        ai::choose_cards(g, &pool, 1, "copy", Some(ctx), Some(p), 0)
    } else {
        vec![]
    };
    let n = g.amount(p.or("NumCopies", "1"), ctx);
    if g.battlefield.len() > 300 {
        return vec![];
    }
    let mut made = Vec::new();
    for o in objs {
        let base = g.objs[o].copy_of.clone().unwrap_or_else(|| g.objs[o].cd.clone());
        let cnt = g.replace_tokens(n, ctx.me, &base);
        for _ in 0..cnt {
            let t = g.new_obj(base.clone(), ctx.me, Zone::None, true);
            if p.is("NonLegendary", "True") || p.has("AddTypes") || p.has("SetPower") {
                let ts = g.next_ts();
                let mut e = Eff::pump(vec![t], 0, 0, vec![], ts, t, "perm");
                e.types = p.s("AddTypes").split(" & ").filter(|x| !x.is_empty()).map(|x| x.to_lowercase()).collect();
                if p.has("SetPower") {
                    let a = g.amount(p.s("SetPower"), ctx);
                    let b = g.amount(p.or("SetToughness", p.s("SetPower")), ctx);
                    e.set_pt = Some((a, b));
                }
                g.effects.push(Rc::new(e));
            }
            if p.is("NonLegendary", "True") {
                g.objs[t].chosen.insert("nonlegendary", CV::B(true));
            }
            g.move_obj(
                t,
                Zone::Battlefield,
                Some(ctx),
                MoveOpts { tapped: p.is("TokenTapped", "True"), attacking: p.is("TokenAttacking", "True"), ..Default::default() },
            );
            if p.has("PumpKeywords") {
                let ts = g.next_ts();
                let u = if p.has("PumpDuration") { until(p, "perm") } else { "perm" };
                g.effects.push(Rc::new(Eff::pump(vec![t], 0, 0, split_kw(p.s("PumpKeywords")), ts, t, u)));
            }
            if p.has("AddKeywords") {
                let ts = g.next_ts();
                g.effects.push(Rc::new(Eff::pump(vec![t], 0, 0, split_kw(p.s("AddKeywords")), ts, t, "perm")));
            }
            if p.has("AtEOT") {
                g.objs[t].temp = Some(p.s("AtEOT").to_lowercase());
            }
            if p.is("TokenAttacking", "True") {
                g.objs[t].defending = ai::pick_defender(g, None);
            }
            made.push(t);
            let mut tr = Trig::new("TokenCreated");
            tr.card = Some(t);
            g.fire(tr);
        }
    }
    if p.is("RememberCopied", "True") || p.is("RememberTokens", "True") {
        if let Some(s) = ctx.src {
            g.objs[s].remembered.extend(made.iter().map(|o| Ent::O(*o)));
        }
    }
    made
}

fn clone(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let mut target: Vec<Oid> = g.defined(p.or("Defined", "Self"), ctx).into_iter().filter_map(|e| e.obj()).collect();
    if target.is_empty() {
        target = ctx.src.into_iter().collect();
    }
    let pick: Vec<Oid> = if p.has("Choices") {
        let spec = p.s("Choices").to_string();
        let pool: Vec<Oid> = valid_bf(g, &spec, ctx).into_iter().filter(|o| Some(*o) != ctx.src).collect();
        ai::choose_cards(g, &pool, 1, "copy", Some(ctx), Some(p), 0)
    } else {
        ctx.targets.iter().flatten().filter_map(|e| e.obj()).collect()
    };
    let Some(&pk) = pick.first() else { return Res::Ok };
    for t in target {
        let cp = g.objs[pk].copy_of.clone().unwrap_or_else(|| g.objs[pk].cd.clone());
        g.objs[t].copy_of = Some(cp);
        if p.has("AddTypes") {
            let ts = g.next_ts();
            let mut e = Eff::pump(vec![t], 0, 0, vec![], ts, t, "perm");
            e.types = p.s("AddTypes").split(" & ").map(|x| x.to_lowercase()).collect();
            g.effects.push(Rc::new(e));
        }
    }
    g.bump();
    Res::Ok
}

fn play(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let cands: Vec<Oid> = if p.has("Defined") {
        g.defined(p.s("Defined"), ctx).into_iter().filter_map(|e| e.obj()).collect()
    } else {
        let zone = p.or("ValidZone", "Hand").to_string();
        let spec = p.or("Valid", "Card").to_string();
        let mut v = Vec::new();
        for o in g.objects(&zones_of(&zone), Some(ctx.me)) {
            let b = g.base_cached(o);
            if g.match_with(Ent::O(o), &spec, ctx, Some(&b)) {
                v.push(o);
            }
        }
        v
    };
    let amt = if p.get("Amount") != Some("All") { g.amount(p.or("Amount", "1"), ctx) } else { cands.len() as i64 };
    let free = p.is("WithoutManaCost", "True");
    let mut done = 0;
    for o in ai::order_play(g, &cands) {
        if done >= amt {
            break;
        }
        if g.base_cached(o).is(LAND) {
            A::play_land(g, o, true);
            done += 1;
            continue;
        }
        if p.is("Optional", "True") && !ai::want_free_cast(g, o) {
            continue;
        }
        if A::cast(g, o, None, free, None, None, true) {
            done += 1;
        }
    }
    Res::Ok
}

fn repeat(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let name = p.s("RepeatSubAbility").to_string();
    let body = ctx.svars.borrow().get(&name).cloned();
    let Some(body) = body.filter(|_| !name.is_empty()) else { return Res::Ok };
    let ch = Rc::new(chain_of(rparams(&body), &ctx.svars));
    if p.is("RepeatOptional", "True") {
        let mut n = 0;
        while n < 200 && ai::want_repeat(g) && !g.won {
            let mut c2 = ctx.clone();
            c2.targets = None;
            run_ability(g, &ch, &mut c2);
            n += 1;
            g.sba();
            if g.players[ctx.me].lost {
                break;
            }
        }
    } else {
        let k = g.amount(p.or("RepeatCount", "1"), ctx);
        for _ in 0..k.clamp(0, 500) {
            let mut c2 = ctx.clone();
            c2.targets = None;
            run_ability(g, &ch, &mut c2);
        }
    }
    Res::Ok
}

fn repeat_each(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let name = p.s("RepeatSubAbility").to_string();
    let body = ctx.svars.borrow().get(&name).cloned();
    let Some(body) = body.filter(|_| !name.is_empty()) else { return Res::Ok };
    let ch = Rc::new(chain_of(rparams(&body), &ctx.svars));
    let items: Vec<Ent> = if p.has("RepeatPlayers") {
        let rp = p.s("RepeatPlayers");
        if rp == "Opponent" || rp == "Player.Opponent" {
            g.alive_opps().into_iter().map(Ent::P).collect()
        } else if rp == "Player" {
            (0..g.players.len()).filter(|x| !g.players[*x].lost).map(Ent::P).collect()
        } else {
            g.defined(rp, ctx).into_iter().filter(|e| matches!(e, Ent::P(_))).collect()
        }
    } else if p.has("RepeatCards") {
        let zone = p.or("RepeatZone", "Battlefield").to_string();
        let spec = p.s("RepeatCards").to_string();
        let mut v = Vec::new();
        for o in g.objects(&zones_of(&zone), None) {
            if g.match_(Ent::O(o), &spec, ctx) {
                v.push(Ent::O(o));
            }
        }
        v
    } else if p.has("DefinedCards") {
        g.defined(p.s("DefinedCards"), ctx)
    } else {
        vec![]
    };
    let Some(src) = ctx.src else { return Res::Ok };
    for it in items.into_iter().take(200) {
        let old = std::mem::replace(&mut g.objs[src].remembered, vec![it]);
        let mut c2 = ctx.clone();
        c2.targets = None;
        c2.remembered = None;
        run_ability(g, &ch, &mut c2);
        g.objs[src].remembered = old;
    }
    Res::Ok
}

fn delayed(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let ex = p.s("Execute").to_string();
    let body = ctx.svars.borrow().get(&ex).cloned();
    let Some(body) = body.filter(|_| !ex.is_empty()) else { return Res::Ok };
    let Some(src) = ctx.src else { return Res::Ok };
    let t = Rc::new(P::new(p.kv.iter().filter(|(k, _)| !k.starts_with('_')).cloned().collect()));
    let chain = Rc::new(chain_of(rparams(&body), &ctx.svars));
    let rem = if p.has("RememberObjects") { g.defined(p.s("RememberObjects"), ctx) } else { g.objs[src].remembered.clone() };
    g.delayed.push(Delayed {
        t,
        src,
        me: ctx.me,
        svars: ctx.svars.clone(),
        chain,
        remembered: Some(Rc::new(std::cell::RefCell::new(rem))),
        persist: false,
    });
    Res::Ok
}

fn immediate(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    if p.has("Cost") && p.is("_kind", "AB") && !A::try_pay_unless(g, p.s("Cost"), ctx, true) {
        return Res::Ok;
    }
    let ex = p.s("Execute").to_string();
    let body = ctx.svars.borrow().get(&ex).cloned();
    if let (Some(b), Some(src)) = (body.filter(|_| !ex.is_empty()), ctx.src) {
        let chain = Rc::new(chain_of(rparams(&b), &ctx.svars));
        g.pending.push_back(Item {
            chain,
            src,
            me: ctx.me,
            svars: ctx.svars.clone(),
            trig: ctx.trig.clone().unwrap_or_default(),
            t: None,
            remembered: ctx.remembered.clone(),
            targets: None,
            x: 0,
            sac_cost: None,
            discarded: None,
            exiled_cost: None,
            tapped_cost: None,
            py: None,
        });
    }
    Res::Ok
}

fn attach(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let what: Vec<Ent> = if p.has("Object") { g.defined(p.s("Object"), ctx) } else { ctx.src.map(Ent::O).into_iter().collect() };
    let to: Vec<Oid> = match &ctx.targets {
        Some(t) if !t.is_empty() => t.iter().filter_map(|e| e.obj()).collect(),
        _ => g.defined(p.or("Defined", "Targeted"), ctx).into_iter().filter_map(|e| e.obj()).collect(),
    };
    if to.is_empty() || what.is_empty() {
        return Res::Ok;
    }
    for w in what {
        if let Ent::O(w) = w {
            if g.objs[w].zone == Zone::Battlefield {
                g.objs[w].attached = Some(to[0]);
            }
        }
    }
    g.bump();
    Res::Ok
}

fn discover(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let me = ctx.me;
    let n = g.amount(p.or("Num", "0"), ctx);
    let mut exiled = Vec::new();
    while !g.players[me].library.is_empty() {
        let o = g.players[me].library.remove(0);
        g.objs[o].zone = Zone::Exile;
        g.players[me].exile.push(o);
        let c = g.base_cached(o);
        if !c.is(LAND) && c.cmc <= n {
            if !A::cast(g, o, None, true, None, None, true) {
                g.mv(o, Zone::Hand, Some(ctx));
            }
            break;
        }
        exiled.push(o);
    }
    for o in exiled {
        let ex = &mut g.players[me].exile;
        if let Some(i) = ex.iter().position(|x| *x == o) {
            ex.remove(i);
        }
        g.objs[o].zone = Zone::Library;
        g.players[me].library.push(o);
    }
    g.bump();
    Res::Ok
}

fn roll(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let sides: i64 = p.or("Sides", "20").parse().unwrap_or(20);
    let r = g.rng.randint(1, sides);
    let mut t = Trig::new("RolledDie");
    t.player = Some(Ent::P(ctx.me));
    t.result = Some(r);
    g.fire(t);
    let mut m = ctx.svars.borrow().clone();
    m.insert("Result".into(), format!("Number${}", r));
    ctx.svars = Rc::new(std::cell::RefCell::new(m));
    for spec in p.s("ResultSubAbilities").split(',') {
        if let Some((rng_, name)) = spec.split_once(':') {
            let (lo, hi) = match rng_.split_once('-') {
                Some((a, b)) => (a, if b.is_empty() { a } else { b }),
                None => (rng_, rng_),
            };
            let (Ok(lo), Ok(hi)) = (lo.parse::<i64>(), hi.parse::<i64>()) else { continue };
            let body = ctx.svars.borrow().get(name).cloned();
            if lo <= r && r <= hi {
                if let Some(b) = body {
                    let ch = Rc::new(chain_of(rparams(&b), &ctx.svars));
                    run_ability(g, &ch, ctx);
                }
            }
        }
    }
    Res::Ok
}

fn move_counter(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let src = g.defined(p.or("Source", "Self"), ctx).first().copied();
    let dst: Vec<Oid> = match &ctx.targets {
        Some(t) if !t.is_empty() => t.iter().filter_map(|e| e.obj()).collect(),
        _ => g.defined(p.or("Defined", "Targeted"), ctx).into_iter().filter_map(|e| e.obj()).collect(),
    };
    let Some(Ent::O(src)) = src else { return Res::Ok };
    if dst.is_empty() {
        return Res::Ok;
    }
    let ct = p.or("CounterType", "All");
    let kinds: Vec<String> = if ct == "All" || ct == "Any" { g.objs[src].counters.keys().cloned().collect() } else { vec![ct.to_string()] };
    for k in kinds {
        let cur = g.objs[src].counters.get(&k).copied().unwrap_or(0);
        let n = if p.or("CounterNum", "1") == "All" { cur } else { cur.min(g.amount(p.or("CounterNum", "1"), ctx)) };
        if n > 0 {
            *g.objs[src].counters.entry(k.clone()).or_insert(0) -= n;
            g.add_counters(dst[0], &k, n);
        }
    }
    Res::Ok
}

fn two_piles(g: &mut Game, p: &Params, ctx: &mut Ctx) -> Res {
    let cards: Vec<Oid> = g.defined(p.or("DefinedCards", "Remembered"), ctx).into_iter().filter_map(|e| e.obj()).collect();
    if cards.is_empty() {
        return Res::Ok;
    }
    let vals: Vec<f64> = cards.iter().map(|o| -ai::value(g, *o)).collect();
    let mut idx: Vec<usize> = (0..cards.len()).collect();
    idx.sort_by(|a, b| vals[*a].partial_cmp(&vals[*b]).unwrap_or(std::cmp::Ordering::Equal));
    let ranked: Vec<Oid> = idx.iter().map(|i| cards[*i]).collect();
    let k = 1.max(ranked.len().div_ceil(2));
    let chosen: Vec<Oid> = ranked[..k].to_vec();
    let rest: Vec<Oid> = cards.iter().copied().filter(|o| !chosen.contains(o)).collect();
    let Some(src) = ctx.src else { return Res::Ok };
    for (name, pile) in [(p.s("ChosenPile"), chosen), (p.s("UnchosenPile"), rest)] {
        let body = ctx.svars.borrow().get(name).cloned();
        if let Some(b) = body.filter(|_| !name.is_empty()) {
            let old = std::mem::replace(&mut g.objs[src].remembered, pile.iter().map(|o| Ent::O(*o)).collect());
            let ch = Rc::new(chain_of(rparams(&b), &ctx.svars));
            let mut c2 = ctx.clone();
            c2.targets = None;
            c2.remembered = None;
            run_ability(g, &ch, &mut c2);
            g.objs[src].remembered = old;
        }
    }
    Res::Ok
}
