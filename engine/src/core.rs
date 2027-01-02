//! Game state and the rules that aren't any one card's (port of goldfish/rules/core.py, first half):
//! objects, characteristics in layer order, conditions, filters, counts and defined objects.

use crate::ai::Ai;
use crate::data::*;
use crate::rng::PyRandom;
use indexmap::IndexMap;
use std::cell::RefCell;
use std::collections::{BTreeSet, HashMap, HashSet, VecDeque};
use std::rc::Rc;

pub type Oid = usize;
pub type Pid = usize;
pub type RcEnts = Rc<RefCell<Vec<Ent>>>;

#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash)]
pub enum Ent {
    O(Oid),
    P(Pid),
}
impl Ent {
    pub fn obj(&self) -> Option<Oid> {
        match self {
            Ent::O(o) => Some(*o),
            _ => None,
        }
    }
    pub fn pl(&self) -> Option<Pid> {
        match self {
            Ent::P(p) => Some(*p),
            _ => None,
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash)]
pub enum Zone {
    Library,
    Hand,
    Battlefield,
    Graveyard,
    Exile,
    Stack,
    Command,
    None,
    Limbo,
}
impl Zone {
    pub fn name(&self) -> &'static str {
        match self {
            Zone::Library => "Library",
            Zone::Hand => "Hand",
            Zone::Battlefield => "Battlefield",
            Zone::Graveyard => "Graveyard",
            Zone::Exile => "Exile",
            Zone::Stack => "Stack",
            Zone::Command => "Command",
            Zone::None => "None",
            Zone::Limbo => "Limbo",
        }
    }
    pub fn parse(s: &str) -> Option<Zone> {
        Some(match s {
            "Library" => Zone::Library,
            "Hand" => Zone::Hand,
            "Battlefield" => Zone::Battlefield,
            "Graveyard" => Zone::Graveyard,
            "Exile" => Zone::Exile,
            "Stack" => Zone::Stack,
            "Command" => Zone::Command,
            "None" => Zone::None,
            "Limbo" => Zone::Limbo,
            _ => return None,
        })
    }
    pub fn in_list(&self, list: &str) -> bool {
        list.split(',').any(|z| z == self.name())
    }
}

pub fn zones_of(list: &str) -> Vec<Zone> {
    list.split(',').filter_map(Zone::parse).collect()
}

