//! Forge card scripts parsed into plain data, card definitions, and the script registry
//! (Rust port of goldfish/forge.py `params`/`parse_script` and goldfish/rules/carddata.py).

use indexmap::IndexMap;
use std::cell::{Cell, RefCell};
use std::collections::{BTreeSet, HashMap};
use std::rc::Rc;

// ------------------------------------------------------------------ parsed script lines
thread_local! {
    static NEXT_PID: Cell<u64> = const { Cell::new(1) };
}

fn next_pid() -> u64 {
    NEXT_PID.with(|c| {
        let v = c.get();
        c.set(v + 1);
        v
    })
}

pub type SVars = Rc<RefCell<IndexMap<String, String>>>;
pub type Params = Rc<P>;
pub type Chain = Rc<Vec<Params>>;

pub fn new_svars() -> SVars {
    Rc::new(RefCell::new(IndexMap::new()))
}

/// One parsed script line (`AB$ Mana | Cost$ T | Produced$ R`), never changed after parsing.
pub struct P {
    pub kv: Vec<(String, String)>,
    pub exec: Option<Chain>,
    pub svars: Option<SVars>,
    pub id: u64,
}

impl P {
    pub fn new(kv: Vec<(String, String)>) -> P {
        P { kv, exec: None, svars: None, id: next_pid() }
    }
    pub fn from(pairs: &[(&str, &str)]) -> Params {
        Rc::new(P::new(pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect()))
    }
    #[inline]
    pub fn get(&self, k: &str) -> Option<&str> {
        for (a, b) in &self.kv {
            if a == k {
                return Some(b.as_str());
            }
        }
        None
    }
    /// `p.get(k) or ""`
    #[inline]
    pub fn s(&self, k: &str) -> &str {
        self.get(k).unwrap_or("")
    }
    /// `p.get(k, default)`: the default only when the key is missing
    #[inline]
    pub fn or<'a>(&'a self, k: &str, d: &'a str) -> &'a str {
        self.get(k).unwrap_or(d)
    }
    /// truthy: present and not empty
    #[inline]
    pub fn has(&self, k: &str) -> bool {
        matches!(self.get(k), Some(v) if !v.is_empty())
    }
    #[inline]
    pub fn is(&self, k: &str, v: &str) -> bool {
        self.get(k) == Some(v)
    }
    pub fn api(&self) -> &str {
        self.s("_api")
    }
    /// a copy with some keys set (Python `dict(p, K=V)`)
    pub fn with(&self, sets: &[(&str, &str)]) -> Params {
        let mut kv = self.kv.clone();
        for (k, v) in sets {
            if let Some(e) = kv.iter_mut().find(|(a, _)| a == k) {
                e.1 = v.to_string();
            } else {
                kv.push((k.to_string(), v.to_string()));
            }
        }
        Rc::new(P { kv, exec: self.exec.clone(), svars: self.svars.clone(), id: next_pid() })
    }
}

pub fn params(line: &str) -> P {
    let mut kv = Vec::new();
    for (i, part) in line.split(" | ").enumerate() {
        let part = part.trim();
        let Some(pos) = part.find('$') else { continue };
        let k = part[..pos].trim();
        let v = part[pos + 1..].trim();
        if i == 0 && matches!(k, "SP" | "AB" | "DB" | "ST") {
            kv.push(("_kind".to_string(), k.to_string()));
            kv.push(("_api".to_string(), v.to_string()));
        } else {
            kv.push((k.to_string(), v.to_string()));
        }
    }
    P::new(kv)
}

pub fn rparams(line: &str) -> Params {
    Rc::new(params(line))
}

pub struct Face {
    pub name: String,
    pub mana_cost: String,
    pub types: String,
    pub pt: Option<String>,
    pub colors: Option<String>,
    pub loyalty: Option<String>,
    pub defense: Option<String>,
    pub keywords: Vec<String>,
    pub abilities: Vec<Chain>,
    pub triggers: Vec<Params>,
    pub statics: Vec<Params>,
    pub replacements: Vec<Params>,
    pub svars: IndexMap<String, String>,
    pub alternate: Option<String>,
}

