"""Card and token definitions from Forge scripts.

Scripts are read from a Forge cardsfolder when GOLDFISH_FORGE points at one (development), otherwise from the
packed shards in data/forge/ (tools/forge_pack.py), fetched from the site in the browser.
"""

from __future__ import annotations

import glob
import json
import os
import re
import zlib

from .. import forge
from ..cards import norm

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SHARDS = 1024
_RAW: dict[str, str] = {}          # norm(name) -> script text
_TOK: dict[str, str] = {}          # token script name -> text
_LOADED: set = set()
_DEFS: dict[str, "CardDef | None"] = {}

SUPERTYPES = {"legendary", "basic", "snow", "world", "ongoing"}
CARD_TYPES = {"artifact", "battle", "creature", "enchantment", "instant", "kindred", "land", "planeswalker", "sorcery",
              "tribal", "conspiracy", "dungeon", "plane", "phenomenon", "scheme", "vanguard"}
COLOR_WORD = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}


def shard_of(name: str) -> int:
    return zlib.crc32(norm(name).encode()) % SHARDS


def _folder() -> str | None:
    f = os.environ.get("GOLDFISH_FORGE")
    return f if f and os.path.isdir(f) else None


_DESC = re.compile(r" \| (SpellDescription|TriggerDescription|StackDescription|Description|PrecostDesc|CostDesc|"
                   r"TgtPrompt|SelectPrompt|ChangeTypeDesc|ValidTgtsDesc|ValidDescription|AILogic|AITgts|AIPreference)\$[^|]*?(?= \||$)")


def strip(text: str) -> str:
    """Drop what the engine never reads: AI and deck hints, pictures, rules text and descriptions."""
    keep = []
    for ln in text.splitlines():
        if ln.startswith(("AI:", "DeckHas", "DeckHints", "DeckNeeds", "SVar:Pic", "SVar:AI", "SVar:PlayMain1", "ArtistName",
                          "SetInfo", "Oracle:", "SVar:NeedsToPlay", "SVar:HasAttackEffect", "SVar:HasCombatEffect",
                          "SVar:MustBeBlocked", "SVar:SacMe", "SVar:EndOfTurnLeavePlay", "SVar:NonStackingEffect")):
            continue
        keep.append(_DESC.sub("", ln))
    return "\n".join(keep)


def _load_folder(folder: str):
    if "folder" in _LOADED:
        return
    _LOADED.add("folder")
    for p in glob.glob(os.path.join(folder, "**", "*.txt"), recursive=True):
        try:
            t = open(p, encoding="utf-8").read()
        except OSError:
            continue
        m = re.search(r"^Name:(.*)$", t, re.M)
        if m:
            _RAW.setdefault(norm(m.group(1).strip()), t)
            names = re.findall(r"^Name:(.*)$", t, re.M)
            if len(names) > 1:
                _RAW.setdefault(norm(" // ".join(n.strip() for n in names)), t)
    tokdir = os.path.join(os.path.dirname(folder.rstrip("/")), "tokenscripts")
    for p in glob.glob(os.path.join(tokdir, "*.txt")):
        _TOK[os.path.basename(p)[:-4]] = open(p, encoding="utf-8").read()


def _load_shard(i: int):
    key = f"shard{i}"
    if key in _LOADED:
        return
    _LOADED.add(key)
    path = os.path.join(ROOT, "data", "forge", f"{i:04d}.json")
    data = None
    if os.path.exists(path):
        data = json.load(open(path))
    elif os.environ.get("GOLDFISH_SITE"):
        try:
            from ..net import fetch
            data = json.loads(fetch(os.environ["GOLDFISH_SITE"] + f"data/forge/{i:04d}.json"))
        except Exception:                                  # noqa: BLE001
            data = None
    for k, v in (data or {}).items():
        _RAW.setdefault(k, v)


def _load_tokens():
    if "tokens" in _LOADED:
        return
    _LOADED.add("tokens")
    path = os.path.join(ROOT, "data", "forge", "tokens.json")
    data = None
    if os.path.exists(path):
        data = json.load(open(path))
    elif os.environ.get("GOLDFISH_SITE"):
        try:
            from ..net import fetch
            data = json.loads(fetch(os.environ["GOLDFISH_SITE"] + "data/forge/tokens.json"))
        except Exception:                                  # noqa: BLE001
            data = None
    _TOK.update(data or {})