// ============================================================================ players and objects
#[derive(Clone)]
pub struct Player {
    pub id: Pid,
    pub life: i64,
    pub start_life: i64,
    pub poison: i64,
    pub lost: bool,
    pub cmd_damage: IndexMap<Oid, i64>,
    pub library: Vec<Oid>,
    pub hand: Vec<Oid>,
    pub graveyard: Vec<Oid>,
    pub exile: Vec<Oid>,
    pub command: Vec<Oid>,
    pub drew_from_empty: bool,
    pub energy: i64,
    pub counters: IndexMap<String, i64>,
    pub life_gained_turn: i64,
    pub life_lost_turn: i64,
    pub damage_taken_turn: i64,
    pub drawn_turn: i64,
}
impl Player {
    pub fn me(&self) -> bool {
        self.id == 0
    }
    pub fn zone(&self, z: Zone) -> &Vec<Oid> {
        match z {
            Zone::Library => &self.library,
            Zone::Hand => &self.hand,
            Zone::Graveyard => &self.graveyard,
            Zone::Exile => &self.exile,
            Zone::Command => &self.command,
            _ => &self.command,
        }
    }
    pub fn zone_mut(&mut self, z: Zone) -> Option<&mut Vec<Oid>> {
        Some(match z {
            Zone::Library => &mut self.library,
            Zone::Hand => &mut self.hand,
            Zone::Graveyard => &mut self.graveyard,
            Zone::Exile => &mut self.exile,
            Zone::Command => &mut self.command,
            _ => return None,
        })
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum CV {
    I(i64),
    S(String),
    B(bool),
    O(Oid),
    P(Pid),
}

#[derive(Clone)]
pub struct Obj {
    pub id: Oid,
    pub cd: Rc<CardDef>,
    pub owner: Pid,
    pub controller: Pid,
    pub zone: Zone,
    pub tapped: bool,
    pub sick: bool,
    pub counters: IndexMap<String, i64>,
    pub damage: i64,
    pub ts: i64,
    pub attached: Option<Oid>,
    pub token: bool,
    pub copy_of: Option<Rc<CardDef>>,
    pub kicked: i64,
    pub xpaid: i64,
    pub cast_from: Option<Zone>,
    pub entered_turn: i64,
    pub remembered: Vec<Ent>,
    pub imprinted: Vec<Ent>,
    pub chosen: IndexMap<&'static str, CV>,
    pub exiled_with: Option<Oid>,
    pub commander: bool,
    pub attacking: bool,
    pub defending: Option<Pid>,
    pub lki: Option<Rc<Chars>>,
    pub cast_turn: i64,
    pub face: usize,
    pub deathtouched: bool,
    pub temp: Option<String>,
    pub was_cast: bool,
    pub cast_by_me: bool,
    pub paid_mana: i64,
    pub casts: i64,
    pub loyalty_used: bool,
    pub activations: FxMap<String, i64>,
    pub myriad: bool,
    pub warped: bool,
    pub escaped: bool,
    pub flashback: bool,
    pub dashed: bool,
    pub evoked: bool,
    pub face_down: bool,
    pub class_level: i64,
    pub died_at: i64,
    pub last_counters: IndexMap<String, i64>,
    /// printed characteristics for (card, copy, face-down) — Python's _basecache, kept on the object
    pub bc: Option<(usize, usize, bool, Rc<Chars>)>,
}
impl Obj {
    pub fn name(&self) -> &str {
        match &self.copy_of {
            Some(c) => &c.name,
            None => &self.cd.name,
        }
    }
    pub fn chosen_i(&self, k: &str) -> Option<i64> {
        match self.chosen.get(k) {
            Some(CV::I(v)) => Some(*v),
            Some(CV::B(b)) => Some(*b as i64),
            _ => None,
        }
    }
    pub fn chosen_true(&self, k: &str) -> bool {
        match self.chosen.get(k) {
            Some(CV::I(v)) => *v != 0,
            Some(CV::B(b)) => *b,
            Some(CV::S(s)) => !s.is_empty(),
            Some(_) => true,
            None => false,
        }
    }
    pub fn chosen_s(&self, k: &str) -> Option<String> {
        match self.chosen.get(k) {
            Some(CV::S(s)) => Some(s.clone()),
            _ => None,
        }
    }
}

// ============================================================================ characteristics
pub struct Chars {
    pub name: String,
    pub types: u32,
    pub subtypes: Rc<BTreeSet<String>>,
    pub supertypes: u32,
    pub colors: u8,
    pub power: Option<i64>,
    pub toughness: Option<i64>,
    pub keywords: Rc<Vec<String>>,
    pub abilities: Rc<Vec<Chain>>,
    pub triggers: Rc<Vec<Params>>,
    pub statics: Rc<Vec<Params>>,
    pub replacements: Rc<Vec<Params>>,
    pub svars: SVars,
    pub cmc: i64,
    pub mana_cost: Rc<Vec<String>>,
    pub loyalty: Option<i64>,
    pub no_abilities: bool,
    pub all_creature_types: bool,
    pub hidden: Vec<String>,
    pub cant_attack: bool,
    pub may_play: Option<Params>,
    pub free_play: Vec<(Oid, Params)>,
}
impl Chars {
    pub fn copy(&self) -> Chars {
        Chars {
            name: self.name.clone(),
            types: self.types,
            subtypes: self.subtypes.clone(),
            supertypes: self.supertypes,
            colors: self.colors,
            power: self.power,
            toughness: self.toughness,
            keywords: self.keywords.clone(),
            abilities: self.abilities.clone(),
            triggers: self.triggers.clone(),
            statics: self.statics.clone(),
            replacements: self.replacements.clone(),
            svars: self.svars.clone(),
            cmc: self.cmc,
            mana_cost: self.mana_cost.clone(),
            loyalty: self.loyalty,
            no_abilities: self.no_abilities,
            all_creature_types: self.all_creature_types,
            hidden: self.hidden.clone(),
            cant_attack: self.cant_attack,
            may_play: self.may_play.clone(),
            free_play: self.free_play.clone(),
        }
    }
    #[inline]
    pub fn is(&self, t: u32) -> bool {
        self.types & t != 0
    }
    pub fn sv(&self, k: &str) -> Option<String> {
        self.svars.borrow().get(k).cloned()
    }
}

pub fn split_kw(s: &str) -> Vec<String> {
    s.split(" & ").map(|x| x.trim().to_string()).filter(|x| !x.is_empty()).collect()
}

pub fn kw_base(k: &str) -> &str {
    k.split(':').next().unwrap_or("")
}

pub fn kw_has(ch: &Chars, k: &str) -> bool {
    let k = k.to_lowercase();
    ch.keywords.iter().any(|x| kw_base(x).to_lowercase() == k)
}

thread_local! {
    static INTRINSIC: Vec<(String, Chain)> = ["plains", "island", "swamp", "mountain", "forest"]
        .iter()
        .zip(["W", "U", "B", "R", "G"])
        .map(|(t, c)| {
            (t.to_string(), Rc::new(vec![P::from(&[("_kind", "AB"), ("_api", "Mana"), ("Cost", "T"), ("Produced", c), ("_intrinsic", "True")])]))
        })
        .collect();
}

/// Basic land types give '{T}: Add {X}' (rule 305.6).
pub fn intrinsic_mana(c: &mut Chars) {
    let has_intr = c.abilities.iter().any(|ch| ch.first().map(|p| p.has("_intrinsic")).unwrap_or(false));
    let wants = c.is(LAND) && BASIC_LAND.iter().any(|t| c.subtypes.contains(*t));
    if !has_intr && !wants {
        return;
    }
    let ab = Rc::make_mut(&mut c.abilities);
    ab.retain(|ch| !(ch.first().map(|p| p.has("_intrinsic")).unwrap_or(false)));
    if c.types & LAND != 0 {
        INTRINSIC.with(|v| {
            for (t, ch) in v {
                if c.subtypes.contains(t) {
                    ab.push(ch.clone());
                }
            }
        });
    }
}

pub fn base_chars(o: &Obj) -> Chars {
    let cd = o.copy_of.as_ref().unwrap_or(&o.cd);
    let mut c = Chars {
        name: cd.name.clone(),
        types: cd.types,
        subtypes: cd.subtypes_rc.clone(),
        supertypes: cd.supertypes,
        colors: cd.colors,
        power: cd.power,
        toughness: cd.toughness,
        keywords: cd.keywords_rc.clone(),
        abilities: Rc::new(cd.abilities.borrow().clone()),
        triggers: cd.triggers_rc.clone(),
        statics: cd.statics_rc.clone(),
        replacements: cd.replacements_rc.clone(),
        svars: Rc::new(RefCell::new(cd.svars.clone())),
        cmc: cd.cmc,
        mana_cost: cd.mana_cost.clone(),
        loyalty: cd.loyalty,
        no_abilities: false,
        all_creature_types: cd.keywords.iter().any(|k| k == "Changeling"),
        hidden: vec![],
        cant_attack: false,
        may_play: None,
        free_play: vec![],
    };
    if cd.keywords.iter().any(|k| k.starts_with("Devoid")) {
        c.colors = 0;
    }
    intrinsic_mana(&mut c);
    if o.face_down {
        c.name = String::new();
        c.types = CREATURE;
        c.subtypes = Rc::new(BTreeSet::new());
        c.supertypes = 0;
        c.colors = 0;
        c.power = Some(2);
        c.toughness = Some(2);
        c.keywords = Rc::new(vec![]);
        c.abilities = Rc::new(vec![]);
        c.triggers = Rc::new(vec![]);
        c.statics = Rc::new(vec![]);
        c.replacements = Rc::new(vec![]);
        c.cmc = 0;
        c.mana_cost = Rc::new(vec![]);
    }
    c
}

// ============================================================================ effects, stack items, contexts
pub struct Eff {
    pub pump: bool,
    pub ids: Vec<Oid>,
    pub p: i64,
    pub t: i64,
    pub kws: Vec<String>,
    pub ts: i64,
    pub src: Oid,
    pub until: &'static str,
    pub types: Vec<String>,
    pub set_pt: Option<(i64, i64)>,
    pub remove_types: Vec<String>,
    pub cant_attack: bool,
    pub statics: Vec<Params>,
    pub triggers: Vec<Params>,
    pub replacements: Vec<Params>,
    pub svars: Option<SVars>,
    pub remembered: RcEnts,
}
impl Eff {
    pub fn pump(ids: Vec<Oid>, p: i64, t: i64, kws: Vec<String>, ts: i64, src: Oid, until: &'static str) -> Eff {
        Eff {
            pump: true,
            ids,
            p,
            t,
            kws,
            ts,
            src,
            until,
            types: vec![],
            set_pt: None,
            remove_types: vec![],
            cant_attack: false,
            statics: vec![],
            triggers: vec![],
            replacements: vec![],
            svars: None,
            remembered: Rc::new(RefCell::new(vec![])),
        }
    }
    pub fn holder(src: Oid, ts: i64, until: &'static str, svars: SVars) -> Eff {
        let mut e = Eff::pump(vec![], 0, 0, vec![], ts, src, until);
        e.pump = false;
        e.svars = Some(svars);
        e
    }
}

#[derive(Clone)]
pub struct EffView {
    pub p: Option<Params>,
    pub src: Oid,
    pub ts: i64,
    pub svars: Option<SVars>,
    pub eff: Option<Rc<Eff>>,
    pub pump: Option<Rc<Eff>>,
}

#[derive(Clone, Default)]
pub struct Trig {
    pub mode: String,
    pub card: Option<Oid>,
    pub origin: Option<Zone>,
    pub destination: Option<Zone>,
    pub cause: Option<&'static str>,
    pub player: Option<Ent>,
    pub number: Option<i64>,
    pub activator: Option<Ent>,
    pub ability: bool,
    pub attacker: Option<Oid>,
    pub defending: Option<Ent>,
    pub source: Option<Oid>,
    pub target: Option<Ent>,
    pub damage_amount: Option<i64>,
    pub combat: bool,
    pub life_amount: Option<i64>,
    pub counter_type: Option<String>,
    pub amount: Option<i64>,
    pub phase: Option<String>,
    pub attacking_player: Option<Ent>,
    pub result: Option<i64>,
    pub won: Option<bool>,
}
impl Trig {
    pub fn new(mode: &str) -> Trig {
        Trig { mode: mode.to_string(), ..Default::default() }
    }
    pub fn num(&self, k: &str) -> i64 {
        match k {
            "DamageAmount" => self.damage_amount.unwrap_or(0),
            "LifeAmount" => self.life_amount.unwrap_or(0),
            "Amount" | "CounterAmount" => self.amount.unwrap_or(0),
            "Number" => self.number.unwrap_or(0),
            "Result" => self.result.unwrap_or(0),
            _ => 0,
        }
    }
}

#[derive(Clone, Default)]
pub struct Etb {
    pub tapped: bool,
    pub counters: IndexMap<String, i64>,
}
pub type EtbRef = Rc<RefCell<Etb>>;

#[derive(Clone, Default)]
pub struct Repl {
    pub counter_num: Option<i64>,
    pub damage_amount: Option<i64>,
    pub token_num: Option<i64>,
}
impl Repl {
    pub fn num(&self, k: &str) -> i64 {
        match k {
            "CounterNum" => self.counter_num.unwrap_or(0),
            "DamageAmount" => self.damage_amount.unwrap_or(0),
            "TokenNum" => self.token_num.unwrap_or(0),
            _ => 0,
        }
    }
}

#[derive(Clone)]
pub struct Ctx {
    pub src: Option<Oid>,
    pub me: Pid,
    pub svars: SVars,
    pub x: i64,
    pub targets: Option<Vec<Ent>>,
    pub parent_targets: Option<Vec<Ent>>,
    pub trig: Option<Rc<Trig>>,
    pub remembered: Option<RcEnts>,
    pub host: Option<Oid>,
    pub etb: Option<EtbRef>,
    pub repl: Option<Rc<Repl>>,
    pub sac_cost: Option<Vec<Oid>>,
    pub discarded: Option<Vec<Oid>>,
    pub sacrificed: Option<Vec<Oid>>,
    pub exiled_cost: Option<Vec<Oid>>,
    pub tapped_cost: Option<Vec<Oid>>,
    pub trig_remembered: Option<Vec<Oid>>,
    pub eff: Option<Rc<Eff>>,
    pub ab_key: Option<String>,
}
impl Ctx {
    pub fn new(src: Option<Oid>, me: Pid, svars: SVars) -> Ctx {
        Ctx {
            src,
            me,
            svars,
            x: 0,
            targets: None,
            parent_targets: None,
            trig: None,
            remembered: None,
            host: None,
            etb: None,
            repl: None,
            sac_cost: None,
            discarded: None,
            sacrificed: None,
            exiled_cost: None,
            tapped_cost: None,
            trig_remembered: None,
            eff: None,
            ab_key: None,
        }
    }
    pub fn plain(src: Option<Oid>, me: Pid) -> Ctx {
        Ctx::new(src, me, new_svars())
    }
}

#[derive(Clone)]
pub enum PyAct {
    OnDies(Oid, Rc<Chars>),
}

#[derive(Clone)]
pub struct Item {
    pub chain: Chain,
    pub src: Oid,
    pub me: Pid,
    pub svars: SVars,
    pub trig: Rc<Trig>,
    pub t: Option<Params>,
    pub remembered: Option<RcEnts>,
    pub targets: Option<Vec<Ent>>,
    pub x: i64,
    pub sac_cost: Option<Vec<Oid>>,
    pub discarded: Option<Vec<Oid>>,
    pub exiled_cost: Option<Vec<Oid>>,
    pub tapped_cost: Option<Vec<Oid>>,
    pub py: Option<PyAct>,
}

#[derive(Clone)]
pub struct SpellItem {
    pub obj: Oid,
    pub chain: Chain,
    pub ctx: Ctx,
    pub dash: bool,
    pub warp: bool,
    pub copy: bool,
}

#[derive(Clone)]
pub enum StackItem {
    Ability(Item),
    Spell(SpellItem),
}
impl StackItem {
    pub fn obj(&self) -> Option<Oid> {
        match self {
            StackItem::Spell(s) => Some(s.obj),
            _ => None,
        }
    }
}

#[derive(Clone)]
pub struct Delayed {
    pub t: Params,
    pub src: Oid,
    pub me: Pid,
    pub svars: SVars,
    pub chain: Chain,
    pub remembered: Option<RcEnts>,
    pub persist: bool,
}

// ============================================================================ the game
#[derive(Clone)]
pub struct Game {
    pub rng: PyRandom,
    pub ts_counter: i64,
    pub ver: u64,
    pub chcache: FxMap<Oid, Rc<Chars>>,
    pub chver: u64,
    pub objs: Vec<Obj>,
    pub players: Vec<Player>,
    pub battlefield: Vec<Oid>,
    pub stack: Vec<StackItem>,
    pub pending: VecDeque<Item>,
    pub effects: Vec<Rc<Eff>>,
    pub delayed: Vec<Delayed>,
    pub turn: i64,
    pub phase: String,
    pub active: Pid,
    pub pool: Vec<(String, Option<String>, Option<Oid>)>,
    pub lands_played: i64,
    pub land_drops: i64,
    pub spells_cast_turn: i64,
    pub free_used: HashMap<(Oid, i64), i64>,
    pub cast_log: Vec<Oid>,
    pub entered_log: Vec<Oid>,
    pub died_log: Vec<Oid>,
    pub extra_combats: i64,
    pub extra_turns: i64,
    pub won: bool,
    pub lost: bool,
    pub win_turn: Option<i64>,
    pub win_why: String,
    pub on_play: bool,
    pub draw_first: bool,
    pub max_turns: i64,
    pub unsupported: IndexMap<String, BTreeSet<String>>,
    pub log: Vec<String>,
    pub logging: bool,
    pub ai: Rc<Ai>,
    pub ai_override: u8,
    pub dmg_dealt_turn: i64,
    pub total_damage: i64,
    pub attackers_declared: i64,
    pub depth: i64,
    pub cmd_tax: IndexMap<Oid, i64>,
    pub ver_action: u64,
    pub once: FxSet<(u64, Oid, u64)>,
    pub active_effects: Option<Rc<Vec<EffView>>>,
    pub computing: FxMap<Oid, Rc<Chars>>,
    pub basecache: FxMap<(Oid, usize, usize, bool), Rc<Chars>>,
    pub monarch: bool,
    pub disruption: f64,
    pub answers: IndexMap<Pid, Vec<&'static str>>,
    pub opp_library: i64,
    pub deadline: Option<f64>,
    pub main1_done: i64,
    /// mana sources being activated (their costs can't use them again)
    pub activating: Vec<Oid>,
    /// mana sources (sorted for planning) at a game version: (ver, player, convoke) -> sources
    pub src_cache: Option<((u64, i64, String, i64, i64, i64, [usize; 6]), Pid, bool, Rc<Vec<crate::actions::Src>>, Rc<Vec<crate::actions::Src>>)>,
}

thread_local! {
    /// card name -> definition for the deck being played (cleared per run: card data can change between runs)
    pub static DECK_DEFS: RefCell<HashMap<String, Option<Rc<CardDef>>>> = RefCell::new(HashMap::new());
}

pub fn now_secs() -> f64 {
    #[cfg(target_arch = "wasm32")]
    {
        #[link(wasm_import_module = "env")]
        extern "C" {
            fn js_now() -> f64;
        }
        unsafe { js_now() }
    }
    #[cfg(not(target_arch = "wasm32"))]
    {
        std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
    }
}

pub const LAND_TYPES: [&str; 17] = [
    "plains", "island", "swamp", "mountain", "forest", "desert", "gate", "locus", "urza's", "mine", "tower", "power-plant",
    "lair", "sphere", "cave", "town", "planet",
];
const BASIC_LAND: [&str; 5] = ["plains", "island", "swamp", "mountain", "forest"];

impl Game {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        deck: &[String],
        commanders: &[String],
        opponents: usize,
        life: i64,
        seed: u64,
        ai: Rc<Ai>,
        on_play: bool,
        draw_first: bool,
        max_turns: i64,
        cards: &HashMap<String, CardInfo>,
    ) -> Game {
        let mk = |id: Pid| Player {
            id,
            life,
            start_life: life,
            poison: 0,
            lost: false,
            cmd_damage: IndexMap::new(),
            library: vec![],
            hand: vec![],
            graveyard: vec![],
            exile: vec![],
            command: vec![],
            drew_from_empty: false,
            energy: 0,
            counters: IndexMap::new(),
            life_gained_turn: 0,
            life_lost_turn: 0,
            damage_taken_turn: 0,
            drawn_turn: 0,
        };
        let mut g = Game {
            rng: PyRandom::new(seed),
            ts_counter: 0,
            ver: 0,
            chcache: FxMap::default(),
            chver: u64::MAX,
            objs: vec![],
            players: (0..=opponents).map(mk).collect(),
            battlefield: vec![],
            stack: vec![],
            pending: VecDeque::new(),
            effects: vec![],
            delayed: vec![],
            turn: 0,
            phase: String::new(),
            active: 0,
            pool: vec![],
            lands_played: 0,
            land_drops: 1,
            spells_cast_turn: 0,
            free_used: HashMap::new(),
            cast_log: vec![],
            entered_log: vec![],
            died_log: vec![],
            extra_combats: 0,
            extra_turns: 0,
            won: false,
            lost: false,
            win_turn: None,
            win_why: String::new(),
            on_play,
            draw_first,
            max_turns,
            unsupported: IndexMap::new(),
            log: vec![],
            logging: false,
            ai,
            ai_override: 0,
            dmg_dealt_turn: 0,
            total_damage: 0,
            attackers_declared: 0,
            depth: 0,
            cmd_tax: IndexMap::new(),
            ver_action: 0,
            once: FxSet::default(),
            active_effects: None,
            computing: FxMap::default(),
            basecache: FxMap::default(),
            monarch: false,
            disruption: 0.0,
            answers: IndexMap::new(),
            opp_library: 92,
            deadline: None,
            main1_done: -1,
            activating: vec![],
            src_cache: None,
        };
        for n in deck {
            let cd = g.def_for(n, cards);
            let o = g.new_obj(cd, 0, Zone::Library, false);
            g.players[0].library.push(o);
        }
        for n in commanders {
            let cd = g.def_for(n, cards);
            let o = g.new_obj(cd, 0, Zone::Command, false);
            g.objs[o].commander = true;
            g.cmd_tax.insert(o, 0);
            g.players[0].command.push(o);
        }
        let mut lib = std::mem::take(&mut g.players[0].library);
        g.rng.shuffle(&mut lib);
        g.players[0].library = lib;
        g
    }

    fn def_for(&mut self, n: &str, cards: &HashMap<String, CardInfo>) -> Rc<CardDef> {
        let hit = DECK_DEFS.with(|m| m.borrow().get(n).cloned());
        let d = match hit {
            Some(d) => d,
            None => {
                let d = card_def(n);
                DECK_DEFS.with(|m| m.borrow_mut().insert(n.to_string(), d.clone()));
                d
            }
        };
        match d {
            Some(cd) => cd,
            None => {
                self.flag(n, "no Forge script");
                match cards.get(n) {
                    Some(c) => from_card(c),
                    None => vanilla(n),
                }
            }
        }
    }

    pub fn new_obj(&mut self, cd: Rc<CardDef>, owner: Pid, zone: Zone, token: bool) -> Oid {
        let id = self.objs.len();
        let ts = self.next_ts();
        self.objs.push(Obj {
            id,
            cd,
            owner,
            controller: owner,
            zone,
            tapped: false,
            sick: true,
            counters: IndexMap::new(),
            damage: 0,
            ts,
            attached: None,
            token,
            copy_of: None,
            kicked: 0,
            xpaid: 0,
            cast_from: None,
            entered_turn: -1,
            remembered: vec![],
            imprinted: vec![],
            chosen: IndexMap::new(),
            exiled_with: None,
            commander: false,
            attacking: false,
            defending: None,
            lki: None,
            cast_turn: -1,
            face: 0,
            deathtouched: false,
            temp: None,
            was_cast: false,
            cast_by_me: false,
            paid_mana: 0,
            casts: 0,
            loyalty_used: false,
            activations: FxMap::default(),
            myriad: false,
            warped: false,
            escaped: false,
            flashback: false,
            dashed: false,
            evoked: false,
            face_down: false,
            class_level: 1,
            died_at: -1,
            last_counters: IndexMap::new(),
            bc: None,
        });
        id
    }

    // ------------------------------------------------------------------ bookkeeping
    pub fn next_ts(&mut self) -> i64 {
        self.ts_counter += 1;
        self.ts_counter
    }
    #[inline]
    pub fn bump(&mut self) {
        self.ver += 1;
    }
    pub fn flag(&mut self, name: &str, why: &str) {
        self.unsupported.entry(name.to_string()).or_default().insert(why.to_string());
    }
    pub fn src_name(&self, o: Option<Oid>) -> String {
        o.map(|o| self.objs[o].name().to_string()).unwrap_or_else(|| "?".into())
    }
    pub fn say(&mut self, s: impl FnOnce(&Game) -> String) {
        if self.logging {
            let line = format!("T{} {}: {}", self.turn, self.phase, s(self));
            self.log.push(line);
        }
    }
    #[inline]
    pub fn me(&self) -> &Player {
        &self.players[0]
    }
    #[inline]
    pub fn o(&self, o: Oid) -> &Obj {
        &self.objs[o]
    }
    #[inline]
    pub fn om(&mut self, o: Oid) -> &mut Obj {
        &mut self.objs[o]
    }
    pub fn opps(&self) -> std::ops::Range<usize> {
        1..self.players.len()
    }
    pub fn alive_opps(&self) -> Vec<Pid> {
        self.opps().filter(|p| !self.players[*p].lost).collect()
    }

    pub fn zone_list(&self, z: Zone, owner: Pid) -> Vec<Oid> {
        match z {
            Zone::Battlefield => self.battlefield.clone(),
            Zone::Stack => self.stack.iter().filter_map(|s| s.obj()).collect(),
            Zone::Library | Zone::Hand | Zone::Graveyard | Zone::Exile | Zone::Command => self.players[owner].zone(z).clone(),
            _ => vec![],
        }
    }

    pub fn objects(&self, zones: &[Zone], player: Option<Pid>) -> Vec<Oid> {
        let mut out = Vec::new();
        for z in zones {
            match z {
                Zone::Battlefield => {
                    for &o in &self.battlefield {
                        if player.is_none() || self.objs[o].controller == player.unwrap() {
                            out.push(o);
                        }
                    }
                }
                Zone::Stack => {
                    for s in &self.stack {
                        if let Some(o) = s.obj() {
                            if player.is_none() || self.objs[o].controller == player.unwrap() {
                                out.push(o);
                            }
                        }
                    }
                }
                Zone::Library | Zone::Hand | Zone::Graveyard | Zone::Exile | Zone::Command => match player {
                    Some(p) => out.extend(self.players[p].zone(*z).iter().copied()),
                    None => {
                        for p in &self.players {
                            out.extend(p.zone(*z).iter().copied());
                        }
                    }
                },
                _ => {}
            }
        }
        out
    }

    /// what cached derived data (mana sources) depends on beyond the version counter
    pub fn stamp(&self) -> (u64, i64, String, i64, i64, i64, [usize; 6]) {
        let me = &self.players[0];
        let zs = [self.battlefield.len(), self.stack.len(), me.hand.len(), me.command.len(), me.graveyard.len(), me.exile.len()];
        (self.ver, self.turn, self.phase.clone(), self.spells_cast_turn, self.attackers_declared, self.active as i64, zs)
    }

    pub fn bf(&self) -> Vec<Oid> {
        self.battlefield.clone()
    }

    // ------------------------------------------------------------------ characteristics (rule 613)
    pub fn ch(&mut self, o: Oid) -> Rc<Chars> {
        if self.chver != self.ver {
            self.chcache.clear();
            self.chver = self.ver;
            self.active_effects = None;
        }
        if let Some(c) = self.chcache.get(&o) {
            return c.clone();
        }
        if let Some(c) = self.computing.get(&o) {
            return c.clone(); // a layer dependency loop: use what's known so far
        }
        let b = self.base_cached(o);
        self.computing.insert(o, b);
        let c = self.compute(o);
        self.computing.remove(&o);
        // a nested change of version inside compute would have cleared the cache: store anyway
        self.chcache.insert(o, c.clone());
        c
    }

    fn effects_now(&mut self) -> Rc<Vec<EffView>> {
        if let Some(e) = &self.active_effects {
            return e.clone();
        }
        self.active_effects = Some(Rc::new(vec![])); // guard against recursion while building
        let mut effs: Vec<EffView> = Vec::new();
        let mut srcs: Vec<Oid> = self.battlefield.clone();
        let me = &self.players[0];
        srcs.extend(me.command.iter());
        srcs.extend(me.graveyard.iter());
        srcs.extend(me.hand.iter());
        srcs.extend(me.exile.iter());
        for src in srcs {
            let c = self.base_cached(src);
            for st in c.statics.iter() {
                if st.get("Mode") != Some("Continuous") {
                    continue;
                }
                let zone = st.or("EffectZone", "Battlefield");
                if zone != "All" && !self.objs[src].zone.in_list(zone) {
                    continue;
                }
                if !self.static_condition(st, src) {
                    continue;
                }
                effs.push(EffView { p: Some(st.clone()), src, ts: self.objs[src].ts, svars: Some(c.svars.clone()), eff: None, pump: None });
            }
        }
        for e in self.effects.clone() {
            for st in e.statics.iter() {
                effs.push(EffView {
                    p: Some(st.clone()),
                    src: e.src,
                    ts: e.ts,
                    svars: Some(e.svars.clone().unwrap_or_else(new_svars)),
                    eff: Some(e.clone()),
                    pump: None,
                });
            }
        }
        for e in &self.effects {
            if e.pump {
                effs.push(EffView { p: None, src: e.src, ts: e.ts, svars: None, eff: None, pump: Some(e.clone()) });
            }
        }
        effs.sort_by_key(|e| e.ts);
        let r = Rc::new(effs);
        self.active_effects = Some(r.clone());
        r
    }

    /// Printed characteristics: depend only on the card, copy and face-down state, so kept across changes.
    #[inline]
    pub fn base_cached(&mut self, o: Oid) -> Rc<Chars> {
        let ob = &self.objs[o];
        let (a, b, f) = (Rc::as_ptr(&ob.cd) as usize, ob.copy_of.as_ref().map(|c| Rc::as_ptr(c) as usize).unwrap_or(0), ob.face_down);
        if let Some((x, y, z, c)) = &ob.bc {
            if *x == a && *y == b && *z == f {
                return c.clone();
            }
        }
        let key = (o, a, b, f);
        let c = match self.basecache.get(&key) {
            Some(c) => c.clone(),
            None => {
                let c = Rc::new(base_chars(ob));
                self.basecache.insert(key, c.clone());
                c
            }
        };
        self.objs[o].bc = Some((a, b, f, c.clone()));
        c
    }

    /// characteristics as Python reads them for most lookups outside the battlefield/stack
    pub fn ch_or_base(&mut self, o: Oid) -> Rc<Chars> {
        if matches!(self.objs[o].zone, Zone::Battlefield | Zone::Stack) {
            self.ch(o)
        } else {
            self.base_cached(o)
        }
    }

    fn affects(&mut self, e: &EffView, o: Oid, c: &Chars) -> bool {
        if let Some(pm) = &e.pump {
            return pm.ids.contains(&o) && self.objs[o].zone == Zone::Battlefield;
        }
        let p = e.p.as_ref().unwrap();
        let zone = p.or("AffectedZone", "Battlefield");
        if !self.objs[o].zone.in_list(zone) {
            return false;
        }
        let src = e.src;
        let ad = p.s("AffectedDefined");
        if !ad.is_empty() {
            match ad {
                "Self" => {
                    if o != src {
                        return false;
                    }
                }
                "Equipped" | "Enchanted" | "AttachedTo" => {
                    if self.objs[src].attached != Some(o) {
                        return false;
                    }
                }
                "Remembered" | "DirectRemembered" => {
                    let rem: Vec<Ent> = match &e.eff {
                        Some(ef) if !ef.remembered.borrow().is_empty() => ef.remembered.borrow().clone(),
                        _ => self.objs[src].remembered.clone(),
                    };
                    if !rem.contains(&Ent::O(o)) {
                        return false;
                    }
                }
                "Imprinted" => {
                    if !self.objs[src].imprinted.contains(&Ent::O(o)) {
                        return false;
                    }
                }
                _ => return false,
            }
        }
        let aff = p.s("Affected");
        if !aff.is_empty() {
            if (aff.starts_with("You") || aff.starts_with("Player") || aff.starts_with("Opponent")) && ad.is_empty() {
                return false;
            }
            let mut ctx = Ctx::new(Some(src), self.objs[src].controller, e.svars.clone().unwrap_or_else(new_svars));
            ctx.eff = e.eff.clone();
            if !self.match_with(Ent::O(o), aff, &ctx, Some(c)) {
                return false;
            }
        } else if ad.is_empty() {
            return false;
        }
        true
    }

    fn compute(&mut self, o: Oid) -> Rc<Chars> {
        let base = self.base_cached(o);
        let effs = match &self.active_effects {
            Some(a) if a.is_empty() => a.clone(),
            _ => self.effects_now(),
        };
        let mine: Vec<EffView> = effs.iter().filter(|e| self.affects_quick(e, o)).cloned().collect();
        let on_bf = self.objs[o].zone == Zone::Battlefield;
        if mine.is_empty() {
            if on_bf && base.power.is_some() && !self.objs[o].counters.is_empty() {
                let mut c = base.copy();
                self.counters_pt(o, &mut c);
                return Rc::new(c);
            }
            return base;
        }
        let mut c = base.copy();
        for layer in [4u8, 5, 6, 71, 72, 73] {
            for e in &mine {
                if !has_layer(e, layer) {
                    continue;
                }
                if !self.affects(e, o, &c) {
                    continue;
                }
                self.apply(e, layer, o, &mut c);
            }
            if layer == 4 {
                intrinsic_mana(&mut c);
            }
            if layer == 73 && self.objs[o].zone == Zone::Battlefield {
                self.counters_pt(o, &mut c);
            }
        }
        Rc::new(c)
    }

    fn affects_quick(&self, e: &EffView, o: Oid) -> bool {
        if let Some(pm) = &e.pump {
            return pm.ids.contains(&o);
        }
        let z = e.p.as_ref().unwrap().or("AffectedZone", "Battlefield");
        self.objs[o].zone.in_list(z)
    }

    fn counters_pt(&self, o: Oid, c: &mut Chars) {
        let (Some(mut p), Some(mut t)) = (c.power, c.toughness) else { return };
        let ob = &self.objs[o];
        let n = ob.counters.get("P1P1").copied().unwrap_or(0) - ob.counters.get("M1M1").copied().unwrap_or(0);
        p += n;
        t += n;
        for (k, v) in &ob.counters {
            let b = k.as_bytes();
            if b.len() == 4
                && (b[0] == b'P' || b[0] == b'M')
                && b[1].is_ascii_digit()
                && (b[2] == b'P' || b[2] == b'M')
                && b[3].is_ascii_digit()
                && k != "P1P1"
                && k != "M1M1"
            {
                p += (if b[0] == b'P' { 1 } else { -1 }) * ((b[1] - b'0') as i64) * v;
                t += (if b[2] == b'P' { 1 } else { -1 }) * ((b[3] - b'0') as i64) * v;
            }
        }
        c.power = Some(p);
        c.toughness = Some(t);
    }

    fn apply(&mut self, e: &EffView, layer: u8, o: Oid, c: &mut Chars) {
        if let Some(pm) = &e.pump {
            match layer {
                6 => {
                    if !pm.kws.is_empty() {
                        Rc::make_mut(&mut c.keywords).extend(pm.kws.iter().cloned());
                    }
                    if pm.cant_attack {
                        c.cant_attack = true;
                    }
                }
                72 if pm.set_pt.is_some() => {
                    let (a, b) = pm.set_pt.unwrap();
                    c.power = Some(a);
                    c.toughness = Some(b);
                    for t in &pm.types {
                        if let Some(bit) = type_bit(t) {
                            c.types |= bit;
                        }
                    }
                }
                4 if !pm.types.is_empty() => {
                    for t in &pm.types {
                        match type_bit(t) {
                            Some(bit) => c.types |= bit,
                            None => {
                                Rc::make_mut(&mut c.subtypes).insert(t.clone());
                            }
                        }
                    }
                    for t in &pm.remove_types {
                        if let Some(bit) = type_bit(t) {
                            c.types &= !bit;
                        }
                    }
                }
                73 if c.power.is_some() => {
                    c.power = Some(c.power.unwrap() + pm.p);
                    c.toughness = Some(c.toughness.unwrap_or(0) + pm.t);
                }
                _ => {}
            }
            return;
        }
        let p = e.p.clone().unwrap();
        let src = e.src;
        let svars = e.svars.clone().unwrap_or_else(new_svars);
        let mut ctx = Ctx::new(Some(src), self.objs[src].controller, svars.clone());
        ctx.eff = e.eff.clone();
        match layer {
            4 => {
                for t in p.s("AddType").split(" & ") {
                    let t = t.trim();
                    if t.is_empty() {
                        continue;
                    }
                    let tl = t.to_lowercase();
                    if tl == "allcreaturetypes" || t == "AllCreatureTypes" {
                        c.all_creature_types = true;
                    } else if let Some(b) = type_bit(&tl) {
                        c.types |= b;
                    } else if let Some(b) = super_bit(&tl) {
                        c.supertypes |= b;
                    } else {
                        Rc::make_mut(&mut c.subtypes).insert(tl);
                    }
                }
                if p.has("AddAllCreatureTypes") {
                    c.all_creature_types = true;
                }
                for t in p.s("RemoveType").split(" & ") {
                    let tl = t.trim().to_lowercase();
                    if let Some(b) = type_bit(&tl) {
                        c.types &= !b;
                    }
                    if c.subtypes.contains(&tl) {
                        Rc::make_mut(&mut c.subtypes).remove(&tl);
                    }
                    if let Some(b) = super_bit(&tl) {
                        c.supertypes &= !b;
                    }
                }
                if p.has("RemoveCardTypes") {
                    c.types = if p.s("AddType").to_lowercase().contains("land") { c.types & LAND } else { 0 };
                    for t in p.s("AddType").split(" & ") {
                        if let Some(b) = type_bit(&t.trim().to_lowercase()) {
                            c.types |= b;
                        }
                    }
                }
                if p.has("RemoveSubTypes") || p.has("RemoveCreatureTypes") || p.has("RemoveLandTypes") {
                    let keep: HashSet<String> = p.s("AddType").split(" & ").map(|t| t.trim().to_lowercase()).collect();
                    Rc::make_mut(&mut c.subtypes).retain(|t| keep.contains(t));
                }
            }
            5 => {
                if p.has("SetColor") {
                    let sc = p.s("SetColor");
                    c.colors = sc.split(',').map(|x| color_name_bit(x.trim())).fold(0, |a, b| a | b);
                    if sc == "Colorless" {
                        c.colors = 0;
                    }
                }
                if p.has("AddColor") {
                    c.colors |= p.s("AddColor").split(',').map(|x| color_name_bit(x.trim())).fold(0, |a, b| a | b);
                }
            }
            6 => {
                if p.has("RemoveAllAbilities") {
                    c.keywords = Rc::new(vec![]);
                    c.abilities = Rc::new(vec![]);
                    c.triggers = Rc::new(vec![]);
                    c.statics = Rc::new(vec![]);
                    c.replacements = Rc::new(vec![]);
                    c.no_abilities = true;
                }
                for k in split_kw(p.s("RemoveKeyword")) {
                    let kb = kw_base(&k).to_string();
                    Rc::make_mut(&mut c.keywords).retain(|x| kw_base(x) != kb);
                }
                let add = split_kw(p.s("AddKeyword"));
                if !add.is_empty() {
                    Rc::make_mut(&mut c.keywords).extend(add);
                }
                for k in split_kw(p.s("AddHiddenKeyword")) {
                    if k.to_lowercase().contains("can't attack") {
                        c.cant_attack = true;
                    }
                    c.hidden.push(k);
                }
                let sv = svars.borrow().clone();
                for n in p.s("AddAbility").split(" & ") {
                    let n = n.trim();
                    if let Some(t) = sv.get(n).filter(|_| !n.is_empty()) {
                        Rc::make_mut(&mut c.abilities).push(Rc::new(chain_of(rparams(t), &svars)));
                    }
                }
                for n in p.s("AddTrigger").split(" & ") {
                    let n = n.trim();
                    if let Some(t) = sv.get(n).filter(|_| !n.is_empty()) {
                        let mut tp = params(t);
                        tp.exec = Some(Rc::new(match tp.get("Execute").and_then(|x| sv.get(x)) {
                            Some(body) => chain_of(rparams(body), &svars),
                            None => vec![],
                        }));
                        tp.svars = Some(svars.clone());
                        Rc::make_mut(&mut c.triggers).push(Rc::new(tp));
                    }
                }
                for n in p.s("AddStaticAbility").split(" & ") {
                    let n = n.trim();
                    if let Some(t) = sv.get(n).filter(|_| !n.is_empty()) {
                        Rc::make_mut(&mut c.statics).push(rparams(t));
                    }
                }
                let mut copied = false;
                for n in p.s("AddSVar").split(" & ") {
                    let n = n.trim();
                    if let Some(t) = sv.get(n).filter(|_| !n.is_empty()) {
                        if !copied {
                            let m = c.svars.borrow().clone();
                            c.svars = Rc::new(RefCell::new(m)); // copy on write
                            copied = true;
                        }
                        c.svars.borrow_mut().insert(n.to_string(), t.clone());
                    }
                }
                if p.has("MayPlay") {
                    // "pay {0} rather than pay the mana cost" (Dragon's Smile, Warped Space, Darksteel Monolith)
                    if p.has("MayPlayAltManaCost") || p.has("MayPlayWithoutManaCost") {
                        c.free_play.push((src, p.clone()));
                    }
                    if !p.has("MayPlayDontGrantZonePermissions") {
                        c.may_play = Some(p.clone());
                    }
                }
            }
            71 => {
                if p.has("CharacteristicDefining") && c.power.is_some() {
                    if p.has("SetPower") {
                        c.power = Some(self.amount(p.s("SetPower"), &ctx));
                    }
                    if p.has("SetToughness") {
                        c.toughness = Some(self.amount(p.s("SetToughness"), &ctx));
                    }
                }
            }
            72 => {
                if !p.has("CharacteristicDefining") && (p.has("SetPower") || p.has("SetToughness")) {
                    if c.power.is_none() {
                        c.power = Some(0);
                        c.toughness = Some(0);
                    }
                    if p.has("SetPower") {
                        c.power = Some(self.amount(p.s("SetPower"), &ctx));
                    }
                    if p.has("SetToughness") {
                        c.toughness = Some(self.amount(p.s("SetToughness"), &ctx));
                    }
                }
            }
            73 => {
                if c.power.is_some() {
                    if p.has("AddPower") {
                        c.power = Some(c.power.unwrap() + self.amount(p.s("AddPower"), &ctx));
                    }
                    if p.has("AddToughness") {
                        c.toughness = Some(c.toughness.unwrap_or(0) + self.amount(p.s("AddToughness"), &ctx));
                    }
                }
            }
            _ => {}
        }
        let _ = o;
    }

    pub fn static_condition(&mut self, st: &P, src: Oid) -> bool {
        let sv = self.base_cached(src).svars.clone();
        let ctx = Ctx::new(Some(src), self.objs[src].controller, sv);
        self.check_conditions(st, &ctx, "")
    }

    // ------------------------------------------------------------------ conditions
    pub fn check_conditions(&mut self, p: &P, ctx: &Ctx, prefix: &str) -> bool {
        let me = ctx.me;
        let pres: Vec<&str> = if prefix.is_empty() { vec!["", "Condition"] } else { vec![prefix] };
        for pre in pres {
            let cond = pre == "Condition";
            // pre is "" or "Condition" (the only prefixes callers use)
            let key = |a: &'static str, b: &'static str| -> &'static str { if cond { b } else { a } };
            let present = if cond { p.s("ConditionPresent").to_string() } else { p.s("IsPresent").to_string() };
            if !present.is_empty() {
                let zone = p.or(key("PresentZone", "ConditionZone"), "Battlefield").to_string();
                let who = p.get(key("PresentPlayer", "ConditionPlayer")).map(|s| s.to_string());
                let defk = if cond { "ConditionDefined" } else { "PresentDefined" };
                let n = if p.has(defk) {
                    let objs = self.defined(p.s(defk), ctx);
                    let mut n = 0;
                    for x in objs {
                        if let Ent::O(_) = x {
                            if self.match_(x, &present, ctx) {
                                n += 1;
                            }
                        }
                    }
                    n
                } else {
                    let zs = zones_of(&zone);
                    let objs = self.objects(&zs, if who.as_deref() == Some("You") { Some(me) } else { None });
                    let mut n = 0;
                    for x in objs {
                        if self.match_(Ent::O(x), &present, ctx) {
                            n += 1;
                        }
                    }
                    n
                };
                let cmp_ = p.or(key("PresentCompare", "ConditionCompare"), "GE1").to_string();
                if !compare(n, &cmp_, self, ctx) {
                    return false;
                }
            }
            let sv = if cond { p.s("ConditionCheckSVar").to_string() } else { p.s("CheckSVar").to_string() };
            if !sv.is_empty() {
                let v = self.amount(&sv, ctx);
                let cmp_ = p.or(key("SVarCompare", "ConditionSVarCompare"), "GE1").to_string();
                if !compare(v, &cmp_, self, ctx) {
                    return false;
                }
            }
        }
        if let Some(cond) = p.get("Condition").filter(|c| !c.is_empty()) {
            let cond = cond.to_string();
            for c in cond.split(',') {
                if c == "PlayerTurn" && self.active != me {
                    return false;
                }
                if c == "NotPlayerTurn" && self.active == me {
                    return false;
                }
                if c == "Kicked" {
                    let h = ctx.host.or(ctx.src);
                    if h.map(|h| self.objs[h].kicked).unwrap_or(0) == 0 {
                        return false;
                    }
                }
                if c != "Kicked" && is_cond(c) && !self.cond(c, ctx) {
                    return false;
                }
                if c == "Threshold" && self.players[me].graveyard.len() < 7 {
                    return false;
                }
                if c == "Metalcraft" {
                    let mut n = 0;
                    for o in self.objects(&[Zone::Battlefield], Some(me)) {
                        if self.ch(o).is(ARTIFACT) {
                            n += 1;
                        }
                    }
                    if n < 3 {
                        return false;
                    }
                }
                if c == "Delirium" {
                    let mut t = 0u32;
                    for o in self.players[me].graveyard.clone() {
                        t |= self.ch(o).types;
                    }
                    if t.count_ones() < 4 {
                        return false;
                    }
                }
                if c == "Hellbent" && !self.players[me].hand.is_empty() {
                    return false;
                }
                if c == "Ferocious" {
                    let mut ok = false;
                    for o in self.objects(&[Zone::Battlefield], Some(me)) {
                        let ch = self.ch(o);
                        if ch.is(CREATURE) && ch.power.unwrap_or(0) >= 4 {
                            ok = true;
                            break;
                        }
                    }
                    if !ok {
                        return false;
                    }
                }
                if c == "Revolt" {
                    return false;
                }
                if c == "Raid" && self.attackers_declared == 0 {
                    return false;
                }
                if c == "Morbid" && !self.died_turn() {
                    return false;
                }
            }
        }
        if p.has("ActivationLimit") {
            if let (Some(k), Some(src)) = (&ctx.ab_key, ctx.src) {
                let lim: i64 = p.s("ActivationLimit").parse().unwrap_or(0);
                if self.objs[src].activations.get(k).copied().unwrap_or(0) >= lim {
                    return false;
                }
            }
        }
        true
    }

    pub fn died_turn(&self) -> bool {
        self.died_log.iter().any(|d| self.objs[*d].died_at == self.turn)
    }

    pub fn cond(&mut self, c: &str, ctx: &Ctx) -> bool {
        let me = ctx.me;
        let src = ctx.src;
        match c {
            "Threshold" => self.players[me].graveyard.len() >= 7,
            "Delirium" => {
                let mut t = 0u32;
                for o in self.players[me].graveyard.clone() {
                    t |= self.base_cached(o).types;
                }
                t.count_ones() >= 4
            }
            "Metalcraft" => {
                let mut n = 0;
                for o in self.bf() {
                    if self.objs[o].controller == me && self.ch(o).is(ARTIFACT) {
                        n += 1;
                    }
                }
                n >= 3
            }
            "Hellbent" => self.players[me].hand.is_empty(),
            "Kicked" => ctx.host.or(src).map(|s| self.objs[s].kicked != 0).unwrap_or(false),
            "wasCastFromExile" => src.map(|s| self.objs[s].cast_from == Some(Zone::Exile)).unwrap_or(false),
            "wasCastFromHand" => src.map(|s| self.objs[s].cast_from == Some(Zone::Hand)).unwrap_or(false),
            "UrzaLands" => {
                let mut s = HashSet::new();
                for o in self.bf() {
                    if self.objs[o].controller == me {
                        for t in self.ch(o).subtypes.iter() {
                            if t == "mine" || t == "power-plant" || t == "tower" {
                                s.insert(t.clone());
                            }
                        }
                    }
                }
                s.len() >= 3
            }
            "PromisedGift" => src.map(|s| self.objs[s].chosen_true("gift")).unwrap_or(false),
            "OptionalGenericCostPaid" => false,
            "Raid" => self.attackers_declared > 0,
            "Morbid" => self.died_turn(),
            "Revolt" => false,
            "Ferocious" => {
                for o in self.bf() {
                    if self.objs[o].controller == me {
                        let ch = self.ch(o);
                        if ch.is(CREATURE) && ch.power.unwrap_or(0) >= 4 {
                            return true;
                        }
                    }
                }
                false
            }
            "Domain" => true,
            "Bargain" => src.map(|s| self.objs[s].chosen_true("bargain")).unwrap_or(false),
            "Adamant" => false,
            "Coven" => {
                let mut s = HashSet::new();
                for o in self.bf() {
                    if self.objs[o].controller == me {
                        let ch = self.ch(o);
                        if ch.is(CREATURE) {
                            s.insert(ch.power);
                        }
                    }
                }
                s.len() >= 3
            }
            "Descended" => false,
            "Celebration" => {
                let mut n = 0;
                for o in self.entered_log.clone() {
                    if self.objs[o].controller == me && !self.ch(o).is(LAND) {
                        n += 1;
                    }
                }
                n >= 2
            }
            "Blessing" => self.battlefield.iter().filter(|o| self.objs[**o].controller == me).count() >= 10,
            "wasCastFromGraveyard" => src.map(|s| self.objs[s].cast_from == Some(Zone::Graveyard)).unwrap_or(false),
            "Landfall" => {
                for o in self.entered_log.clone() {
                    if self.objs[o].controller == me && self.base_cached(o).is(LAND) {
                        return true;
                    }
                }
                false
            }
            _ => true,
        }
    }

    // ------------------------------------------------------------------ filters
    /// Forge 'Valid' syntax: 'Creature.YouCtrl+Other,Artifact.nonToken'.
    pub fn match_(&mut self, x: Ent, spec: &str, ctx: &Ctx) -> bool {
        self.match_with(x, spec, ctx, None)
    }

    pub fn match_with(&mut self, x: Ent, spec: &str, ctx: &Ctx, chx: Option<&Chars>) -> bool {
        if spec.is_empty() {
            return false;
        }
        for alt in split_alts(spec) {
            if self.match1(x, alt.trim(), ctx, chx) {
                return true;
            }
        }
        false
    }

    pub fn match_rc(&mut self, x: Ent, spec: &str, ctx: &Ctx, chx: Option<Rc<Chars>>) -> bool {
        match chx {
            Some(c) => self.match_with(x, spec, ctx, Some(&c)),
            None => self.match_with(x, spec, ctx, None),
        }
    }

    fn match1(&mut self, x: Ent, spec: &str, ctx: &Ctx, chx: Option<&Chars>) -> bool {
        let neg = spec.starts_with('!');
        let spec = if neg { &spec[1..] } else { spec };
        let (head, props) = match spec.find('.') {
            Some(i) => (&spec[..i], &spec[i + 1..]),
            None => (spec, ""),
        };
        let o = match x {
            Ent::P(p) => {
                let r = self.match_player(p, head, props, ctx);
                return r != neg;
            }
            Ent::O(o) => o,
        };
        let holder;
        let c: &Chars = match chx {
            Some(c) => c,
            None => {
                holder = self.ch(o);
                &holder
            }
        };
        if !self.head_ok(o, c, head) {
            return neg;
        }
        for q in split_props(props) {
            if q.is_empty() {
                continue;
            }
            if !self.prop(o, c, q, ctx) {
                return neg;
            }
        }
        !neg
    }

    pub fn head_ok(&self, x: Oid, c: &Chars, head: &str) -> bool {
        let h = head.to_lowercase();
        let ob = &self.objs[x];
        match h.as_str() {
            "card" | "any" | "" => return true,
            "permanent" => return ob.zone == Zone::Battlefield || c.types & PERMANENT_TYPES != 0,
            "spell" => return ob.zone == Zone::Stack || !c.is(LAND),
            "historic" => return c.supertypes & LEGENDARY != 0 || c.is(ARTIFACT) || c.subtypes.contains("saga"),
            "emblem" | "effect" => return false,
            _ => {}
        }
        if let Some(b) = type_bit(&h) {
            return c.types & b != 0;
        }
        if let Some(b) = super_bit(&h) {
            return c.supertypes & b != 0;
        }
        if let Some(rest) = h.strip_prefix("non") {
            return !self.head_ok(x, c, rest);
        }
        match h.as_str() {
            "white" => return c.colors & 1 != 0,
            "blue" => return c.colors & 2 != 0,
            "black" => return c.colors & 4 != 0,
            "red" => return c.colors & 8 != 0,
            "green" => return c.colors & 16 != 0,
            "colorless" => return c.colors == 0,
            "multicolor" => return c.colors.count_ones() > 1,
            "token" => return ob.token,
            _ => {}
        }
        c.subtypes.contains(&h) || (c.all_creature_types && c.is(CREATURE) && !LAND_TYPES.contains(&h.as_str()))
    }

    fn match_player(&self, p: Pid, head: &str, props: &str, ctx: &Ctx) -> bool {
        let me = ctx.me;
        if head == "You" && p != me {
            return false;
        }
        if head == "Opponent" && p == me {
            return false;
        }
        if !matches!(head, "Player" | "You" | "Opponent" | "Any") {
            return false;
        }
        for q in split_props(props) {
            if (q == "Opponent" || q == "OppCtrl") && p == me {
                return false;
            }
            if (q == "You" || q == "YouCtrl") && p != me {
                return false;
            }
            if q == "Other" && p == me {
                return false;
            }
            if q == "NonActive" && p == self.active {
                return false;
            }
            if q == "Active" && p != self.active {
                return false;
            }
            if q == "IsRemembered" {
                match ctx.src {
                    Some(s) if self.objs[s].remembered.contains(&Ent::P(p)) => {}
                    _ => return false,
                }
            }
        }
        true
    }

    fn prop(&mut self, x: Oid, c: &Chars, q: &str, ctx: &Ctx) -> bool {
        let me = ctx.me;
        let src = ctx.src;
        if q.starts_with('!') && q.len() > 1 {
            return !self.prop(x, c, &q[1..], ctx);
        }
        match q {
            "greatestPower" | "greatestCMC" => {
                let gp = q == "greatestPower";
                let mut pool = Vec::new();
                for o in self.bf() {
                    let ch = self.ch(o);
                    if !gp || ch.is(CREATURE) {
                        pool.push(if gp { ch.power.unwrap_or(0) } else { ch.cmc });
                    }
                }
                let cx = self.ch(x);
                let mine = if gp { cx.power.unwrap_or(0) } else { cx.cmc };
                return !pool.is_empty() && mine >= *pool.iter().max().unwrap();
            }
            "attackedThisTurn" | "attackedOrBlockedThisTurn" => {
                let ob = &self.objs[x];
                return ob.attacking || ob.chosen_i("attacked") == Some(self.turn);
            }
            "faceDown" => return self.objs[x].face_down,
            "faceUp" => return !self.objs[x].face_down,
            "attackingAlone" => return self.objs[x].attacking && self.attackers_declared == 1,
            "wasCastFromYourGraveyard" => return self.objs[x].was_cast && self.objs[x].cast_from == Some(Zone::Graveyard),
            "wasCastFromTheirHand" => return self.objs[x].was_cast && self.objs[x].cast_from == Some(Zone::Hand),
            "doesNotShareNameWith" => return true,
            _ => {}
        }
        let mut q = q;
        if q.contains(' ') && !q.starts_with("named") {
            let i = q.find(' ').unwrap();
            let (head, rest) = (&q[..i], &q[i + 1..]);
            if head == "AttachedTo" || head == "Attached" {
                return match self.objs[x].attached {
                    Some(a) => {
                        if self.battlefield.contains(&a) {
                            self.match_(Ent::O(a), rest, ctx)
                        } else {
                            false
                        }
                    }
                    None => false,
                };
            }
            if head == "attacking" || head == "attackingYou" {
                return self.objs[x].attacking && head == "attacking";
            }
            if head == "ControlledBy" || head == "OwnedBy" {
                let who = if head == "ControlledBy" { self.objs[x].controller } else { self.objs[x].owner };
                return if rest.contains("You") { who == me } else { self.objs[x].controller != me };
            }
            if head.starts_with("sharesCreatureTypeWith") || head.starts_with("sharesColorWith") || head.starts_with("SharesColorWith") {
                return true;
            }
            q = head;
        }
        if let Some(i) = q.find('$') {
            q = &q[..i];
        }
        let ob = &self.objs[x];
        match q {
            "Self" | "StrictlySelf" | "CorrectedSelf" => return src == Some(x),
            "Other" | "StrictlyOther" => return src != Some(x),
            "YouCtrl" => return ob.controller == me,
            "YouOwn" => return ob.owner == me,
            "OppCtrl" | "YouDontCtrl" => return ob.controller != me,
            "OppOwn" | "YouDontOwn" => return ob.owner != me,
            "token" => return ob.token,
            "nonToken" | "!token" => return !ob.token,
            "IsRemembered" => {
                let rem: Vec<Ent> = match &ctx.remembered {
                    Some(r) => r.borrow().clone(),
                    None => src.map(|s| self.objs[s].remembered.clone()).unwrap_or_default(),
                };
                if rem.contains(&Ent::O(x)) {
                    return true;
                }
                return ctx.eff.as_ref().map(|e| e.remembered.borrow().contains(&Ent::O(x))).unwrap_or(false);
            }
            "!IsRemembered" | "IsNotRemembered" => return !self.prop(x, c, "IsRemembered", ctx),
            "IsImprinted" => return src.map(|s| self.objs[s].imprinted.contains(&Ent::O(x))).unwrap_or(false),
            "IsCommander" => return ob.commander,
            "IsTriggerRemembered" => return ctx.trig_remembered.as_ref().map(|v| v.contains(&x)).unwrap_or(false),
            "attacking" => return ob.attacking,
            "blocking" | "blocked" | "blockedByCreature" => return false,
            "unblocked" => return ob.attacking,
            "tapped" => return ob.tapped,
            "untapped" => return !ob.tapped,
            "Basic" => return c.supertypes & BASIC != 0,
            "nonBasic" => return c.supertypes & BASIC == 0,
            "Legendary" => return c.supertypes & LEGENDARY != 0,
            "nonLegendary" => return c.supertypes & LEGENDARY == 0,
            "Snow" => return c.supertypes & SNOW != 0,
            "Historic" => return c.supertypes & LEGENDARY != 0 || c.is(ARTIFACT) || c.subtypes.contains("saga"),
            "Colorless" => return c.colors == 0,
            "nonColorless" => return c.colors != 0,
            "MultiColor" | "Multicolor" => return c.colors.count_ones() > 1,
            "MonoColor" => return c.colors.count_ones() == 1,
            "White" | "Blue" | "Black" | "Red" | "Green" => return c.colors & color_name_bit(q) != 0,
            "nonWhite" | "nonBlue" | "nonBlack" | "nonRed" | "nonGreen" => return c.colors & color_name_bit(&q[3..]) == 0,
            "inZoneBattlefield" | "OnBattlefield" => return ob.zone == Zone::Battlefield,
            _ => {}
        }
        if let Some(z) = q.strip_prefix("inZone") {
            return ob.zone.name() == z;
        }
        match q {
            "EquippedBy" | "EnchantedBy" | "AttachedBy" => return src.map(|s| self.objs[s].attached == Some(x)).unwrap_or(false),
            "equipped" => {
                for o in self.bf() {
                    if self.objs[o].attached == Some(x) && self.ch(o).subtypes.contains("equipment") {
                        return true;
                    }
                }
                return false;
            }
            "enchanted" => {
                for o in self.bf() {
                    if self.objs[o].attached == Some(x) && self.ch(o).subtypes.contains("aura") {
                        return true;
                    }
                }
                return false;
            }
            "modified" => return !ob.counters.is_empty() || self.battlefield.iter().any(|o| self.objs[*o].attached == Some(x)),
            "HasCounters" => return ob.counters.values().any(|v| *v > 0),
            "ThisTurnEntered" => return ob.entered_turn == self.turn,
            "wasCast" | "wasCastByYou" => return ob.was_cast,
            "wasCastFromYourHand" | "wasCastFromYourHandByYou" | "wasCastFromHand" => return ob.was_cast && ob.cast_from == Some(Zone::Hand),
            "!wasCastFromYourHand" => return !(ob.was_cast && ob.cast_from == Some(Zone::Hand)),
            "wasCastFromExile" => return ob.was_cast && ob.cast_from == Some(Zone::Exile),
            "wasCastFromGraveyard" => return ob.was_cast && ob.cast_from == Some(Zone::Graveyard),
            "kicked" => return ob.kicked > 0,
            "TopLibrary" => return ob.zone == Zone::Library && self.players[ob.owner].library.first() == Some(&x),
            "BottomLibrary" => return ob.zone == Zone::Library && self.players[ob.owner].library.last() == Some(&x),
            "ChosenType" | "IsNotChosenType" => {
                let t = src.and_then(|s| self.objs[s].chosen_s("type")).unwrap_or_default();
                let r = c.subtypes.contains(&t.to_lowercase()) || (c.all_creature_types && c.is(CREATURE));
                return if q == "ChosenType" { r } else { !r };
            }
            "NamedCard" => return src.map(|s| self.objs[s].chosen_s("name").as_deref() == Some(ob.name())).unwrap_or(false),
            _ => {}
        }
        if let Some(n) = q.strip_prefix("named") {
            return ob.name() == n;
        }
        if let Some(n) = q.strip_prefix("notnamed") {
            return ob.name() != n;
        }
        match q {
            "hasABasicLandType" => return BASIC_LAND.iter().any(|t| c.subtypes.contains(*t)),
            "ExiledWithSource" | "ExiledWithSourceLKI" => return src.is_some() && ob.exiled_with == src,
            "sharesNameWith" | "nonChosenCard" | "Imprinted" => return true,
            "DefenderCtrl" | "Defending" => return false,
            _ => {}
        }
        if q.starts_with("with") && !q.starts_with("without") {
            return kw_has(c, &q[4..]);
        }
        if let Some(k) = q.strip_prefix("without") {
            return !kw_has(c, k);
        }
        // (cmc|power|toughness|powerOrToughness|loyalty)(LT|LE|EQ|NE|GE|GT)(.+)
        for what in ["cmc", "power", "toughness", "powerOrToughness", "loyalty"] {
            if let Some(rest) = q.strip_prefix(what) {
                if rest.len() > 2 && is_op(&rest[..2]) {
                    let op = &rest[..2];
                    let val = &rest[2..];
                    let v = match what {
                        "cmc" => c.cmc,
                        "power" => c.power.unwrap_or(0),
                        "toughness" => c.toughness.unwrap_or(0),
                        "loyalty" => self.objs[x].counters.get("LOYALTY").copied().unwrap_or(0),
                        _ => c.power.unwrap_or(0).max(c.toughness.unwrap_or(0)),
                    };
                    let b = self.amount(val, ctx);
                    return cmp(v, op, b);
                }
            }
        }
        // counters_(LT|LE|EQ|NE|GE|GT)(\d+|X)_(\w+)
        if let Some(rest) = q.strip_prefix("counters_") {
            if rest.len() > 2 && is_op(&rest[..2]) {
                let op = &rest[..2];
                let r2 = &rest[2..];
                if let Some(i) = r2.find('_') {
                    let (val, kind) = (&r2[..i], &r2[i + 1..]);
                    let okv = val == "X" || (!val.is_empty() && val.bytes().all(|b| b.is_ascii_digit()));
                    let okk = !kind.is_empty() && kind.chars().all(|ch| ch.is_alphanumeric() || ch == '_');
                    if okv && okk {
                        let n = if kind != "ANY" {
                            self.objs[x].counters.get(kind).copied().unwrap_or(0)
                        } else {
                            self.objs[x].counters.values().sum()
                        };
                        let b = self.amount(val, ctx);
                        return cmp(n, op, b);
                    }
                }
            }
        }
        let h = q.to_lowercase();
        if let Some(rest) = h.strip_prefix("non") {
            return !self.head_ok(x, c, rest);
        }
        if is_card_type(&h) || is_supertype(&h) || h == "permanent" || h == "historic" {
            return self.head_ok(x, c, &h);
        }
        let first_upper = q.chars().next().map(|ch| ch.is_ascii_uppercase()).unwrap_or(false);
        if first_upper && q.chars().skip(1).all(|ch| ch.is_ascii_alphabetic() || ch == '\'' || ch == '-') {
            return self.head_ok(x, c, &h);
        }
        if matches!(
            q,
            "sameName" | "Attached" | "AttachedTo" | "notTriggeredCard" | "OwnedBy" | "ControlledBy" | "TriggeredCard" | "Enchanted" | "Equipped"
        ) {
            return true;
        }
        if q.starts_with("ControlledBy") || q.starts_with("OwnedBy") {
            return if q.contains("You") { self.objs[x].controller == me } else { self.objs[x].controller != me };
        }
        if q.starts_with("SharesColorWith") || q.starts_with("sharesCreatureTypeWith") || q.starts_with("SharesCreatureTypeWith") {
            return true;
        }
        if q.starts_with("NotDefined") || q.starts_with("Defined") {
            return true;
        }
        let n = self.src_name(src);
        self.flag(&n, &format!("filter {}", q));
        false
    }

    // ------------------------------------------------------------------ amounts
    pub fn amount(&mut self, v: &str, ctx: &Ctx) -> i64 {
        let mut v = v.trim();
        let mut sign = 1;
        if let Some(r) = v.strip_prefix('+') {
            v = r;
        } else if v.starts_with('-') && parse_int(v).is_none() {
            v = &v[1..];
            sign = -1;
        }
        if let Some(n) = parse_int(v) {
            return sign * n;
        }
        let sv = ctx.svars.borrow().get(v).cloned();
        if let Some(expr) = sv {
            return sign * self.count(&expr, ctx, 0);
        }
        if v == "X" {
            return sign * ctx.x;
        }
        if v.contains('$') {
            return sign * self.count(v, ctx, 0);
        }
        0
    }

    pub fn count(&mut self, expr: &str, ctx: &Ctx, depth: usize) -> i64 {
        if depth > 6 {
            return 0;
        }
        let mut mods: Vec<&str> = Vec::new();
        let mut head = expr;
        if expr.contains('/') {
            let parts: Vec<&str> = expr.split('/').collect();
            if parts.len() > 1 && is_mod_full(parts[parts.len() - 1]) {
                let mut n = parts.len();
                while n > 1 && is_mod_prefix(parts[n - 1]) {
                    n -= 1;
                }
                mods = parts[n..].to_vec();
                let cut: usize = parts[..n].iter().map(|s| s.len()).sum::<usize>() + (n - 1);
                head = &expr[..cut];
            }
        }
        let mut v = self.count_base(head, ctx, depth);
        for md in mods {
            let (name, arg) = match md.find('.') {
                Some(i) => (&md[..i], &md[i + 1..]),
                None => (md, ""),
            };
            let a = if arg.is_empty() { 0 } else { self.amount(arg, ctx) };
            match name {
                "Plus" => v += a,
                "Minus" => v -= a,
                "Times" => v *= a,
                "Twice" => v *= 2,
                "HalfDown" => v = v.div_euclid(2),
                "DivideEvenlyDown" => v = v.div_euclid(if a == 0 { 2 } else { a }),
                "HalfUp" => v = (v + 1).div_euclid(2),
                "LimitMax" => v = v.min(a),
                "LimitMin" => v = v.max(a),
                "Negative" => v = -v,
                "Mod" => v = v.rem_euclid(if a == 0 { 1 } else { a }),
                _ => {}
            }
        }
        v
    }

    fn count_base(&mut self, expr: &str, ctx: &Ctx, depth: usize) -> i64 {
        let me = ctx.me;
        let src = ctx.host.or(ctx.src);
        let (kind, rest) = match expr.find('$') {
            Some(i) => (&expr[..i], &expr[i + 1..]),
            None => (expr, ""),
        };
        match kind {
            "Number" => return rest.parse().unwrap_or(0),
            "SVar" => return self.amount(rest, ctx),
            "TriggerCount" => return ctx.trig.as_ref().map(|t| t.num(rest)).unwrap_or(0),
            "ReplaceCount" => return ctx.repl.as_ref().map(|r| r.num(rest)).unwrap_or(0),
            "PlayerCountOpponents" | "PlayerCountPlayers" | "PlayerCountDefinedYou" | "PlayerCountRemembered" | "PlayerCountPropertyYou" => {
                let players: Vec<Pid> = if kind == "PlayerCountOpponents" {
                    self.alive_opps()
                } else if kind.contains("You") {
                    vec![me]
                } else {
                    (0..self.players.len()).collect()
                };
                if rest == "Amount" {
                    return players.len() as i64;
                }
                if rest.starts_with("HighestValid") || rest.starts_with("LowestValid") {
                    return 0;
                }
                if rest.starts_with("HighestLifeTotal") {
                    return players.iter().map(|p| self.players[*p].life).max().unwrap_or(0);
                }
                if rest.starts_with("LifeTotal") {
                    return players.first().map(|p| self.players[*p].life).unwrap_or(0);
                }
                if rest.starts_with("CardsInHand") {
                    return if kind != "PlayerCountOpponents" {
                        players.iter().map(|p| self.players[*p].hand.len() as i64).sum()
                    } else {
                        0
                    };
                }
                if rest.starts_with("DamageThisTurn") || rest.starts_with("LifeLostThisTurn") {
                    return players.iter().map(|p| self.players[*p].life_lost_turn).sum();
                }
                return 0;
            }
            "Targeted" | "TargetedPlayer" | "TriggeredCard" | "TriggeredObject" | "Remembered" | "RememberedLKI" | "Sacrificed"
            | "ParentTargeted" | "Discarded" | "Imprinted" | "Exiled" | "TriggeredSpellAbility" | "TriggeredAttacker" | "Enchanted"
            | "Equipped" | "Defined" | "Milled" | "Revealed" | "TriggeredPlayer" | "TriggeredTarget" | "TriggeredCardLKICopy" | "Tapped"
            | "ChosenCard" | "Returned" | "Cloned" | "Created" | "Destroyed" => {
                let objs = self.lookup(kind, ctx);
                return self.obj_prop_sum(&objs, rest, ctx);
            }
            "SacCost" => return ctx.sac_cost.as_ref().map(|v| v.len() as i64).unwrap_or(0),
            "DiscardCost" => return 0,
            "ExiledCost" => return ctx.exiled_cost.as_ref().map(|v| v.len() as i64).unwrap_or(0),
            "TappedCost" => return ctx.tapped_cost.as_ref().map(|v| v.len() as i64).unwrap_or(0),
            "Count" => {}
            _ => return 0,
        }
        let r = rest;
        if r == "xPaid" || r == "xColorPaid" {
            if ctx.x != 0 {
                return ctx.x;
            }
            return src.map(|s| self.objs[s].xpaid).unwrap_or(0);
        }
        if let Some(k) = r.strip_prefix("CardCounters.") {
            return src.map(|s| self.objs[s].counters.get(k).copied().unwrap_or(0)).unwrap_or(0);
        }
        if let Some(after) = r.strip_prefix("Valid") {
            if let Some(sp) = after.find(' ') {
                let zpart = &after[..sp];
                let spec_all = &after[sp + 1..];
                let zones_ok = zpart.is_empty()
                    || zpart.split(',').all(|z| matches!(z, "Hand" | "Graveyard" | "Library" | "Exile" | "Stack" | "Command" | "Battlefield"));
                if zones_ok && !spec_all.is_empty() {
                    let zones = zones_of(if zpart.is_empty() { "Battlefield" } else { zpart });
                    let (spec, agg) = match spec_all.find('$') {
                        Some(i) => (&spec_all[..i], Some(&spec_all[i + 1..])),
                        None => (spec_all, None),
                    };
                    let mut objs = Vec::new();
                    for o in self.objects(&zones, None) {
                        let chx = if matches!(self.objs[o].zone, Zone::Battlefield | Zone::Stack) { None } else { Some(self.base_cached(o)) };
                        if self.match_rc(Ent::O(o), spec, ctx, chx) {
                            objs.push(o);
                        }
                    }
                    let Some(agg) = agg else { return objs.len() as i64 };
                    let chs: Vec<Rc<Chars>> = objs.iter().map(|o| self.ch_or_base(*o)).collect();
                    return match agg {
                        "GreatestCardPower" | "GreatestPower" => chs.iter().map(|c| c.power.unwrap_or(0)).max().unwrap_or(0),
                        "GreatestCardToughness" => chs.iter().map(|c| c.toughness.unwrap_or(0)).max().unwrap_or(0),
                        "GreatestCMC" | "GreatestCardManaCost" => chs.iter().map(|c| c.cmc).max().unwrap_or(0),
                        "CardPower" | "SumPower" => chs.iter().map(|c| c.power.unwrap_or(0)).sum(),
                        "CardToughness" | "SumToughness" => chs.iter().map(|c| c.toughness.unwrap_or(0)).sum(),
                        "CardManaCost" | "SumCMC" => chs.iter().map(|c| c.cmc).sum(),
                        "Colors" => chs.iter().fold(0u8, |a, c| a | c.colors).count_ones() as i64,
                        "DifferentCardNames" => chs.iter().map(|c| c.name.clone()).collect::<HashSet<_>>().len() as i64,
                        "CreatureType" | "DifferentCreatureTypes" => {
                            chs.iter().flat_map(|c| c.subtypes.iter().cloned()).collect::<HashSet<_>>().len() as i64
                        }
                        a if a.starts_with("CardCounters") => {
                            let k = a.split_once('.').map(|x| x.1).unwrap_or("P1P1");
                            objs.iter().map(|o| self.objs[*o].counters.get(k).copied().unwrap_or(0)).sum()
                        }
                        _ => objs.len() as i64,
                    };
                }
            }
        }
        // (\w+)\.(-?\w+)\.(-?\w+) with a known condition
        {
            let parts: Vec<&str> = r.split('.').collect();
            if parts.len() == 3 && is_word(parts[0]) && is_sword(parts[1]) && is_sword(parts[2]) && is_cond(parts[0]) {
                let ok = self.cond(parts[0], ctx);
                return self.amount(if ok { parts[1] } else { parts[2] }, ctx);
            }
        }
        if r.starts_with("TypeYouCtrl.") || r.starts_with("TypeOnBattlefield.") {
            let spec = r.split_once('.').unwrap().1;
            let onb = r.contains("OnBattlefield");
            let mut n = 0;
            for o in self.bf() {
                if (self.objs[o].controller == me || onb) && self.match_(Ent::O(o), spec, ctx) {
                    n += 1;
                }
            }
            return n;
        }
        match r {
            "YourLifeTotal" => return self.players[me].life,
            "YourStartingLife" => return self.players[me].start_life,
            "OppLifeTotal" | "OppGreatestLifeTotal" => return self.alive_opps().iter().map(|p| self.players[*p].life).max().unwrap_or(0),
            "InYourHand" | "CardsInYourHand" => return self.players[me].hand.len() as i64,
            "InYourYard" | "InYourGraveyard" => return self.players[me].graveyard.len() as i64,
            "InYourLibrary" => return self.players[me].library.len() as i64,
            _ => {}
        }
        if r.starts_with("Devotion") {
            let cols = r.split_once('.').map(|x| x.1).unwrap_or("");
            let mut want = 0u8;
            let splitter: Box<dyn Fn(char) -> bool> =
                if r.starts_with("DevotionDual") { Box::new(|ch| ch == '.') } else { Box::new(|ch| ch == '.' || ch == ',') };
            for xname in cols.split(|ch| splitter(ch)) {
                if xname.is_empty() {
                    continue;
                }
                let b = color_name_bit(xname);
                want |= if b != 0 { b } else if xname.len() == 1 { color_bit(xname.chars().next().unwrap()) } else { 0 };
            }
            let mut n = 0;
            for o in self.bf() {
                if self.objs[o].controller == me {
                    for s in self.ch(o).mana_cost.iter() {
                        if s.chars().any(|ch| color_bit(ch) & want != 0) {
                            n += 1;
                        }
                    }
                }
            }
            return n;
        }
        if r.starts_with("CardPower") {
            return src.map(|s| self.ch(s).power.unwrap_or(0)).unwrap_or(0);
        }
        if r.starts_with("CardToughness") {
            return src.map(|s| self.ch(s).toughness.unwrap_or(0)).unwrap_or(0);
        }
        if r.starts_with("CardManaCost") {
            return src.map(|s| self.ch(s).cmc).unwrap_or(0);
        }
        if matches!(r, "YouCastThisTurn" | "ThisTurnCast_Card.YouCtrl" | "SpellsCastThisTurn") {
            return self.spells_cast_turn;
        }
        if let Some(spec) = r.strip_prefix("ThisTurnCast_") {
            let mut n = 0;
            for o in self.cast_log.clone() {
                let b = self.base_cached(o);
                if self.match_with(Ent::O(o), spec, ctx, Some(&b)) {
                    n += 1;
                }
            }
            return n;
        }
        if r.starts_with("ThisTurnEntered_") {
            let parts: Vec<&str> = r.split('_').collect();
            let spec = parts[parts.len() - 1];
            let log = match parts.get(1) {
                Some(&"Battlefield") => self.entered_log.clone(),
                Some(&"Graveyard") => self.died_log.iter().copied().filter(|o| self.objs[*o].died_at == self.turn).collect(),
                _ => return 0,
            };
            let mut n = 0;
            for o in log {
                let b = self.base_cached(o);
                if self.match_with(Ent::O(o), spec, ctx, Some(&b)) {
                    n += 1;
                }
            }
            return n;
        }
        match r {
            "Kicked" | "TimesKicked" => return src.map(|s| self.objs[s].kicked).unwrap_or(0),
            "LifeYouGainedThisTurn" => return self.players[me].life_gained_turn,
            "AttackersDeclared" => return self.attackers_declared,
            "ColorsColorIdentity" | "ColorsCtrl" => return self.color_identity().count_ones() as i64,
            "Domain" => {
                let mut s = HashSet::new();
                for o in self.bf() {
                    if self.objs[o].controller == me {
                        for t in self.ch(o).subtypes.iter() {
                            if BASIC_LAND.contains(&t.as_str()) {
                                s.insert(t.clone());
                            }
                        }
                    }
                }
                return s.len() as i64;
            }
            "RememberedSize" => return src.map(|s| self.objs[s].remembered.len() as i64).unwrap_or(0),
            "ChosenNumber" => return src.and_then(|s| self.objs[s].chosen_i("number")).unwrap_or(0),
            _ => {}
        }
        if let Some(cr) = r.strip_prefix("Compare ") {
            // 'Compare X GE3.1.0'
            let mut it = cr.splitn(2, ' ');
            let a = it.next().unwrap_or("");
            let b = it.next().unwrap_or("");
            if b.len() > 2 && is_op(&b[..2]) {
                let op = &b[..2];
                let parts: Vec<&str> = b[2..].split('.').collect();
                if parts.len() == 3 {
                    let av = self.amount(a, ctx);
                    let bv = self.amount(parts[0], ctx);
                    let y: i64 = parts[1].parse().unwrap_or(0);
                    let nn: i64 = parts[2].parse().unwrap_or(0);
                    return if cmp(av, op, bv) { y } else { nn };
                }
            }
            return 0;
        }
        match r {
            "Monarch" => return 0,
            "TotalOppPoisonCounters" => return self.opps().map(|p| self.players[p].poison).sum(),
            "LifeOppsLostThisTurn" | "OppLifeLostThisTurn" => return self.opps().map(|p| self.players[p].life_lost_turn).sum(),
            "MaxOppDamageThisTurn" => return self.opps().map(|p| self.players[p].life_lost_turn).max().unwrap_or(0),
            "YouDrewThisTurn" => return self.players[me].drawn_turn,
            "TotalCommanderCastFromCommandZone" => return self.cmd_tax.values().sum(),
            "ResolvedThisTurn" => return 1,
            "CastTotalManaSpent" | "TotalManaSpent" => return src.map(|s| self.objs[s].paid_mana).unwrap_or(0),
            "Commander" | "CommanderCastFromCommandZone" => return 0,
            "StormCount" => return (self.spells_cast_turn - 1).max(0),
            _ => {}
        }
        if r.starts_with("YourCounters") {
            let k = r.replacen("YourCounters", "", 1).to_uppercase();
            return self.players[me].counters.get(&k).copied().unwrap_or(0);
        }
        if r.starts_with("TotalDamageThisTurn") || r == "YourDamageThisTurn" {
            return self.dmg_dealt_turn;
        }
        if r.starts_with("SumPower_") || r.starts_with("SumCMC") {
            let spec = r.split_once('_').map(|x| x.1).unwrap_or("Creature.YouCtrl");
            let pw = r.contains("Power");
            let mut n = 0;
            for o in self.bf() {
                if self.match_(Ent::O(o), spec, ctx) {
                    let ch = self.ch(o);
                    n += if pw { ch.power.unwrap_or(0) } else { ch.cmc };
                }
            }
            return n;
        }
        if r.starts_with("GreatestPower_") || r.starts_with("HighestPower") {
            let spec = r.split_once('_').map(|x| x.1).unwrap_or("Creature.YouCtrl");
            let mut best: Option<i64> = None;
            for o in self.bf() {
                if self.match_(Ent::O(o), spec, ctx) {
                    let v = self.ch(o).power.unwrap_or(0);
                    best = Some(best.map_or(v, |b| b.max(v)));
                }
            }
            return best.unwrap_or(0);
        }
        if let Some(spec) = r.strip_prefix("DifferentCardNames_") {
            let mut s = HashSet::new();
            for o in self.bf() {
                if self.match_(Ent::O(o), spec, ctx) {
                    s.insert(self.objs[o].name().to_string());
                }
            }
            return s.len() as i64;
        }
        let n = self.src_name(src);
        let first = r.split(' ').next().unwrap_or("");
        self.flag(&n, &format!("count {}", first));
        let _ = depth;
        0
    }

    fn lookup(&mut self, kind: &str, ctx: &Ctx) -> Vec<Ent> {
        let trig = ctx.trig.clone();
        match kind {
            "Targeted" | "ParentTargeted" => {
                let a: Vec<Ent> = ctx.targets.iter().flatten().filter(|t| matches!(t, Ent::O(_))).copied().collect();
                if !a.is_empty() {
                    return a;
                }
                ctx.parent_targets.iter().flatten().filter(|t| matches!(t, Ent::O(_))).copied().collect()
            }
            "TargetedPlayer" => ctx.targets.iter().flatten().filter(|t| matches!(t, Ent::P(_))).copied().collect(),
            "TriggeredCard" | "TriggeredObject" | "TriggeredCardLKICopy" | "TriggeredAttacker" | "TriggeredSpellAbility" => {
                let t = trig.as_ref().and_then(|t| t.card.or(t.attacker));
                t.map(|o| vec![Ent::O(o)]).unwrap_or_default()
            }
            "Remembered" | "RememberedLKI" => ctx.src.map(|s| self.objs[s].remembered.clone()).unwrap_or_default(),
            "Imprinted" => ctx.src.map(|s| self.objs[s].imprinted.clone()).unwrap_or_default(),
            "Sacrificed" => {
                let mut v: Vec<Ent> = ctx.sacrificed.iter().flatten().map(|o| Ent::O(*o)).collect();
                v.extend(ctx.sac_cost.iter().flatten().map(|o| Ent::O(*o)));
                v
            }
            "Discarded" => ctx.discarded.iter().flatten().map(|o| Ent::O(*o)).collect(),
            "Enchanted" | "Equipped" => {
                let a = ctx.src.and_then(|s| self.objs[s].attached);
                self.battlefield.iter().filter(|o| Some(**o) == a).map(|o| Ent::O(*o)).collect()
            }
            _ => vec![],
        }
    }

    fn obj_prop_sum(&mut self, objs: &[Ent], prop: &str, ctx: &Ctx) -> i64 {
        let mut n = 0;
        for e in objs {
            match *e {
                Ent::P(p) => {
                    if prop == "LifeTotal" {
                        n += self.players[p].life;
                    } else if prop == "CardsInHand" {
                        n += self.players[p].hand.len() as i64;
                    }
                }
                Ent::O(o) => {
                    let c = self.ch_or_base(o);
                    if prop.starts_with("CardPower") {
                        n += c.power.unwrap_or(0);
                    } else if prop.starts_with("CardToughness") {
                        n += c.toughness.unwrap_or(0);
                    } else if prop.starts_with("CardManaCost") {
                        n += c.cmc;
                    } else if prop.starts_with("CardCounters") {
                        let k = prop.split_once('.').map(|x| x.1).unwrap_or("P1P1");
                        n += self.objs[o].counters.get(k).copied().unwrap_or(0);
                    } else if prop == "Amount" {
                        n += 1;
                    } else if prop.starts_with("Valid") {
                        let spec = prop.split_once(' ').map(|x| x.1).unwrap_or("Card");
                        if self.match_with(Ent::O(o), spec, ctx, Some(&c)) {
                            n += 1;
                        }
                    } else if prop.starts_with("CardNumColors") {
                        n += c.colors.count_ones() as i64;
                    } else if prop.starts_with("CardNumTypes") {
                        n += c.types.count_ones() as i64;
                    }
                }
            }
        }
        n
    }

    pub fn color_identity(&self) -> u8 {
        let mut ci = 0u8;
        for &o in &self.players[0].command {
            if self.objs[o].commander {
                ci |= self.objs[o].cd.colors;
            }
        }
        if ci == 0 {
            31
        } else {
            ci
        }
    }

    // ------------------------------------------------------------------ defined objects and players
    pub fn defined(&mut self, spec: &str, ctx: &Ctx) -> Vec<Ent> {
        let me = ctx.me;
        let src = ctx.src;
        let trig = ctx.trig.clone();
        let mut out: Vec<Ent> = Vec::new();
        if spec.is_empty() {
            return out;
        }
        let tg_or_parent = |ctx: &Ctx| -> Vec<Ent> {
            match &ctx.targets {
                Some(t) if !t.is_empty() => t.clone(),
                _ => ctx.parent_targets.clone().unwrap_or_default(),
            }
        };
        let rem_of = |g: &Game, ctx: &Ctx| -> Vec<Ent> {
            match &ctx.remembered {
                Some(r) => r.borrow().clone(),
                None => src.map(|s| g.objs[s].remembered.clone()).unwrap_or_default(),
            }
        };
        for d in spec.split(" & ") {
            let d = d.trim();
            match d {
                "Self" | "CorrectedSelf" | "OriginalHost" | "Self.YouCtrl" | "Parent" => out.extend(src.map(Ent::O)),
                "You" | "Player.You" | "Spawner" | "Creator" => out.push(Ent::P(me)),
                "Opponent" | "Player.Opponent" | "Player.OpponentOf You" | "OppNonTeam" => out.extend(self.alive_opps().into_iter().map(Ent::P)),
                "Player" => out.extend((0..self.players.len()).filter(|p| !self.players[*p].lost).map(Ent::P)),
                "Targeted" | "ThisTargetedCard" | "ParentTarget" | "TargetedCard" | "TargetedLKICopy" => {
                    out.extend(tg_or_parent(ctx).into_iter().filter(|t| matches!(t, Ent::O(_))))
                }
                "TargetedPlayer" | "ParentTargetedPlayer" => out.extend(tg_or_parent(ctx).into_iter().filter(|t| matches!(t, Ent::P(_)))),
                "TargetedController" | "TargetedOwner" => {
                    for t in tg_or_parent(ctx) {
                        if let Ent::O(o) = t {
                            out.push(Ent::P(if d.ends_with("Controller") { self.objs[o].controller } else { self.objs[o].owner }));
                        }
                    }
                }
                "Enchanted" | "Equipped" | "AttachedTo" => {
                    let a = src.and_then(|s| self.objs[s].attached);
                    out.extend(self.battlefield.iter().filter(|o| a == Some(**o)).map(|o| Ent::O(*o)));
                }
                "EnchantedController" | "EquippedController" => {
                    let a = src.and_then(|s| self.objs[s].attached);
                    out.extend(self.battlefield.iter().filter(|o| a == Some(**o)).map(|o| Ent::P(self.objs[*o].controller)));
                }
                "Remembered" | "DirectRemembered" | "RememberedLKI" | "RememberedCard" => out.extend(rem_of(self, ctx)),
                "Imprinted" => out.extend(src.map(|s| self.objs[s].imprinted.clone()).unwrap_or_default()),
                "TriggeredCard" | "TriggeredCardLKICopy" | "TriggeredObject" | "TriggeredAttacker" | "TriggeredNewCardLKICopy" | "TriggeredSource"
                | "TriggeredSourceLKICopy" | "TriggeredCardController" => {
                    let t = trig.as_ref().and_then(|t| t.card.or(t.attacker).or(t.source));
                    if let Some(o) = t {
                        out.push(if d == "TriggeredCardController" { Ent::P(self.objs[o].controller) } else { Ent::O(o) });
                    }
                }
                "TriggeredPlayer" | "TriggeredActivator" | "TriggeredTarget" | "TriggeredDefendingPlayer" | "TriggeredAttackingPlayer" => {
                    let t = trig.as_ref().and_then(|t| t.player.or(t.activator).or(t.target).or(t.defending));
                    out.extend(t);
                }
                "Sacrificed" | "SacrificedCards" => {
                    out.extend(ctx.sacrificed.iter().flatten().map(|o| Ent::O(*o)));
                    out.extend(ctx.sac_cost.iter().flatten().map(|o| Ent::O(*o)));
                }
                "Discarded" => out.extend(ctx.discarded.iter().flatten().map(|o| Ent::O(*o))),
                "TopOfLibrary" => out.extend(self.players[me].library.first().map(|o| Ent::O(*o))),
                "ChosenCard" => {
                    if let Some(CV::O(c)) = src.and_then(|s| self.objs[s].chosen.get("card").cloned()) {
                        out.push(Ent::O(c));
                    }
                }
                "ReplacedCard" => {}
                "TriggeredAttackerLKICopy" | "TriggeredSources" | "TriggeredSourcesLKICopy" | "TriggeredObjectLKICopy" => {
                    let t = trig.as_ref().and_then(|t| t.attacker.or(t.source).or(t.card));
                    out.extend(t.map(Ent::O));
                }
                "TargetedAndYou" => {
                    out.extend(ctx.targets.iter().flatten().copied());
                    out.push(Ent::P(me));
                }
                "ThisTargetedPlayer" => out.extend(ctx.targets.iter().flatten().filter(|t| matches!(t, Ent::P(_))).copied()),
                "DelayTriggerRememberedLKI" | "DelayTriggerRemembered" => {
                    out.extend(ctx.remembered.as_ref().map(|r| r.borrow().clone()).unwrap_or_default())
                }
                "Player.attackedBySourceThisCombat" | "DefendingPlayer" | "Player.DefendingPlayer" => {
                    match src.and_then(|s| self.objs[s].defending) {
                        Some(p) => out.push(Ent::P(p)),
                        None => out.extend(self.alive_opps().into_iter().take(1).map(Ent::P)),
                    }
                }
                "ExiledWith" => {
                    for o in self.objects(&[Zone::Exile], None) {
                        if src.is_some() && self.objs[o].exiled_with == src {
                            out.push(Ent::O(o));
                        }
                    }
                }
                "Player.IsRemembered" | "Player.Opponent+IsRemembered" => {
                    for e in rem_of(self, ctx) {
                        if let Ent::P(p) = e {
                            if d == "Player.IsRemembered" || p != 0 {
                                out.push(e);
                            }
                        }
                    }
                }
                "TriggeredSourceController" => {
                    let t = trig.as_ref().and_then(|t| t.source.or(t.card));
                    out.extend(t.map(|o| Ent::P(self.objs[o].controller)));
                }
                "Player.Other" | "Player.NonActive" => out.extend((0..self.players.len()).filter(|p| *p != me && !self.players[*p].lost).map(Ent::P)),
                _ => {
                    if let Some(spec2) = d.strip_prefix("Valid ") {
                        for o in self.bf() {
                            if self.match_(Ent::O(o), spec2, ctx) {
                                out.push(Ent::O(o));
                            }
                        }
                    } else if d.starts_with("ValidGraveyard ") || d.starts_with("ValidHand ") || d.starts_with("ValidExile ") {
                        let (z, spec2) = d.split_once(' ').unwrap();
                        let zs = zones_of(&z[5..]);
                        for o in self.objects(&zs, None) {
                            if self.match_(Ent::O(o), spec2, ctx) {
                                out.push(Ent::O(o));
                            }
                        }
                    } else if d.starts_with("Targeted.") || d.starts_with("Remembered.") {
                        let (base, spec2) = d.split_once('.').unwrap();
                        for e in self.defined(base, ctx) {
                            if matches!(e, Ent::O(_)) && self.match_(e, spec2, ctx) {
                                out.push(e);
                            }
                        }
                    } else {
                        let n = self.src_name(src);
                        self.flag(&n, &format!("defined {}", d));
                    }
                }
            }
        }
        out
    }
}

// ============================================================================ helpers
pub fn chain_of(p: Params, sv: &SVars) -> Vec<Params> {
    chain_of_d(p, sv, 0)
}
fn chain_of_d(p: Params, sv: &SVars, depth: usize) -> Vec<Params> {
    let mut out = vec![p.clone()];
    if depth > 8 {
        return out;
    }
    if let Some(n) = p.get("SubAbility") {
        let body = sv.borrow().get(n).cloned();
        if let Some(b) = body {
            out.extend(chain_of_d(rparams(&b), sv, depth + 1));
        }
    }
    out
}

const COND_NAMES: [&str; 25] = [
    "Threshold", "Delirium", "Metalcraft", "Hellbent", "Kicked", "wasCastFromExile", "wasCastFromHand", "UrzaLands", "PromisedGift",
    "OptionalGenericCostPaid", "Raid", "Morbid", "Revolt", "Ferocious", "Domain", "Bargain", "Adamant", "Coven", "Descended", "Celebration",
    "Blessing", "wasCastFromGraveyard", "Landfall", "", "",
];
pub fn is_cond(c: &str) -> bool {
    !c.is_empty() && COND_NAMES.contains(&c)
}

fn is_word(s: &str) -> bool {
    !s.is_empty() && s.chars().all(|c| c.is_alphanumeric() || c == '_')
}
fn is_sword(s: &str) -> bool {
    is_word(s.strip_prefix('-').unwrap_or(s))
}

const MODS: [&str; 11] = ["Plus", "Minus", "Times", "Twice", "HalfDown", "HalfUp", "LimitMax", "LimitMin", "Negative", "DivideEvenlyDown", "Mod"];
fn is_mod_prefix(seg: &str) -> bool {
    MODS.iter().any(|m| seg.strip_prefix(m).map(|r| r.is_empty() || r.starts_with('.')).unwrap_or(false))
}
fn is_mod_full(seg: &str) -> bool {
    MODS.iter().any(|m| seg.strip_prefix(m).map(|r| r.is_empty() || (r.starts_with('.') && r.len() > 1)).unwrap_or(false))
}

pub fn is_op(s: &str) -> bool {
    matches!(s, "LT" | "LE" | "EQ" | "NE" | "GE" | "GT")
}

pub fn cmp(a: i64, op: &str, b: i64) -> bool {
    match op {
        "LT" => a < b,
        "LE" => a <= b,
        "EQ" => a == b,
        "NE" => a != b,
        "GE" => a >= b,
        "GT" => a > b,
        _ => false,
    }
}

pub fn compare(v: i64, spec: &str, g: &mut Game, ctx: &Ctx) -> bool {
    let spec = if spec.is_empty() { "GE1" } else { spec };
    if spec.len() > 2 && is_op(&spec[..2]) {
        let b = g.amount(&spec[2..], ctx);
        return cmp(v, &spec[..2], b);
    }
    true
}

fn has_layer(e: &EffView, layer: u8) -> bool {
    if e.pump.is_some() {
        return true;
    }
    let p = e.p.as_ref().unwrap();
    match layer {
        4 => {
            p.has("AddType")
                || p.has("RemoveType")
                || p.has("RemoveCardTypes")
                || p.has("AddAllCreatureTypes")
                || p.has("RemoveSubTypes")
                || p.has("RemoveCreatureTypes")
                || p.has("RemoveLandTypes")
        }
        5 => p.has("SetColor") || p.has("AddColor"),
        6 => {
            p.has("AddKeyword")
                || p.has("RemoveKeyword")
                || p.has("RemoveAllAbilities")
                || p.has("AddAbility")
                || p.has("AddTrigger")
                || p.has("AddStaticAbility")
                || p.has("AddHiddenKeyword")
                || p.has("AddSVar")
                || p.has("MayPlay")
        }
        71 => p.has("CharacteristicDefining"),
        72 => (p.has("SetPower") || p.has("SetToughness")) && !p.has("CharacteristicDefining"),
        73 => p.has("AddPower") || p.has("AddToughness"),
        _ => false,
    }
}

/// commas split alternatives, except inside 'namedX, the Y'
pub fn split_alts(spec: &str) -> Vec<&str> {
    if !spec.contains("named") {
        return spec.split(',').collect();
    }
    let mut out: Vec<&str> = Vec::new();
    let mut start: Option<usize> = None;
    let mut end = 0usize;
    let mut pos = 0usize;
    for part in spec.split(',') {
        let pstart = pos;
        pos += part.len() + 1;
        if let Some(s) = start {
            let cur = &spec[s..end];
            let last = cur.rsplit('.').next().unwrap_or("");
            if !cur.is_empty() && last.starts_with("named") && part.starts_with(' ') {
                end = pstart + part.len();
                continue;
            }
            if !cur.is_empty() {
                out.push(cur);
            }
        }
        start = Some(pstart);
        end = pstart + part.len();
    }
    if let Some(s) = start {
        if end > s {
            out.push(&spec[s..end]);
        }
    }
    out
}

pub fn split_props(props: &str) -> Vec<&str> {
    if props.is_empty() {
        return vec![];
    }
    if !props.contains("named") {
        return props.split('+').collect();
    }
    let mut out: Vec<&str> = Vec::new();
    let mut cur: Option<(usize, usize)> = None;
    let mut pos = 0usize;
    for p in props.split('+') {
        let ps = pos;
        pos += p.len() + 1;
        if let Some((s, e)) = cur {
            if props[s..e].starts_with("named") && p.starts_with(' ') {
                cur = Some((s, ps + p.len()));
                continue;
            }
            out.push(&props[s..e]);
        }
        cur = Some((ps, ps + p.len()));
    }
    if let Some((s, e)) = cur {
        out.push(&props[s..e]);
    }
    out
}
