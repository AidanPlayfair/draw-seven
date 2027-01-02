"""Forge card scripts (https://github.com/Card-Forge/forge, forge-gui/res/cardsfolder, GPL-3) parsed into
plain data, and translated into the simulator's card effects (see battle.py).

A script is a list of `Key:Value` lines. The ones used here:

  Name, ManaCost, Types, PT, K (keyword), A (spell or activated ability), T (trigger), S (static),
  R (replacement), SVar:NAME:VALUE (sub-abilities and counts), AlternateMode + ALTERNATE (other faces)

An ability line is `SP$ Effect | Param$ Value | ...` (spell), `AB$ Effect | Cost$ ... | ...` (activated),
or `DB$ Effect | ...` (a sub-ability, usually in an SVar). SubAbility$ and Execute$ name SVars.
"""

from __future__ import annotations

import glob
import os
import re


class P(dict):
    """A parsed script line. Never changed after parsing, so copies of a game share it."""
    __slots__ = ()

    def __deepcopy__(self, memo):
        return self

    def __copy__(self):
        return self


def params(line: str) -> dict:
    """'AB$ Mana | Cost$ T | Produced$ R' -> {'_kind': 'AB', '_api': 'Mana', 'Cost': 'T', 'Produced': 'R'}."""
    out = P()
    for i, part in enumerate(line.split(" | ")):
        part = part.strip()
        if "$" not in part:
            continue
        k, _, v = part.partition("$")
        k, v = k.strip(), v.strip()
        if i == 0 and k in ("SP", "AB", "DB", "ST"):
            out["_kind"], out["_api"] = k, v
        else:
            out[k] = v
    return out


def parse_script(text: str) -> list[dict]:
    """Faces of one card script, each {name, mana_cost, types, pt, keywords, abilities, triggers, statics,
    replacements, svars, oracle}. Triggers carry their executed ability chain under 'exec'."""
    faces, cur = [], None

    def new():
        return {"name": "", "mana_cost": "", "types": "", "pt": None, "keywords": [], "abilities": [], "triggers": [],
                "statics": [], "replacements": [], "svars": {}, "oracle": "", "raw": {"A": [], "T": [], "S": [], "R": []}}
    cur = new()
    for line in text.splitlines():
        line = line.rstrip()
        if not line:
            continue
        if line == "ALTERNATE":
            faces.append(cur)
            cur = new()
            continue
        key, _, val = line.partition(":")
        if key == "Name":
            cur["name"] = val
        elif key == "ManaCost":
            cur["mana_cost"] = val
        elif key == "Types":
            cur["types"] = val
        elif key == "PT":
            cur["pt"] = val
        elif key == "Colors":
            cur["colors"] = val
        elif key == "Loyalty":
            cur["loyalty"] = val
        elif key == "Defense":
            cur["defense"] = val
        elif key == "K":
            cur["keywords"].append(val)
        elif key in ("A", "T", "S", "R"):
            cur["raw"][key].append(val)
        elif key == "SVar":
            n, _, v = val.partition(":")
            cur["svars"][n] = v
        elif key == "Oracle":
            cur["oracle"] = val.replace("\\n", "\n")
        elif key == "AlternateMode":
            cur["alternate"] = val
        elif key == "Text":
            cur["text"] = val
    faces.append(cur)
    for f in faces:
        sv = f["svars"]

        def chain(p, depth=0):
            """An ability and everything it leads to (SubAbility$, Execute$ of nested triggers)."""
            out = [p]
            if depth >= 8:
                return out
            for key in ("SubAbility", "Execute"):           # Execute: ImmediateTrigger / DelayedTrigger bodies
                sub = p.get(key)
                if sub and sub in sv:
                    out += chain(params(sv[sub]), depth + 1)
            for ch in (p.get("Choices") or "").split(","):  # Charm modes
                if ch and ch in sv:
                    out += chain(params(sv[ch]), depth + 1)
            return out
        f["abilities"] = [chain(params(x)) for x in f["raw"]["A"]]
        for x in f["raw"]["T"]:
            t = params(x)
            ex = t.get("Execute")
            t["exec"] = chain(params(sv[ex])) if ex and ex in sv else []
            f["triggers"].append(t)
        f["statics"] = [params(x) for x in f["raw"]["S"]]
        for x in f["raw"]["R"]:
            r = params(x)
            ex = r.get("ReplaceWith")
            r["exec"] = chain(params(sv[ex])) if ex and ex in sv else []
            f["replacements"].append(r)
        del f["raw"]
    return faces


