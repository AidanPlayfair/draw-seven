//! Play goldfish games with the rules engine and summarise them (port of goldfish/rules/run.py).

use crate::ai::{self, Ai};
use crate::core::*;
use crate::data::*;
use crate::turn::take_turn;
use indexmap::IndexMap;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap};
use std::rc::Rc;

#[derive(Deserialize, Default)]
#[serde(default)]
pub struct Config {
    pub deck: Vec<String>,
    pub commanders: Vec<String>,
    pub games: Option<usize>,
    pub turns: Option<i64>,
    pub seed: Option<u64>,
    pub opponents: Option<usize>,
    pub life: Option<i64>,
    pub on_play: Option<bool>,
    pub draw_first: Option<bool>,
    pub combos: Vec<Value>,
    pub cards: HashMap<String, CardInfo>,
    pub search: Option<bool>,
    pub disruption: Option<f64>,
    pub priors: HashMap<String, f64>,
    pub game_seconds: Option<f64>,
    pub time_limit: Option<f64>,
    pub logs: Option<usize>,
    pub opp_library: Option<i64>,
    pub per_game: Option<bool>,
}

fn parse_combos(v: &[Value]) -> Vec<Vec<Vec<String>>> {
    let mut out = Vec::new();
    for c in v {
        let Some(slots) = c.as_array() else { continue };
        let mut cb = Vec::new();
        for sl in slots {
            match sl {
                Value::String(s) => cb.push(vec![s.clone()]),
                Value::Array(a) => cb.push(a.iter().filter_map(|x| x.as_str().map(|s| s.to_string())).collect()),
                _ => {}
            }
        }
        out.push(cb);
    }
    out
}

fn mulligan(g: &mut Game, commander: bool) -> usize {
    let mut mulls = 0;
    loop {
        let hand = std::mem::take(&mut g.players[0].hand);
        for o in hand {
            g.objs[o].zone = Zone::Library;
            g.players[0].library.push(o);
        }
        let mut lib = std::mem::take(&mut g.players[0].library);
        g.rng.shuffle(&mut lib);
        g.players[0].library = lib;
        for _ in 0..7 {
            if g.players[0].library.is_empty() {
                break;
            }
            let o = g.players[0].library.remove(0);
            g.objs[o].zone = Zone::Hand;
            g.players[0].hand.push(o);
        }
        let free = if commander { 1 } else { 0 };
        let bottom_n = mulls.max(free) - free;
        let hand = g.players[0].hand.clone();
        if ai::keep(g, &hand, bottom_n) || mulls >= 3 {
            for o in ai::bottom(g, &hand, bottom_n) {
                let h = &mut g.players[0].hand;
                if let Some(i) = h.iter().position(|x| *x == o) {
                    h.remove(i);
                }
                g.objs[o].zone = Zone::Library;
                g.players[0].library.push(o);
            }
            return mulls;
        }
        mulls += 1;
    }
}

fn leylines(g: &mut Game) {
    for o in g.players[0].hand.clone() {
        let c = g.base_cached(o);
        let Some(k) = c.keywords.iter().find(|k| k.starts_with("MayEffectFromOpeningHand")) else { continue };
        let sv = k.split_once(':').map(|x| x.1.to_string()).unwrap_or_default();
        if let Some(body) = c.sv(&sv) {
            let ch = Rc::new(chain_of(rparams(&body), &c.svars));
            let mut ctx = Ctx::new(Some(o), 0, c.svars.clone());
            g.run_chain(&ch, &mut ctx);
        } else if g.objs[o].name().contains("Leyline") {
            g.mv(o, Zone::Battlefield, None);
        }
    }
}

fn progress(g: &Game) -> f64 {
    if g.won {
        return 1.0;
    }
    let mut tot = 0.0;
    let n = g.players.len() - 1;
    for p in g.opps() {
        let pl = &g.players[p];
        if pl.lost {
            tot += 1.0;
            continue;
        }
        let a = 1.0 - pl.life.max(0) as f64 / pl.start_life as f64;
        let b = pl.poison as f64 / 10.0;
        let c = pl.cmd_damage.values().copied().max().unwrap_or(0) as f64 / 21.0;
        tot += a.max(b).max(c).min(1.0);
    }
    tot / n.max(1) as f64
}

pub struct GameOut {
    pub won: bool,
    pub lost: bool,
    pub win_turn: Option<i64>,
    pub win_why: String,
    pub dmg: Vec<f64>,
    pub prog: Vec<f64>,
    pub unsupported: IndexMap<String, BTreeSet<String>>,
    pub log: Vec<String>,
}