fn chain_of_sv(p: P, sv: &IndexMap<String, String>, depth: usize) -> Vec<Params> {
    let mut subs: Vec<P> = Vec::new();
    if depth < 8 {
        for key in ["SubAbility", "Execute"] {
            if let Some(n) = p.get(key) {
                if let Some(t) = sv.get(n) {
                    subs.push(params(t));
                }
            }
        }
        for ch in p.s("Choices").split(',') {
            if !ch.is_empty() {
                if let Some(t) = sv.get(ch) {
                    subs.push(params(t));
                }
            }
        }
    }
    let mut out = vec![Rc::new(p)];
    if depth < 8 {
        for s in subs {
            out.extend(chain_of_sv(s, sv, depth + 1));
        }
    }
    out
}

pub fn parse_script(text: &str) -> Vec<Rc<Face>> {
    struct Raw {
        f: Face,
        a: Vec<String>,
        t: Vec<String>,
        s: Vec<String>,
        r: Vec<String>,
    }
    fn new() -> Raw {
        Raw {
            f: Face {
                name: String::new(),
                mana_cost: String::new(),
                types: String::new(),
                pt: None,
                colors: None,
                loyalty: None,
                defense: None,
                keywords: vec![],
                abilities: vec![],
                triggers: vec![],
                statics: vec![],
                replacements: vec![],
                svars: IndexMap::new(),
                alternate: None,
            },
            a: vec![],
            t: vec![],
            s: vec![],
            r: vec![],
        }
    }
    let mut faces: Vec<Raw> = Vec::new();
    let mut cur = new();
    for line in text.lines() {
        let line = line.trim_end();
        if line.is_empty() {
            continue;
        }
        if line == "ALTERNATE" {
            faces.push(std::mem::replace(&mut cur, new()));
            continue;
        }
        let (key, val) = match line.find(':') {
            Some(i) => (&line[..i], &line[i + 1..]),
            None => (line, ""),
        };
        match key {
            "Name" => cur.f.name = val.to_string(),
            "ManaCost" => cur.f.mana_cost = val.to_string(),
            "Types" => cur.f.types = val.to_string(),
            "PT" => cur.f.pt = Some(val.to_string()),
            "Colors" => cur.f.colors = Some(val.to_string()),
            "Loyalty" => cur.f.loyalty = Some(val.to_string()),
            "Defense" => cur.f.defense = Some(val.to_string()),
            "K" => cur.f.keywords.push(val.to_string()),
            "A" => cur.a.push(val.to_string()),
            "T" => cur.t.push(val.to_string()),
            "S" => cur.s.push(val.to_string()),
            "R" => cur.r.push(val.to_string()),
            "SVar" => {
                let (n, v) = match val.find(':') {
                    Some(i) => (&val[..i], &val[i + 1..]),
                    None => (val, ""),
                };
                cur.f.svars.insert(n.to_string(), v.to_string());
            }
            "AlternateMode" => cur.f.alternate = Some(val.to_string()),
            _ => {}
        }
    }
    faces.push(cur);
    let mut out = Vec::new();
    for mut raw in faces {
        let sv = raw.f.svars.clone();
        raw.f.abilities = raw.a.iter().map(|x| Rc::new(chain_of_sv(params(x), &sv, 0))).collect();
        for x in &raw.t {
            let mut t = params(x);
            t.exec = Some(Rc::new(match t.get("Execute").and_then(|e| sv.get(e)) {
                Some(body) => chain_of_sv(params(body), &sv, 0),
                None => vec![],
            }));
            raw.f.triggers.push(Rc::new(t));
        }
        raw.f.statics = raw.s.iter().map(|x| rparams(x)).collect();
        for x in &raw.r {
            let mut r = params(x);
            r.exec = Some(Rc::new(match r.get("ReplaceWith").and_then(|e| sv.get(e)) {
                Some(body) => chain_of_sv(params(body), &sv, 0),
                None => vec![],
            }));
            raw.f.replacements.push(Rc::new(r));
        }
        out.push(Rc::new(raw.f));
    }
    out
}