def load_folder(folder: str) -> dict[str, list[dict]]:
    """Every script under a cardsfolder: card name -> faces (also indexed by each face's name)."""
    out = {}
    for p in glob.glob(os.path.join(folder, "**", "*.txt"), recursive=True):
        try:
            faces = parse_script(open(p, encoding="utf-8").read())
        except Exception:                                  # noqa: BLE001  a malformed script: skip it
            continue
        if not faces or not faces[0]["name"]:
            continue
        full = " // ".join(f["name"] for f in faces) if len(faces) > 1 and faces[0].get("alternate") in ("Split", "Modal", "DoubleFaced", "Adventure", "Omen", "Flip") else faces[0]["name"]
        out[full] = faces
        out.setdefault(faces[0]["name"], faces)
    return out


# --------------------------------------------------------------------------- numbers and filters
WORD = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}


def amount(v, svars: dict | None = None, x_guess: float = 3.0):
    """A Forge amount: '3', 'X' (an SVar like Count$xPaid or Count$CardCounters.CHARGE) -> number or a tag."""
    if v is None:
        return None
    v = str(v).strip()
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    if svars and v in svars:
        s = svars[v]
        if s.startswith("Number$"):
            try:
                return int(s.split("$", 1)[1])
            except ValueError:
                return x_guess
        if "xPaid" in s:
            return "x"
        if "CardCounters" in s:
            return "counters"
        return "count"
    return "count"


COLORS = {"white": "white", "blue": "blue", "black": "black", "red": "red", "green": "green", "multicolor": "multicolored",
          "multicolored": "multicolored", "colorless": "colorless"}
CARD_TYPES = {"artifact", "enchantment", "legendary", "creature", "snow", "historic"}
NOT_KINDS = {"permanent", "samename", "sharescreaturetypewith", "ischosentype", "card", "token", "attacking", "tapped",
             "untapped", "withflying", "nottriggeredcard", "other", "self", "namedcard", "chosentype", "chosencolor"}


def valid_kind(change_type: str) -> dict:
    """'Creature.Goblin+YouCtrl', 'Creature.cmcLE3', 'Creature.cmcEQX' -> {'kind': 'goblin', 'mv': 3 or 'x'}.
    Alternatives ('Creature.Red,Creature.Artifact', Purphoros) give 'red|artifact'; if any alternative is
    unrestricted, so is the effect."""
    alts = []
    for alt in change_type.split(","):
        out = {}
        parts = alt.split(".")
        base = parts[0].lower()
        for q in ".".join(parts[1:]).split("+") if len(parts) > 1 else []:
            ql = q.lower()
            m = re.match(r"cmc(le|lt|eq)(\w+)", ql)
            if m:
                n = m.group(2)
                val = int(n) if n.isdigit() else n
                if m.group(1) == "lt" and isinstance(val, int):
                    val -= 1
                out["mv"] = val
            elif ql in ("youctrl", "youown", "nontoken", "other", "token"):
                continue
            elif ql in COLORS or ql in CARD_TYPES or (re.fullmatch(r"[a-z]+", ql) and not ql.startswith("non")
                                                     and ql not in NOT_KINDS):
                out["kind"] = COLORS.get(ql, ql)
        if base in CARD_TYPES and base != "creature":
            out.setdefault("kind", base)
        alts.append(out)
    if not alts:
        return {}
    out = dict(alts[0])
    if len(alts) > 1:
        kinds = [a.get("kind") for a in alts]
        if all(kinds):
            out["kind"] = "|".join(dict.fromkeys(kinds))
        else:
            out.pop("kind", None)
        mvs = [a.get("mv") for a in alts]
        if not all(isinstance(v, int) for v in mvs) and not all(v == mvs[0] for v in mvs):
            out.pop("mv", None)
        elif all(isinstance(v, int) for v in mvs):
            out["mv"] = max(mvs)
    return out


# --------------------------------------------------------------------------- translation
def _chains(face):
    """(context, chain) for every ability: context is 'spell', 'activated' or the trigger's params."""
    for ch in face["abilities"]:
        yield ("spell" if ch and ch[0].get("_kind") == "SP" else "activated"), ch
    for t in face["triggers"]:
        if t["exec"]:
            yield t, t["exec"]


def _when(ctx, face) -> str | None:
    """Simulator timing of an ability: now / activated / upkeep / end / combat / attack / hit / cast / opp_cast / landfall."""
    if ctx == "spell":
        return "now"
    if ctx == "activated":
        return "activated"
    m = ctx.get("Mode")
    vc = ctx.get("ValidCard", "")
    if m == "ChangesZone" and ctx.get("Destination") == "Battlefield":
        if vc.startswith("Card.Self") or vc == "Card.Self":
            return "now"
        if vc.startswith("Land") and "YouCtrl" in vc:
            return "landfall"
        return None
    if m == "Phase":
        ph = ctx.get("Phase", "")
        mine = "You" in ctx.get("ValidPlayer", "You")
        if not mine:
            return None
        return {"Upkeep": "upkeep", "End of Turn": "end", "BeginCombat": "combat", "Draw": "upkeep",
                "Main2": "end", "Main1": "upkeep"}.get(ph)
    if m in ("Attacks",) and vc.startswith("Card.Self"):
        return "attack"
    if m == "AttackersDeclared" and "You" in ctx.get("AttackingPlayer", "You"):
        return "attack"
    if m in ("DamageDone", "DamageDoneOnce") and ctx.get("ValidSource", "").startswith("Card.Self") and \
            ("Player" in ctx.get("ValidTarget", "") or "Opponent" in ctx.get("ValidTarget", "")):
        return "hit"
    if m == "SpellCast":
        who = ctx.get("ValidActivatingPlayer", "You")
        return "cast" if who == "You" else ("opp_cast" if "Opponent" in who else None)
    return None


