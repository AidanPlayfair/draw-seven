"""Write a profile for any deck from what the engine detects, and merge win lines an LLM proposes.

    python -m goldfish profile my-deck.txt --write my.toml          # everything detected, editable
    python -m goldfish profile my-deck.txt --prompt > prompt.txt    # guide + deck + draft for any LLM
    python -m goldfish profile my-deck.txt --llm ollama:qwen2.5:3b  # ask a local model for more lines

The LLM's answer is never trusted as is: each [[kit]] it writes is parsed, card names are matched to
the deck (close misspellings are fixed, anything else drops the kit), costs are checked, and only
kits that pass are added.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import tomllib

from . import cli, wincons
from .profile import Kit, Profile, base_name, load_profile

GUIDE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "PROFILE_GUIDE.md")


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _inline(d: dict) -> str:
    parts = []
    for k, v in d.items():
        if isinstance(v, bool):
            v = str(v).lower()
        elif isinstance(v, str):
            v = _q(v)
        elif isinstance(v, (list, tuple, set)):
            v = "[" + ", ".join(_q(x) for x in v) + "]"
        parts.append(f"{_q(k) if not re.fullmatch(r'[A-Za-z_]+', k) else k} = {v}")
    return "{ " + ", ".join(parts) + " }"


def to_toml(p: Profile, title: str = "") -> str:
    """A complete, loadable profile file."""
    out = [f"# {title or 'Profile'}: written by draw-seven from the deck list. Edit freely.",
           "# Cards not in the deck are ignored. See docs/PROFILE_GUIDE.md for every field.", ""]
    out.append(f"name = {_q(p.name or title or 'deck')}")
    if p.commander:
        out.append(f"commander = {_q(p.commander)}")
    out.append(f"max_turn = {p.max_turn}")
    if p.format:
        out.append(f"format = {_q(p.format)}")
    out += ["", "[mulligan]", "keep_if_any = [" + ", ".join(_q(x) for x in sorted(p.keep_if_any)) + "]",
            f"min_lands = {p.min_lands}", f"max_lands = {p.max_lands}", ""]
    for sec, d in (("mana.rocks", p.rocks), ("mana.oneshot", p.oneshot), ("mana.commander_mox", p.commander_mox),
                   ("mana.land_mox", p.land_mox), ("mana.reducers", p.reducers), ("mana.land_drops", p.land_drops),
                   ("mana.untappers", p.untappers), ("mana.doublers", p.doublers), ("draw", p.draw)):
        if not d:
            continue
        out.append(f"[{sec}]")
        for n, v in sorted(d.items()):
            out.append(f"{_q(n)} = {_inline(v) if isinstance(v, dict) else v}")
        out.append("")
    for t in p.tutors:
        out += ["[[tutor]]", f"name = {_q(t.name)}", f"cost = {t.cost}", f"finds = {_q(t.finds)}"]
        if t.timing != "now":
            out.append(f"timing = {_q(t.timing)}")
        out.append("")
    if p.enablers or p.free_enablers:
        out.append("[enablers]")
        if p.free_enablers:
            out.append("free_in_opening_hand = [" + ", ".join(_q(x) for x in sorted(p.free_enablers)) + "]")
        out.append("")
        out.append("[enablers.cast]")
        for n, c in sorted(p.enablers.items()):
            out.append(f"{_q(n)} = {c}")
        out.append("")
    for d in p.digs:
        out.append("[[dig]]")
        for k, v in vars(d).items():
            if v in ("", 0, False, None) and k not in ("commander",):
                continue
            out.append(f"{k} = {_q(v) if isinstance(v, str) else str(v).lower() if isinstance(v, bool) else v}")
        out.append("")
    for d in p.drains:
        out.append("[[drain]]")
        for k, v in d.items():
            if v is None:
                continue
            out.append(f"{k} = {_q(v) if isinstance(v, str) else str(v).lower() if isinstance(v, bool) else v}")
        out.append("")
    for k in p.kits:
        out += kit_toml(k)
    if p.life or p.opponents:
        out += ["[win_states]"] + ([f"life = {p.life}"] if p.life else []) + ([f"opponents = {p.opponents}"] if p.opponents else []) + [""]
    if p.damage_cards:
        out.append("[damage_cards]")
        out += [f"{_q(n)} = {v}" for n, v in sorted(p.damage_cards.items())]
    return "\n".join(out).rstrip() + "\n"


def kit_toml(k: Kit) -> list[str]:
    out = ["[[kit]]", f"name = {_q(k.name)}"]
    if not k.commander:
        out.append("commander = false")
    if k.enabler:
        out.append("enabler = true")
    if k.engine:
        out.append("engine = true")
    if k.extra:
        out.append(f"extra = {k.extra}")
    if k.produces:
        out.append("produces = [" + ", ".join(_q(x) for x in sorted(k.produces)) + "]")
    if k.payoff_slot is not None:
        out.append(f"payoff_slot = {k.payoff_slot}")
    out.append("slots = [" + ", ".join("{ " + ", ".join(f"{_q(n)} = {c}" for n, c in s.items()) + " }" for s in k.slots) + "]")
    if k.setup:
        out.append("setup = [" + ", ".join(_q(n) for n in sorted(k.setup)) + "]")
    if k.earlier:
        out.append("earlier = [" + ", ".join(_q(n) for n in sorted(k.earlier)) + "]")
    if k.cmd_earlier:
        out.append("cmd_earlier = true")
    out.append("")
    return out


def build(deck, db, args=None) -> Profile:
    """Everything the engine detects, as a profile."""
    if args is None:
        args = cli.build_parser().parse_args(["sim", "-"])
    prof = Profile(name=(deck.commanders[0] if deck.commanders else (deck.name or "deck")),
                   commander=deck.commanders[0] if deck.commanders else None)
    prof.kits += cli._extra_kits(args, deck, prof, db)
    sim = cli._sim_for(deck, prof, db, prof.mulligans, args=args)
    # opening hands worth keeping: tutors, enablers and cheap pieces of the lines
    pieces = {base_name(n) for k in prof.kits if not k.engine for s in k.slots for n in s}
    keep = {t.name for t in prof.tutors if t.cost <= 3} | set(prof.enablers) | set(prof.free_enablers)
    keep |= {n for n in pieces if db.get(n) and db.get(n).mv <= 3 and not db.get(n).is_land}
    prof.keep_if_any = {n for n in keep if n in deck.main}
    prof.thresholds = []                      # the damage race is on by default anyway
    prof.copy_engines = []
    return prof


def guide_text() -> str:
    try:
        with open(GUIDE) as f:
            return f.read()
    except OSError:
        return ""


def prompt(deck, db, draft_toml: str, max_cards: int = 75, full: bool = False) -> tuple[str, str]:
    """(system, user) messages for an LLM: the guide, the deck with short card texts, and the draft."""
    lines = []
    names = sorted(set(deck.main) | set(deck.commanders))
    db.ensure(names)
    for n in names:
        c = db.get(n)
        if c is None or c.is_land:
            continue
        o = re.sub(r"\([^)]*\)", "", c.oracle or "").replace("\n", " ")
        lines.append(f"- {n} ({c.mana_cost or 'no cost'}, {c.type_line}): {o if full else o[:110]}")
    cmd = ", ".join(deck.commanders) or "none (60-card or Limited deck)"
    n_lines = 20 if full else 6
    user = (f"Commander: {cmd}\n\nNonland cards in the deck (name, cost, type: text):\n" +
            "\n".join(lines if full else lines[:max_cards]) +
            "\n\nDraft profile the engine already wrote (its lines are already counted):\n```toml\n" +
            (draft_toml if full else draft_toml[-2000:]) + "\n```\n\n" +
            (f"Think through how this deck actually wins, card by card, the way an expert player would: every "
             f"combo, loop, finite kill, reanimation line and tutor chain, including lines that need the commander "
             f"or an enabler. Then write up to {n_lines} NEW [[kit]] blocks for lines the draft is missing, with "
             f"realistic costs. Output only TOML [[kit]] blocks." if full else
             f"Write up to {n_lines} NEW [[kit]] blocks for win lines this deck has that the draft is missing. "
             f"Output only TOML [[kit]] blocks."))
    return guide_text(), user


def merge_llm(base: Profile, deck, db, text: str) -> tuple[list[Kit], list[str]]:
    """Validate [[kit]] blocks from an LLM answer. Returns (accepted kits, notes)."""
    names = sorted(set(deck.main) | set(deck.commanders))
    lower = {n.lower(): n for n in names}
    notes, kits = [], []
    text = re.sub(r"```(?:toml)?", "", text)
    blocks = re.split(r"(?m)^\s*\[\[kit\]\]\s*$", text)[1:]
    have = {k.name for k in base.kits}
    for b in blocks:
        b = b.strip()
        try:
            raw = tomllib.loads(b)
        except tomllib.TOMLDecodeError as e:
            notes.append(f"skipped a kit that isn't valid TOML ({str(e)[:60]})")
            continue
        name = str(raw.get("name") or "LLM line").strip()
        if name in have:
            continue

        def fix(card: str) -> str | None:
            suf = ""
            for s in ("@gy", "@lib"):
                if card.endswith(s):
                    card, suf = card[: -len(s)], s
            if card in names:
                return card + suf
            if card.lower() in lower:
                return lower[card.lower()] + suf
            m = difflib.get_close_matches(card, names, n=1, cutoff=0.85)
            return (m[0] + suf) if m else None
        slots, bad = [], []
        for s in raw.get("slots", []):
            if isinstance(s, str):
                s = {s: 0}
            if not isinstance(s, dict):
                bad.append(str(s))
                continue
            fixed = {}
            for card, cost in s.items():
                f = fix(str(card))
                if f is None:
                    bad.append(str(card))
                    continue
                try:
                    cost = max(0, min(15, int(cost)))
                except (TypeError, ValueError):
                    c = db.get(base_name(f))
                    cost = int(c.mv) if c else 0
                fixed[f] = cost
            if fixed:
                slots.append(fixed)
        if bad:
            notes.append(f"dropped \"{name}\": not in the deck: {', '.join(bad[:3])}")
            continue
        if len(slots) < 2:
            notes.append(f"dropped \"{name}\": a line needs at least two pieces")
            continue
        cmdname = (deck.commanders or [None])[0]
        slots = [s for s in slots if not (cmdname and set(map(base_name, s)) == {cmdname})]   # commander is implied
        k = Kit("AI: " + name[:70], slots, extra=max(0, min(10, int(raw.get("extra", 0) or 0))),
                commander=bool(raw.get("commander", bool(deck.commanders))), enabler=bool(raw.get("enabler", False)),
                setup={x for x in (fix(str(n)) for n in raw.get("setup", [])) if x},
                produces={str(x) for x in raw.get("produces", [])} & {"mana", "life", "creatures", "death", "draw",
                                                                      "treasures", "artifacts", "storm", "etb", "dig"})
        kits.append(k)
        have.add(k.name)
        notes.append(f"added \"{k.name}\"")
    if not blocks:
        notes.append("the model didn't return any [[kit]] blocks")
    return kits, notes


def ask_anthropic(model: str, system: str, user: str) -> str:
    """Claude through the Anthropic API (key in ANTHROPIC_API_KEY)."""
    import urllib.request
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit("Set ANTHROPIC_API_KEY to use --llm anthropic:MODEL")
    body = json.dumps({"model": model, "max_tokens": 8000, "system": system,
                       "messages": [{"role": "user", "content": user}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.loads(r.read())
    return "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")


def ask_ollama(model: str, system: str, user: str, url: str = "http://localhost:11434") -> str:
    from .net import fetch_json
    d = fetch_json(url + "/api/chat", payload={"model": model, "stream": False, "options": {"temperature": 0.2},
                                                "messages": [{"role": "system", "content": system},
                                                             {"role": "user", "content": user}]})
    return d.get("message", {}).get("content", "")


def cmd_profile(args):
    deck = cli._load(args)
    db = cli._db(args)
    db.ensure(set(deck.main) | set(deck.commanders))
    prof = build(deck, db, cli.build_parser().parse_args(["sim", args.deck] + (["--format", args.format] if args.format else [])))
    toml = to_toml(prof, deck.commanders[0] if deck.commanders else deck.name)
    if args.prompt:
        system, user = prompt(deck, db, toml)
        print(system + "\n\n---\n\n" + user)
        return
    if args.llm:
        kind, _, model = args.llm.partition(":")
        if kind not in ("ollama", "anthropic") or not model:
            raise SystemExit("--llm takes ollama:MODEL (e.g. ollama:qwen2.5:3b) or anthropic:MODEL (e.g. anthropic:claude-sonnet-5-5)")
        system, user = prompt(deck, db, toml, full=(kind == "anthropic"))
        answer = ask_anthropic(model, system, user) if kind == "anthropic" else ask_ollama(model, system, user)
        kits, notes = merge_llm(prof, deck, db, answer)
        for n in notes:
            print("  " + n, file=__import__("sys").stderr)
        prof.kits += kits
        toml = to_toml(prof, deck.commanders[0] if deck.commanders else deck.name)
    if args.json:
        print(json.dumps({"kind": "profile", "toml": toml}))
        return
    if args.write:
        with open(args.write, "w") as f:
            f.write(toml)
        print(f"wrote {args.write}")
    else:
        print(toml)


def web_merge(req: dict) -> dict:
    """Web page: validate an on-device model's answer against the deck and merge it into the profile."""
    from .importers import load_deck
    deck = load_deck(req.get("deck", ""))
    db = cli._db(cli.build_parser().parse_args(["sim", "-"]))
    with open("/tmp/llm_base.toml", "w") as f:
        f.write(req.get("profile", ""))
    base = load_profile("/tmp/llm_base.toml") if req.get("profile", "").strip() else Profile()
    kits, notes = merge_llm(base, deck, db, req.get("answer", ""))
    text = req.get("profile", "").rstrip() + "\n\n" + "\n".join(l for k in kits for l in kit_toml(k)) if kits else req.get("profile", "")
    return {"kind": "merge", "toml": text, "notes": notes, "added": len(kits)}


def web_prompt(req: dict) -> dict:
    from .importers import load_deck
    deck = load_deck(req.get("deck", ""))
    db = cli._db(cli.build_parser().parse_args(["sim", "-"]))
    system, user = prompt(deck, db, req.get("profile", ""), full=bool(req.get("full")))
    return {"kind": "prompt", "system": system, "user": user}