// ------------------------------------------------------------------ types and colours
pub const CARD_TYPES: [&str; 16] = [
    "artifact", "battle", "creature", "enchantment", "instant", "kindred", "land", "planeswalker", "sorcery", "tribal",
    "conspiracy", "dungeon", "plane", "phenomenon", "scheme", "vanguard",
];
pub const SUPERTYPES: [&str; 5] = ["legendary", "basic", "snow", "world", "ongoing"];

pub const ARTIFACT: u32 = 1 << 0;
pub const BATTLE: u32 = 1 << 1;
pub const CREATURE: u32 = 1 << 2;
pub const ENCHANTMENT: u32 = 1 << 3;
pub const INSTANT: u32 = 1 << 4;
pub const LAND: u32 = 1 << 6;
pub const PLANESWALKER: u32 = 1 << 7;
pub const SORCERY: u32 = 1 << 8;
pub const PERMANENT_TYPES: u32 = ARTIFACT | CREATURE | ENCHANTMENT | LAND | PLANESWALKER | BATTLE;

pub const LEGENDARY: u32 = 1 << 0;
pub const BASIC: u32 = 1 << 1;
pub const SNOW: u32 = 1 << 2;

pub fn type_bit(t: &str) -> Option<u32> {
    CARD_TYPES.iter().position(|x| *x == t).map(|i| 1u32 << i)
}
pub fn super_bit(t: &str) -> Option<u32> {
    SUPERTYPES.iter().position(|x| *x == t).map(|i| 1u32 << i)
}
pub fn is_card_type(t: &str) -> bool {
    type_bit(t).is_some()
}
pub fn is_supertype(t: &str) -> bool {
    super_bit(t).is_some()
}

pub const COLORS: &str = "WUBRG";
pub fn color_bit(c: char) -> u8 {
    match c {
        'W' => 1,
        'U' => 2,
        'B' => 4,
        'R' => 8,
        'G' => 16,
        _ => 0,
    }
}
pub fn color_name_bit(n: &str) -> u8 {
    match n {
        "White" => 1,
        "Blue" => 2,
        "Black" => 4,
        "Red" => 8,
        "Green" => 16,
        _ => 0,
    }
}
/// Python `"".join(sorted(colors))`: alphabetical, so B G R U W
pub fn colors_sorted(c: u8) -> String {
    let mut s = String::new();
    for (ch, b) in [('B', 4u8), ('G', 16), ('R', 8), ('U', 2), ('W', 1)] {
        if c & b != 0 {
            s.push(ch);
        }
    }
    s
}
/// WUBRG order
pub fn colors_wubrg(c: u8) -> String {
    COLORS.chars().filter(|ch| c & color_bit(*ch) != 0).collect()
}

fn is_digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}
fn all_in(s: &str, set: &str) -> bool {
    s.chars().all(|c| set.contains(c))
}

pub fn parse_mana_cost(mc: &str) -> Vec<String> {
    let t = mc.trim();
    if mc.is_empty() || t == "no cost" || t.is_empty() {
        return vec![];
    }
    let mut out = Vec::new();
    for tok in mc.split_whitespace() {
        let tok = tok.trim_matches(|c| c == '{' || c == '}');
        let n = tok.chars().count();
        if is_digits(tok) {
            out.push(tok.to_string());
        } else if n == 1 && all_in(tok, "WUBRGCSX") {
            out.push(tok.to_string());
        } else if n == 2 && all_in(tok, "WUBRG") {
            let c: Vec<char> = tok.chars().collect();
            out.push(format!("{}/{}", c[0], c[1]));
        } else if n == 2 && all_in(&tok[..1], "WUBRG") && tok.ends_with('P') {
            out.push(format!("{}/P", &tok[..1]));
        } else if n == 2 && tok.starts_with('2') && all_in(&tok[1..], "WUBRG") {
            out.push(format!("2/{}", &tok[1..]));
        } else if n == 3 && all_in(&tok[..2], "WUBRG") && tok.ends_with('P') {
            let c: Vec<char> = tok.chars().collect();
            out.push(format!("{}/{}/P", c[0], c[1]));
        } else {
            out.push(tok.to_string());
        }
    }
    out
}

