"""Card readings from the on-device model, for cards the text readers miss.

The page asks `gaps` for the deck's cards whose rules text looks like it helps win (damage, drain,
tokens, pumps, mill, poison, extra turns...) but which the readers and the hand-checked list both
read as nothing. It runs the fine-tuned model on each (same prompt it was trained on), sends the
answers to `check`, and keeps what passes. Kept readings ride along with every later request as
`extra` and land in battle.EXTRA, which `battle.read` uses after the hand-checked list.
"""
from __future__ import annotations

import json
import re

from . import battle

CARD_SYSTEM = "Read this Magic card for the draw-seven goldfish simulator. Reply with its effects as JSON, or {} if none help win."

# rules text that usually means the card matters to a goldfish win (same test the training set used)
STRONG = re.compile(
    r"deals? [^.]*damage to (each opponent|any target|target player|each player|that player|defending player|target opponent)"
    r"|(each opponent|target opponent|target player|defending player|that player) loses [^.]*life"
    r"|creatures you control[^.]* get \+|chosen type get \+|you control get \+"
    r"|(?<!controller )creates? [^.]*creature tokens?|\+1/\+1 counters? on|mills?|poison|toxic|infect|extra turn"
    r"|additional combat|double strike|you win the game|put [^.]*onto the battlefield|equal to (its|~'s) power")

KEYS = {
    "tokens", "anthem", "pump", "counters", "etb_counters", "scale", "gear", "double strike", "haste", "infect",
    "lifelink", "toxic", "team_double_strike", "team_haste", "team_infect", "team_lifelink", "ds_one",
    "extra_combat", "extra_turn", "hit_tokens", "burn", "burn_x", "drain", "attack_drain", "hit_drain", "landfall_drain", "slug",
    "death_drain", "fling_outlet", "token_drain", "creature_etb_power", "etb_drain", "pinger", "damage_mult",
    "burn_mult", "damage_plus", "double_loss", "poison", "proliferate", "mill", "mill_mult", "mill_on_loss",
    "mill_from_damage", "cheat", "clone", "storm", "single_pump", "win", "alt_win",
}
MAX_CARDS = 30


def card_prompt(c) -> str:
    pt = f"\nPower/toughness: {c.power:g}/{c.toughness:g}" if c.power is not None else ""
    return f"Card: {c.name}\nType: {c.type_line}\nCost: {c.mana_cost}{pt}\nText: {c.oracle}"


def _db():
    from . import cli
    return cli._db(cli.build_parser().parse_args(["sim", "-"]))


def gaps(req: dict) -> dict:
    from .engines import etb_drain
    from .importers import load_deck
    from .profile import read_drains
    deck = load_deck(req.get("deck", ""))
    db = _db()
    names = list(dict.fromkeys(list(deck.commanders) + list(deck.main)))
    db.ensure(names)
    have = set((req.get("known") or []))
    out = []
    for n in names:
        c = db.get(n)
        if c is None or c.is_land or not c.oracle or c.name in have:
            continue
        ov = battle.overrides()
        if c.name in ov or c.name.split(" // ")[0] in ov:
            continue                                   # hand-checked already
        if battle.read(c) or read_drains(c, c.name in deck.commanders) or etb_drain(c):
            continue                                   # the readers already see something
        if not STRONG.search(battle.text(c)):
            continue
        out.append({"name": c.name, "system": CARD_SYSTEM, "user": card_prompt(c)})
        if len(out) >= MAX_CARDS:
            break
    return {"kind": "gaps", "cards": out}


def parse_answer(text: str):
    """The model's JSON reply, cleaned to the schema's keys; None if it isn't usable."""
    text = re.sub(r"<think>[\s\S]*?</think>", "", text or "").strip()
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None
    try:
        e = json.loads(m.group(0))
    except Exception:
        return None
    if not isinstance(e, dict):
        return None
    e = {k: v for k, v in e.items() if k in KEYS}
    try:
        battle.normalise(e)                            # shapes the race can use
    except Exception:
        return None
    return e


def check(req: dict) -> dict:
    kept, notes = {}, []
    for name, text in (req.get("answers") or {}).items():
        e = parse_answer(text)
        if e is None:
            notes.append(f"{name}: unreadable answer, skipped")
        elif e:
            kept[name] = e
    return {"kind": "readings", "readings": kept, "notes": notes}


def apply(extra) -> None:
    """Install readings sent with a request (name -> effects), replacing any from before."""
    battle.EXTRA.clear()
    if isinstance(extra, dict):
        for k, v in extra.items():
            if isinstance(v, dict):
                v = {kk: vv for kk, vv in v.items() if kk in KEYS}
                try:
                    battle.normalise(v)
                except Exception:
                    continue
                battle.EXTRA[k] = v