def script_text(name: str) -> str | None:
    f = _folder()
    if f:
        _load_folder(f)
    else:
        _load_shard(shard_of(name))
        if " // " in name:
            _load_shard(shard_of(name.split(" // ")[0]))
    return _RAW.get(norm(name)) or _RAW.get(norm(name.split(" // ")[0]))


def token_text(script: str) -> str | None:
    f = _folder()
    if f:
        _load_folder(f)
    else:
        _load_tokens()
    return _TOK.get(script)


def parse_mana_cost(mc: str) -> list[str]:
    """'2 R R' -> ['2', 'R', 'R']; 'X G' -> ['X', 'G']; 'no cost' -> []; hybrid 'W/U', phyrexian 'W/P', '2/W'."""
    if not mc or mc.strip() in ("no cost", ""):
        return []
    out = []
    for tok in mc.split():
        tok = tok.strip("{}")
        if re.fullmatch(r"\d+", tok):
            out += [tok]
        elif re.fullmatch(r"[WUBRGCSX]", tok):
            out.append(tok)
        elif re.fullmatch(r"[WUBRG]{2}", tok):          # Forge writes hybrid as 'WU'
            out.append(tok[0] + "/" + tok[1])
        elif re.fullmatch(r"[WUBRG]P", tok):            # phyrexian 'WP'
            out.append(tok[0] + "/P")
        elif re.fullmatch(r"2[WUBRG]", tok):
            out.append("2/" + tok[1])
        elif re.fullmatch(r"[WUBRG]{2}P", tok):
            out.append(tok[0] + "/" + tok[1] + "/P")
        else:
            out.append(tok)
    return out


def cmc_of(shards: list[str]) -> int:
    n = 0
    for s in shards:
        if s.isdigit():
            n += int(s)
        elif s == "X":
            continue
        elif s.startswith("2/"):
            n += 2
        else:
            n += 1
    return n


class CardDef:
    """One face of a card as printed: the rules engine derives everything else from these."""

    __slots__ = ("name", "types", "subtypes", "supertypes", "colors", "power", "toughness", "loyalty", "mana_cost",
                 "cmc", "keywords", "abilities", "triggers", "statics", "replacements", "svars", "oracle", "faces",
                 "alternate", "face", "text_power", "text_tough", "raw_face")

    def __init__(self, face: dict, faces: list[dict] | None = None, index: int = 0):
        self.raw_face = face
        self.name = face["name"]
        words = face["types"].split()
        self.supertypes = {w.lower() for w in words if w.lower() in SUPERTYPES}
        self.types = {w.lower() for w in words if w.lower() in CARD_TYPES}
        self.subtypes = {w.lower() for w in words if w.lower() not in SUPERTYPES and w.lower() not in CARD_TYPES}
        self.mana_cost = parse_mana_cost(face.get("mana_cost") or "")
        self.cmc = cmc_of(self.mana_cost)
        cols = set()
        if face.get("colors"):
            for c in face["colors"].split(","):
                c = c.strip().lower()
                if c in COLOR_WORD:
                    cols.add(COLOR_WORD[c])
                elif c == "multicolor":
                    cols |= set("WUBRG")
        else:
            for s in self.mana_cost:
                cols |= {ch for ch in s if ch in "WUBRG"}
        self.colors = frozenset(cols)
        self.power = self.toughness = None
        self.text_power = self.text_tough = None
        pt = face.get("pt")
        if pt and "/" in pt:
            p, t = pt.split("/", 1)
            self.text_power, self.text_tough = p, t
            self.power = int(p) if re.fullmatch(r"-?\d+", p) else 0
            self.toughness = int(t) if re.fullmatch(r"-?\d+", t) else 0
        self.loyalty = int(face["loyalty"]) if (face.get("loyalty") or "").isdigit() else None
        self.keywords = list(face["keywords"])
        self.abilities = face["abilities"]
        self.triggers = face["triggers"]
        self.statics = face["statics"]
        self.replacements = face["replacements"]
        self.svars = face["svars"]
        self.oracle = face.get("oracle", "")
        self.faces = faces or [face]
        self.alternate = (faces[0].get("alternate") if faces else None)
        self.face = index

    def is_type(self, t: str) -> bool:
        return t in self.types

    def __deepcopy__(self, memo):
        return self                                        # card definitions never change during a game

    def __copy__(self):
        return self

    def __repr__(self):
        return f"<CardDef {self.name}>"