pub fn cmc_of(shards: &[String]) -> i64 {
    let mut n = 0;
    for s in shards {
        if is_digits(s) {
            n += s.parse::<i64>().unwrap_or(0);
        } else if s == "X" {
            continue;
        } else if s.starts_with("2/") {
            n += 2;
        } else {
            n += 1;
        }
    }
    n
}

pub fn parse_int(s: &str) -> Option<i64> {
    let t = s.strip_prefix('-').unwrap_or(s);
    if is_digits(t) {
        s.parse().ok()
    } else {
        None
    }
}

// ------------------------------------------------------------------ card definitions
pub struct CardDef {
    pub name: String,
    pub types: u32,
    pub supertypes: u32,
    pub subtypes: BTreeSet<String>,
    pub subtypes_rc: Rc<BTreeSet<String>>,
    pub keywords_rc: Rc<Vec<String>>,
    pub triggers_rc: Rc<Vec<Params>>,
    pub statics_rc: Rc<Vec<Params>>,
    pub replacements_rc: Rc<Vec<Params>>,
    pub mana_cost: Rc<Vec<String>>,
    pub cmc: i64,
    pub colors: u8,
    pub power: Option<i64>,
    pub toughness: Option<i64>,
    pub loyalty: Option<i64>,
    pub keywords: Vec<String>,
    pub abilities: RefCell<Vec<Chain>>,
    pub triggers: Vec<Params>,
    pub statics: Vec<Params>,
    pub replacements: Vec<Params>,
    pub svars: IndexMap<String, String>,
    pub faces: Rc<Vec<Rc<Face>>>,
    pub alternate: Option<String>,
    pub face: usize,
    pub defense: i64,
}

impl CardDef {
    pub fn new(face: &Rc<Face>, faces: Option<Rc<Vec<Rc<Face>>>>, index: usize) -> CardDef {
        let mut types = 0u32;
        let mut sup = 0u32;
        let mut subs = BTreeSet::new();
        for w in face.types.split_whitespace() {
            let l = w.to_lowercase();
            if let Some(b) = super_bit(&l) {
                sup |= b;
            } else if let Some(b) = type_bit(&l) {
                types |= b;
            } else {
                subs.insert(l);
            }
        }
        let mana_cost = parse_mana_cost(&face.mana_cost);
        let cmc = cmc_of(&mana_cost);
        let mut cols = 0u8;
        match face.colors.as_deref() {
            Some(cs) if !cs.is_empty() => {
                for c in cs.split(',') {
                    let c = c.trim().to_lowercase();
                    match c.as_str() {
                        "white" => cols |= 1,
                        "blue" => cols |= 2,
                        "black" => cols |= 4,
                        "red" => cols |= 8,
                        "green" => cols |= 16,
                        "multicolor" => cols |= 31,
                        _ => {}
                    }
                }
            }
            _ => {
                for s in &mana_cost {
                    for ch in s.chars() {
                        cols |= color_bit(ch);
                    }
                }
            }
        }
        let (mut power, mut toughness) = (None, None);
        if let Some(pt) = &face.pt {
            if let Some(i) = pt.find('/') {
                let (p, t) = (&pt[..i], &pt[i + 1..]);
                power = Some(parse_int(p).unwrap_or(0));
                toughness = Some(parse_int(t).unwrap_or(0));
            }
        }
        let loyalty = face.loyalty.as_deref().filter(|l| is_digits(l)).and_then(|l| l.parse().ok());
        let faces_v = faces.clone().unwrap_or_else(|| Rc::new(vec![face.clone()]));
        let alternate = faces.as_ref().and_then(|f| f[0].alternate.clone());
        CardDef {
            name: face.name.clone(),
            types,
            supertypes: sup,
            subtypes_rc: Rc::new(subs.clone()),
            keywords_rc: Rc::new(face.keywords.clone()),
            triggers_rc: Rc::new(face.triggers.clone()),
            statics_rc: Rc::new(face.statics.clone()),
            replacements_rc: Rc::new(face.replacements.clone()),
            subtypes: subs,
            mana_cost: Rc::new(mana_cost),
            cmc,
            colors: cols,
            power,
            toughness,
            loyalty,
            keywords: face.keywords.clone(),
            abilities: RefCell::new(face.abilities.clone()),
            triggers: face.triggers.clone(),
            statics: face.statics.clone(),
            replacements: face.replacements.clone(),
            svars: face.svars.clone(),
            faces: faces_v,
            alternate,
            face: index,
            defense: face.defense.as_deref().and_then(|d| d.parse().ok()).unwrap_or(0),
        }
    }
}