_TOKEN_RX = re.compile(r"^([wubrgc]+)_(\d+|x)_(\d+|x)_(.+)$")


def _token_shape(script: str):
    """'r_5_5_dragon_flying' -> (5.0, 5.0, 'red dragon', {'flying'}); None for non-creature tokens (treasure, clue)."""
    m = _TOKEN_RX.match(script or "")
    if not m:
        return None
    cols = {"w": "white", "u": "blue", "b": "black", "r": "red", "g": "green", "c": "colorless"}
    p = 3.0 if m.group(2) == "x" else float(m.group(2))
    t = 3.0 if m.group(3) == "x" else float(m.group(3))
    words = m.group(4).split("_")
    kws = {w for w in words if w in ("flying", "haste", "trample", "lifelink", "deathtouch", "infect", "vigilance", "menace")}
    types = " ".join([cols.get(c, "") for c in m.group(1)] + [w for w in words if w not in kws and w != "a"]).strip()
    return p, t, types, kws


def translate(faces: list[dict]) -> dict:
    """Simulator effects Forge knows exactly, for the categories Forge is trusted on: 'cheat' and 'tokens'.
    A key missing from the result means Forge says the card doesn't do that."""
    f = faces[0]
    sv = f["svars"]
    out = {}
    tokens = []
    for ctx, ch in _chains(f):
        when = _when(ctx, f)
        cond = ctx if isinstance(ctx, dict) else {}
        for p in ch:
            api = p.get("_api")
            if api == "ChangeZone" and p.get("Destination") == "Battlefield" and p.get("Origin") in ("Hand", "Graveyard", "Library") \
                    and p.get("Defined") not in ("Self", "CorrectedSelf") and p.get("GainControl") != "Opponent":
                ctype = p.get("ChangeType") or p.get("ValidTgts") or ""
                if "Creature" not in ctype and "Permanent" not in ctype:
                    continue
                if "Opp" in ctype or "OppOwn" in ctype or "OppCtrl" in ctype:
                    continue
                if p.get("Origin") == "Library" and (f["svars"].get("X") and "Count$" in f["svars"].get("X", "") and "cmcEQX" in ctype):
                    continue
                c = {"from": p["Origin"].lower(), "repeat": when not in (None, "now") and p["Origin"] == "Hand"}
                c.update(valid_kind(ctype))
                if c.get("mv") in ("x", "X"):
                    xs = sv.get("X", "")
                    c["mv"] = "counters" if ("CardCounters" in xs or "SubCounter<X" in (p.get("Cost") or "")) else ("lt_attacker" if "Triggered" in xs and "cmcLT" in ctype else None)
                    if c["mv"] is None:
                        del c["mv"]
                eot = (p.get("AtEOT") or "").lower()
                if eot in ("sacrifice", "exile"):
                    c["leaves"] = "sac"
                elif eot == "hand":
                    c["leaves"] = "hand"
                if ctx == "spell" or when is not None or ctx == "activated":
                    prev = out.get("cheat")
                    if prev is None or (c["from"] == "hand" and prev["from"] != "hand"):
                        out["cheat"] = c
            if api == "Token" and when and not re.search(r"Targeted|Opponent|Defined|Enchanted|Player\.|Remembered|Each",
                                                           p.get("TokenOwner", "You")):
                shape = _token_shape(p.get("TokenScript", "").split(",")[0])
                if not shape:
                    continue
                pw, tg, types, kws = shape
                n = amount(p.get("TokenAmount", "1"), sv)
                opts = {"haste": "haste" in kws, "infect": "infect" in kws, "double strike": False, "types": types}
                if n == "x":
                    n = 1 if "X" in (p.get("Cost") or "") else 3     # paid X (Tilonalli's Summoner) vs "X = ..."
                elif not isinstance(n, int):
                    n = 3
                if cond.get("IsPresent", "").startswith("Land") and (m := re.match(r"GE(\d+)", cond.get("PresentCompare", ""))):
                    opts["min_lands"] = int(m.group(1))
                if p.get("TokenAttacking") == "True":
                    opts["attacking"] = True
                if (p.get("AtEOT") or "").lower() in ("exile", "sacrifice"):
                    opts["temp"] = True
                tokens.append((when, n, pw, tg, opts))
    if tokens:
        out["tokens"] = tokens
    return out