def card_def(name: str) -> CardDef | None:
    key = norm(name)
    if key in _DEFS:
        return _DEFS[key]
    text = script_text(name)
    d = None
    if text:
        try:
            faces = forge.parse_script(text)
            d = CardDef(faces[0], faces, 0)
        except Exception:                                  # noqa: BLE001
            d = None
    _DEFS[key] = d
    return d


def face_def(cd: CardDef, i: int) -> CardDef:
    return CardDef(cd.faces[i], cd.faces, i)


_TOKDEFS: dict[str, CardDef | None] = {}
_TOKEN_RX = re.compile(r"^([wubrgc]+)_(\d+|x)_(\d+|x)_(.+)$")


def token_def(script: str) -> CardDef | None:
    if script in _TOKDEFS:
        return _TOKDEFS[script]
    text = token_text(script)
    d = None
    if text:
        try:
            d = CardDef(forge.parse_script(text)[0])
        except Exception:                                  # noqa: BLE001
            d = None
    if d is None:                                          # build it from the name: 'r_1_1_goblin_haste'
        m = _TOKEN_RX.match(script)
        if m:
            cols = {"w": "white", "u": "blue", "b": "black", "r": "red", "g": "green"}
            words = m.group(4).split("_")
            kws = [w.capitalize() for w in words if w in ("flying", "haste", "trample", "lifelink", "deathtouch",
                                                          "vigilance", "menace", "reach", "infect")]
            subs = [w.capitalize() for w in words if w.capitalize() not in kws and w not in ("a", "token")]
            face = {"name": " ".join(subs) + " Token", "types": "Creature " + " ".join(subs), "mana_cost": "no cost",
                    "pt": f"{m.group(2) if m.group(2) != 'x' else 0}/{m.group(3) if m.group(3) != 'x' else 0}",
                    "colors": ",".join(cols[c] for c in m.group(1) if c in cols), "keywords": kws, "abilities": [],
                    "triggers": [], "statics": [], "replacements": [], "svars": {}, "oracle": ""}
            d = CardDef(face)
    _TOKDEFS[script] = d
    return d


KW_SIMPLE = {"Flying", "Haste", "Trample", "Vigilance", "Lifelink", "Deathtouch", "Reach", "Menace", "First strike",
             "Double strike", "Defender", "Indestructible", "Hexproof", "Flash", "Infect", "Myriad", "Prowess", "Changeling"}


def from_card(card) -> CardDef:
    """A vanilla definition from Scryfall data, for cards Forge hasn't scripted yet: types, cost, P/T, keywords."""
    mc = re.findall(r"\{([^}]+)\}", (card.mana_cost or "").split(" // ")[0])
    parts = []
    for m in mc:
        parts.append(m.replace("/", "") if "/" in m and "P" not in m else m.replace("/", ""))
    pt = None
    if card.power is not None and card.toughness is not None:
        pt = f"{int(card.power)}/{int(card.toughness)}"
    kws = []
    for k in card.keywords or []:
        k2 = k if k not in ("First strike", "Double strike") else k.replace("strike", "Strike")
        if k in KW_SIMPLE or k2 in KW_SIMPLE:
            kws.append(k2)
    face = {"name": card.name, "types": card.type_line.split(" // ")[0].replace("—", " ").replace("  ", " "),
            "mana_cost": " ".join(parts) or "no cost", "pt": pt, "keywords": kws, "abilities": [], "triggers": [],
            "statics": [], "replacements": [], "svars": {}, "oracle": card.oracle or ""}
    d = CardDef(face)
    if "land" in d.types and card.produced:
        for col in card.produced:
            if col in "WUBRGC":
                d.abilities.append([{"_kind": "AB", "_api": "Mana", "Cost": "T", "Produced": col}])
    return d