pub fn face_def(cd: &Rc<CardDef>, i: usize) -> Rc<CardDef> {
    Rc::new(CardDef::new(&cd.faces[i], Some(cd.faces.clone()), i))
}

// ------------------------------------------------------------------ names and the registry
pub fn norm(name: &str) -> String {
    let n = name.trim().replace('\u{2019}', "'").replace('\u{2018}', "'");
    // re.sub(r"\s*/{1,2}\s*", " // ", n)
    let mut out = String::new();
    let chars: Vec<char> = n.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        if chars[i] == '/' || (chars[i].is_whitespace() && {
            let mut j = i;
            while j < chars.len() && chars[j].is_whitespace() {
                j += 1;
            }
            j < chars.len() && chars[j] == '/'
        }) {
            // consume \s* /{1,2} \s*
            while i < chars.len() && chars[i].is_whitespace() {
                i += 1;
            }
            let mut k = 0;
            while i < chars.len() && chars[i] == '/' && k < 2 {
                i += 1;
                k += 1;
            }
            while i < chars.len() && chars[i].is_whitespace() {
                i += 1;
            }
            out.push_str(" // ");
            continue;
        }
        out.push(chars[i]);
        i += 1;
    }
    out.to_lowercase()
}

pub fn crc32(data: &[u8]) -> u32 {
    let mut crc = 0xffff_ffffu32;
    for &b in data {
        crc ^= b as u32;
        for _ in 0..8 {
            let m = (crc & 1).wrapping_neg();
            crc = (crc >> 1) ^ (0xedb8_8320 & m);
        }
    }
    !crc
}

pub const SHARDS: u32 = 1024;
pub fn shard_of(name: &str) -> u32 {
    crc32(norm(name).as_bytes()) % SHARDS
}

/// Vanilla card data for cards Forge hasn't scripted (from Scryfall, passed in by the caller).
#[derive(serde::Deserialize, Clone, Default)]
pub struct CardInfo {
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub type_line: String,
    #[serde(default)]
    pub mana_cost: String,
    #[serde(default)]
    pub power: Option<f64>,
    #[serde(default)]
    pub toughness: Option<f64>,
    #[serde(default)]
    pub keywords: Vec<String>,
    #[serde(default)]
    pub produced: Vec<String>,
}

#[derive(Default)]
pub struct Registry {
    pub raw: HashMap<String, String>,
    pub tok: HashMap<String, String>,
    pub defs: HashMap<String, Option<Rc<CardDef>>>,
    pub tokdefs: HashMap<String, Option<Rc<CardDef>>>,
    pub root: Option<String>,
    pub loaded: std::collections::HashSet<u32>,
    pub tokens_loaded: bool,
}

thread_local! {
    pub static REG: RefCell<Registry> = RefCell::new(Registry::default());
}

pub fn set_root(root: &str) {
    REG.with(|r| r.borrow_mut().root = Some(root.to_string()));
}

pub fn add_script(name: &str, text: &str) {
    REG.with(|r| {
        r.borrow_mut().raw.entry(norm(name)).or_insert_with(|| text.to_string());
    });
}

pub fn add_tokens_json(js: &str) {
    if let Ok(m) = serde_json::from_str::<HashMap<String, String>>(js) {
        REG.with(|r| {
            let mut r = r.borrow_mut();
            r.tok.extend(m);
            r.tokens_loaded = true;
        });
    }
}

fn load_shard(i: u32) {
    let root = REG.with(|r| {
        let mut r = r.borrow_mut();
        if r.loaded.contains(&i) {
            return None;
        }
        r.loaded.insert(i);
        r.root.clone()
    });
    if let Some(root) = root {
        let path = format!("{}/data/forge/{:04}.json", root, i);
        if let Ok(s) = std::fs::read_to_string(&path) {
            if let Ok(m) = serde_json::from_str::<HashMap<String, String>>(&s) {
                REG.with(|r| {
                    let mut r = r.borrow_mut();
                    for (k, v) in m {
                        r.raw.entry(k).or_insert(v);
                    }
                });
            }
        }
    }
}