#[allow(clippy::too_many_arguments)]
pub fn play_game(cfg: &Config, combos: &[Vec<Vec<String>>], seed: u64, log: bool) -> GameOut {
    let turns = cfg.turns.unwrap_or(8);
    let ai = Rc::new(Ai::new(combos.to_vec(), cfg.search.unwrap_or(true), cfg.priors.clone()));
    let mut g = Game::new(
        &cfg.deck,
        &cfg.commanders,
        cfg.opponents.unwrap_or(3),
        cfg.life.unwrap_or(40),
        seed,
        ai,
        cfg.on_play.unwrap_or(true),
        cfg.draw_first.unwrap_or(false),
        turns,
        &cfg.cards,
    );
    g.opp_library = cfg.opp_library.unwrap_or(if cfg.commanders.is_empty() { 53 } else { 92 });
    g.disruption = cfg.disruption.unwrap_or(0.0);
    g.deadline = cfg.game_seconds.filter(|s| *s > 0.0).map(|s| now_secs() + s);
    g.logging = log;
    mulligan(&mut g, !cfg.commanders.is_empty());
    leylines(&mut g);
    let (mut dmg, mut prog): (Vec<f64>, Vec<f64>) = (vec![], vec![]);
    let mut t = 0;
    while t < turns && !g.won && !g.lost {
        if let Some(dl) = g.deadline {
            if now_secs() > dl {
                g.flag("(game)", "stopped: took too long");
                break;
            }
        }
        take_turn(&mut g);
        t = g.turn;
        while g.extra_turns != 0 && !g.won && !g.lost && g.turn < turns {
            g.extra_turns -= 1;
            dmg.push(g.total_damage as f64);
            prog.push(progress(&g));
            take_turn(&mut g);
        }
        dmg.push(g.total_damage as f64);
        prog.push(progress(&g));
    }
    while (dmg.len() as i64) < turns {
        dmg.push(dmg.last().copied().unwrap_or(0.0));
        prog.push(if g.won { 1.0 } else { prog.last().copied().unwrap_or(0.0) });
    }
    dmg.truncate(turns as usize);
    prog.truncate(turns as usize);
    GameOut {
        won: g.won,
        lost: g.lost,
        win_turn: g.win_turn,
        win_why: g.win_why.clone(),
        dmg,
        prog,
        unsupported: g.unsupported.clone(),
        log: std::mem::take(&mut g.log),
    }
}

pub fn run_games(cfg: &Config) -> Value {
    let t0 = now_secs();
    DECK_DEFS.with(|m| m.borrow_mut().clear());
    let games = cfg.games.unwrap_or(100);
    let turns = cfg.turns.unwrap_or(8) as usize;
    let seed = cfg.seed.unwrap_or(1);
    let logs = cfg.logs.unwrap_or(0);
    let combos = parse_combos(&cfg.combos);
    let mut wins = vec![0.0; turns];
    let mut dmg = vec![0.0; turns];
    let mut prog = vec![0.0; turns];
    let mut how: IndexMap<String, usize> = IndexMap::new();
    let mut seen: IndexMap<String, BTreeSet<String>> = IndexMap::new();
    let mut n = 0usize;
    let mut losses = 0usize;
    let mut out_logs = Vec::new();
    let mut per_game = Vec::new();
    for i in 0..games {
        if let Some(tl) = cfg.time_limit {
            if tl > 0.0 && now_secs() - t0 > tl && i >= 10 {
                break;
            }
        }
        let gseed = seed.wrapping_mul(100003).wrapping_add(i as u64);
        let r = play_game(cfg, &combos, gseed, i < logs);
        n += 1;
        if r.won {
            if let Some(wt) = r.win_turn {
                if wt as usize <= turns && wt >= 1 {
                    for w in wins.iter_mut().skip(wt as usize - 1) {
                        *w += 1.0;
                    }
                    *how.entry(if r.win_why.is_empty() { "win".into() } else { r.win_why.clone() }).or_insert(0) += 1;
                }
            }
        }
        if r.lost {
            losses += 1;
        }
        for t in 0..turns {
            dmg[t] += r.dmg[t];
            prog[t] += r.prog[t];
        }
        for (k, v) in &r.unsupported {
            seen.entry(k.clone()).or_default().extend(v.iter().cloned());
        }
        if cfg.per_game.unwrap_or(false) {
            per_game.push(json!({"won": r.won, "win_turn": r.win_turn, "prog": r.prog}));
        }
        if i < logs {
            out_logs.push(r.log);
        }
    }
    let nn = n.max(1) as f64;
    let mut how_v: Vec<(String, usize)> = how.into_iter().collect();
    how_v.sort_by(|a, b| b.1.cmp(&a.1));
    let how_top: serde_json::Map<String, Value> = how_v.into_iter().take(8).map(|(k, v)| (k, json!(v))).collect();
    let uns: serde_json::Map<String, Value> = seen.into_iter().map(|(k, v)| (k, json!(v.into_iter().collect::<Vec<_>>()))).collect();
    let mut res = json!({
        "games": n,
        "turns": turns,
        "wins_by_turn": wins.iter().map(|w| w / nn).collect::<Vec<_>>(),
        "damage_by_turn": dmg.iter().map(|w| w / nn).collect::<Vec<_>>(),
        "progress_by_turn": prog.iter().map(|w| w / nn).collect::<Vec<_>>(),
        "how": how_top,
        "unsupported": uns,
        "losses": losses,
        "seconds": ((now_secs() - t0) * 100.0).round() / 100.0,
        "logs": out_logs,
        "engine": "rust",
    });
    if cfg.per_game.unwrap_or(false) {
        res["per_game"] = json!(per_game);
    }
    res
}