fn load_tokens() {
    let root = REG.with(|r| {
        let mut r = r.borrow_mut();
        if r.tokens_loaded {
            return None;
        }
        r.tokens_loaded = true;
        r.root.clone()
    });
    if let Some(root) = root {
        if let Ok(s) = std::fs::read_to_string(format!("{}/data/forge/tokens.json", root)) {
            add_tokens_json(&s);
        }
    }
}

pub fn script_text(name: &str) -> Option<String> {
    load_shard(shard_of(name));
    if name.contains(" // ") {
        load_shard(shard_of(name.split(" // ").next().unwrap_or("")));
    }
    REG.with(|r| {
        let r = r.borrow();
        r.raw
            .get(&norm(name))
            .or_else(|| r.raw.get(&norm(name.split(" // ").next().unwrap_or(""))))
            .cloned()
    })
}

pub fn card_def(name: &str) -> Option<Rc<CardDef>> {
    let key = norm(name);
    if let Some(d) = REG.with(|r| r.borrow().defs.get(&key).cloned()) {
        return d;
    }
    let d = script_text(name).and_then(|t| {
        let faces = parse_script(&t);
        if faces.is_empty() {
            return None;
        }
        let fv = Rc::new(faces);
        Some(Rc::new(CardDef::new(&fv[0].clone(), Some(fv), 0)))
    });
    REG.with(|r| r.borrow_mut().defs.insert(key, d.clone()));
    d
}

fn simple_face(name: String, types: String, mana_cost: String, pt: Option<String>, colors: Option<String>, keywords: Vec<String>) -> Rc<Face> {
    Rc::new(Face {
        name,
        mana_cost,
        types,
        pt,
        colors,
        loyalty: None,
        defense: None,
        keywords,
        abilities: vec![],
        triggers: vec![],
        statics: vec![],
        replacements: vec![],
        svars: IndexMap::new(),
        alternate: None,
    })
}

pub fn token_def(script: &str) -> Option<Rc<CardDef>> {
    if let Some(d) = REG.with(|r| r.borrow().tokdefs.get(script).cloned()) {
        return d;
    }
    load_tokens();
    let text = REG.with(|r| r.borrow().tok.get(script).cloned());
    let mut d = text.and_then(|t| {
        let faces = parse_script(&t);
        faces.first().map(|f| Rc::new(CardDef::new(f, None, 0)))
    });
    if d.is_none() {
        // build it from the name: 'r_1_1_goblin_haste'
        let parts: Vec<&str> = script.splitn(4, '_').collect();
        if parts.len() == 4
            && !parts[0].is_empty()
            && parts[0].chars().all(|c| "wubrgc".contains(c))
            && (is_digits(parts[1]) || parts[1] == "x")
            && (is_digits(parts[2]) || parts[2] == "x")
            && !parts[3].is_empty()
        {
            let cols: Vec<&str> = parts[0]
                .chars()
                .filter_map(|c| match c {
                    'w' => Some("white"),
                    'u' => Some("blue"),
                    'b' => Some("black"),
                    'r' => Some("red"),
                    'g' => Some("green"),
                    _ => None,
                })
                .collect();
            let words: Vec<&str> = parts[3].split('_').collect();
            let kwset = ["flying", "haste", "trample", "lifelink", "deathtouch", "vigilance", "menace", "reach", "infect"];
            let cap = |w: &str| {
                let mut c = w.chars();
                match c.next() {
                    Some(f) => f.to_uppercase().collect::<String>() + &c.as_str().to_lowercase(),
                    None => String::new(),
                }
            };
            let kws: Vec<String> = words.iter().filter(|w| kwset.contains(w)).map(|w| cap(w)).collect();
            let subs: Vec<String> = words
                .iter()
                .filter(|w| !kws.contains(&cap(w)) && **w != "a" && **w != "token")
                .map(|w| cap(w))
                .collect();
            let p = if parts[1] == "x" { "0" } else { parts[1] };
            let t = if parts[2] == "x" { "0" } else { parts[2] };
            let face = simple_face(
                format!("{} Token", subs.join(" ")),
                format!("Creature {}", subs.join(" ")),
                "no cost".into(),
                Some(format!("{}/{}", p, t)),
                Some(cols.join(",")),
                kws,
            );
            d = Some(Rc::new(CardDef::new(&face, None, 0)));
        }
    }
    REG.with(|r| r.borrow_mut().tokdefs.insert(script.to_string(), d.clone()));
    d
}

pub fn vanilla(name: &str) -> Rc<CardDef> {
    let face = simple_face(name.to_string(), "Card".into(), String::new(), None, None, vec![]);
    Rc::new(CardDef::new(&face, None, 0))
}

const KW_SIMPLE: [&str; 18] = [
    "Flying", "Haste", "Trample", "Vigilance", "Lifelink", "Deathtouch", "Reach", "Menace", "First strike", "Double strike",
    "Defender", "Indestructible", "Hexproof", "Flash", "Infect", "Myriad", "Prowess", "Changeling",
];

pub fn from_card(card: &CardInfo) -> Rc<CardDef> {
    let first = card.mana_cost.split(" // ").next().unwrap_or("");
    let mut parts = Vec::new();
    let mut rest = first;
    while let Some(a) = rest.find('{') {
        let Some(b) = rest[a..].find('}') else { break };
        let m = &rest[a + 1..a + b];
        parts.push(m.replace('/', ""));
        rest = &rest[a + b + 1..];
    }
    let pt = match (card.power, card.toughness) {
        (Some(p), Some(t)) => Some(format!("{}/{}", p as i64, t as i64)),
        _ => None,
    };
    let mut kws = Vec::new();
    for k in card.keywords.iter() {
        let k2 = if k == "First strike" || k == "Double strike" { k.replace("strike", "Strike") } else { k.clone() };
        if KW_SIMPLE.contains(&k.as_str()) || KW_SIMPLE.contains(&k2.as_str()) {
            kws.push(k2);
        }
    }
    let types = card.type_line.split(" // ").next().unwrap_or("").replace('\u{2014}', " ").replace("  ", " ");
    let mc = if parts.is_empty() { "no cost".to_string() } else { parts.join(" ") };
    let face = simple_face(card.name.clone(), types, mc, pt, None, kws);
    let d = CardDef::new(&face, None, 0);
    if d.types & LAND != 0 {
        for col in &card.produced {
            if col.len() == 1 && "WUBRGC".contains(col.as_str()) {
                d.abilities
                    .borrow_mut()
                    .push(Rc::new(vec![P::from(&[("_kind", "AB"), ("_api", "Mana"), ("Cost", "T"), ("Produced", col)])]));
            }
        }
    }
    Rc::new(d)
}

// ------------------------------------------------------------------ a fast hasher for small keys
#[derive(Default, Clone, Copy)]
pub struct Fx(u64);
impl std::hash::Hasher for Fx {
    #[inline]
    fn finish(&self) -> u64 {
        self.0
    }
    #[inline]
    fn write(&mut self, bytes: &[u8]) {
        for chunk in bytes.chunks(8) {
            let mut b = [0u8; 8];
            b[..chunk.len()].copy_from_slice(chunk);
            self.write_u64(u64::from_le_bytes(b));
        }
    }
    #[inline]
    fn write_u64(&mut self, i: u64) {
        self.0 = (self.0.rotate_left(5) ^ i).wrapping_mul(0x51_7c_c1_b7_27_22_0a_95);
    }
    #[inline]
    fn write_usize(&mut self, i: usize) {
        self.write_u64(i as u64);
    }
    #[inline]
    fn write_u8(&mut self, i: u8) {
        self.write_u64(i as u64);
    }
}
pub type FxBuild = std::hash::BuildHasherDefault<Fx>;
pub type FxMap<K, V> = std::collections::HashMap<K, V, FxBuild>;
pub type FxSet<K> = std::collections::HashSet<K, FxBuild>;
