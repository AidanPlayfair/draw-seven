"""Command line: goldfish import | sim | compare | suggest"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import time

from .cards import CardDB
from .importers import ImportFailed, load_deck
from .net import FetchError
from .profile import add_clone_slots, auto_digs, read_drains, Profile, auto_fill, load_profile
from .formats import FORMATS, guess_format, legality_problems
from . import engines, optimize as opt
from .sim import DISRUPTION, EMPTY, Simulator, run_parallel, wilson
from .suggest import Filters, format_report, suggest
from . import wincons
from . import winstates
from .profile import Threshold
from .decklist import Deck

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read_source(src: str) -> str:
    """Allow `@file.txt` as well as paths, URLs, '-' (stdin) and raw text."""
    return src[1:] if src.startswith("@") else src


def _load(args):
    try:
        deck = load_deck(_read_source(args.deck), args.commander)
    except ImportFailed as e:
        sys.exit(f"Import failed: {e}")
    # card names: alternate (Universes Beyond) names, misspellings, duplicates, unknown cards
    try:
        from .decklist import check_names, describe_names
        fmt = getattr(args, "format", None)
        single = FORMATS[fmt].commander if fmt in FORMATS else None
        for line in describe_names(check_names(deck, CardDB(offline=getattr(args, "offline", False)), single)):
            print(f"  ! {line}", file=sys.stderr)
    except Exception as e:                     # never block a run on the name check
        print(f"  (name check skipped: {e})", file=sys.stderr)
    return deck


def _profile(args, deck) -> Profile:
    if args.profile:
        path = args.profile
        if not os.path.exists(path):
            cand = os.path.join(HERE, "profiles", path if path.endswith(".toml") else path + ".toml")
            if os.path.exists(cand):
                path = cand
        prof = load_profile(path)
        try:
            from .profile import canonical_names
            canonical_names(prof, CardDB(offline=getattr(args, "offline", False)))
        except Exception:
            pass
        return prof
    return Profile(name="(no profile)")


def _db(args) -> CardDB:
    return CardDB(offline=getattr(args, "offline", False))


def _extra_kits(args, deck, prof, db, adds=()):
    """Board states from the profile and --win, plus Commander Spellbook combos with --auto-wincons."""
    kits = []
    cmd = prof.commander or (deck.commanders[0] if deck.commanders else None)
    wins = list(prof.wins) + [{"name": w, "cards": [x.strip() for x in w.split("+")]} for w in (args.win or [])]
    db.ensure({a.strip() for w in wins for e in w["cards"] for a in e.split("|")})
    for w in wins:
        kits.append(wincons.board_state_kit(w.get("name", " + ".join(w["cards"])), w["cards"], db, cmd,
                                            commander=w.get("commander"), enabler=bool(w.get("enabler", False)),
                                            extra=int(w.get("mana", 0))))
    union = Deck(commanders=list(deck.commanders), main=deck.main.copy())
    for a in adds:
        union.main[a] += 1
    # alternate-win cards: from the profile, --alt, and known alt-win cards in the deck
    alts = list(prof.altwins)
    for spec in getattr(args, "alt", None) or []:
        try:
            alts.append(winstates.parse_alt(spec))
        except ValueError as e:
            sys.exit(str(e))
    if not getattr(args, "no_auto_altwins", False):
        have = {a.card for a in alts}
        alts += [a for a in winstates.catalog_altwins(union.main) if a.card not in have]
    prof.altwins = alts
    if getattr(args, "auto_wincons", False) or (alts and not getattr(args, "no_auto_altwins", False)):
        try:
            have = {k.name for k in prof.kits}
            auto = [k for k in wincons.auto_kits(union, db, engines=True) if k.name not in have]
            if getattr(args, "auto_wincons", False):
                n = sum(1 for k in auto if not k.engine)
                print(f"  + {n} winning combos from Commander Spellbook", file=sys.stderr)
            else:
                # only needed to feed alternate-win cards / digging: don't count them as wins on their own
                for k in auto:
                    k.engine = True
            kits += auto
        except FetchError as e:
            print(f"warning: Commander Spellbook unavailable ({e})", file=sys.stderr)
    if alts:
        derived = winstates.derive_altwin_kits(prof.kits + kits, alts, db)
        if derived:
            print(f"  + {len(derived)} alternate-win lines ({', '.join(sorted({a.card for a in alts}))})", file=sys.stderr)
        kits += derived
    # damage / power / commander-damage thresholds
    for kind, val in (("damage", getattr(args, "damage", None)), ("power", getattr(args, "power", None)),
                      ("commander_damage", getattr(args, "commander_damage", None))):
        if val is not None:
            amount = None if val == 0 else val
            label = {"damage": "combat damage", "power": "power on board", "commander_damage": "commander damage"}[kind]
            prof.thresholds.append(Threshold(f"{label} ≥ {amount or 'lethal'}", kind, amount))
    # recurring drains on the commander or in the deck (Eriette, Impact Tremors, Guttersnipe)
    if not getattr(args, "no_auto_roles", False):
        db.ensure(set(deck.cards()) | set(deck.commanders))
        have = {d["card"] for d in prof.drains}
        found = []
        for n in deck.commanders:
            found += [d for d in read_drains(db.get(n), True) if d["card"] not in have]
        for n in set(deck.cards()):
            found += [d for d in read_drains(db.get(n)) if d["card"] not in have]
        if found:
            prof.drains += found
            print(f"  + drain win: {', '.join(sorted({d['card'] for d in found}))}", file=sys.stderr)
    # every deck can also win by damage and drains (combat, Gray Merchant, Eriette, ...)
    if not prof.thresholds and not getattr(args, "no_damage_race", False):
        prof.thresholds.append(Threshold("damage and drain to lethal", "damage", None))
    for k, v in (("life", getattr(args, "life", None)), ("opponents", getattr(args, "opponents", None))):
        if v:
            setattr(prof, k, v)
    if prof.thresholds:
        db.ensure(set(deck.cards()) | set(deck.commanders) | set(prof.damage_cards), prices=True)  # needs power
    return kits


def _format(args, deck, prof):
    """Format from --format, the profile, or a guess from the list; fills in life/opponents."""
    key = getattr(args, "format", None) or prof.format
    if key and key not in FORMATS:
        sys.exit(f"Unknown format {key!r}. Choose from: {', '.join(FORMATS)}")
    fmt = FORMATS[key] if key else guess_format(deck)
    if prof.life is None:
        prof.life = fmt.life
    if prof.opponents is None:
        prof.opponents = fmt.opponents
    return fmt


def _sim_for(deck, profile, db, mulligans, swap=None, args=None) -> Simulator:
    fmt = _format(args, deck, profile)
    cards = deck.cards()
    if swap:
        cuts, adds = swap
        for c, a in zip(cuts, adds):
            if c in cards:
                cards[cards.index(c)] = a
            elif EMPTY in cards or len(cards) < fmt.deck_size:
                cards.append(a)
            else:
                sys.exit(f"Can't cut {c!r}: it isn't in the deck.")
        for a in adds[len(cuts):]:
            if len(cards) >= fmt.deck_size:
                sys.exit("Deck is full: give a --cut for every --add.")
            cards.append(a)
    names = set(cards) | set(deck.commanders) | profile.known_cards()
    missing = db.ensure(names)
    missing = [m for m in missing if m in set(cards) | set(deck.commanders)]
    if missing:
        print(f"warning: Scryfall didn't recognise: {', '.join(missing)}", file=sys.stderr)
    cmd = None
    if fmt.commander:
        cmd_name = profile.commander or (deck.commanders[0] if deck.commanders else None)
        if not cmd_name or db.get(cmd_name) is None:
            sys.exit(f"No commander: {fmt.name} needs one. Add a Commander section to the list, or pass "
                     f"--commander (or --format for a 60-card format).")
        cmd = db.get(cmd_name)
    if len(cards) > fmt.deck_size and fmt.commander:
        print(f"warning: {len(cards)} cards is more than {fmt.name} allows ({fmt.deck_size})", file=sys.stderr)
    identity = cmd.color_identity if cmd else "WUBRG"
    if args is None or not getattr(args, "no_auto_roles", False):
        auto_fill(profile, set(cards), db, identity)
        add_clone_slots(profile, set(cards), db)
        if cmd is not None:
            auto_digs(profile, cmd, identity)
        for note in engines.prepare(profile, {n: db.get(n) for n in set(cards) if db.get(n)}, list(deck.commanders), db):
            print(f"  + {note}", file=sys.stderr)
    sim = Simulator(cards, cmd, db, profile, mulligans=mulligans, fmt=fmt)
    sim.check_colors = not (args is not None and getattr(args, "no_colors", False))
    sim.disruption = getattr(args, "disruption", None) or "none"
    opt.SIM_OPTS["disruption"] = sim.disruption
    if args is not None and getattr(args, "draw", False):
        sim.on_play = False
    if args is not None and getattr(args, "play", False):
        sim.on_play = True
    # Oathbreaker: the signature spell sits in the command zone, always available
    if fmt.key == "oathbreaker" and len(deck.commanders) > 1:
        sim.extra_hand = set(deck.commanders[1:])
    return sim


def _print_result(label, res, n, kits=True):
    cum = res.cumulative()
    print(f"\n{label}: {n} games")
    for t, p in enumerate(cum, 1):
        lo, hi = wilson(p, n)
        print(f"  by turn {t}: {p:6.1%}   (95% CI {lo:.1%}–{hi:.1%})")
    if kits and res.by_kit:
        print("  first win came from:")
        for k, v in res.by_kit.most_common(12):
            print(f"    {k:<46} {v / n:6.2%}")


ROLE_ORDER = ["land", "ramp", "draw", "tutor", "enabler", "combo piece", "sac outlet", "reanimation",
              "recursion", "counterspell", "removal", "board wipe", "protection"]


def _print_roles(sim, res):
    deck_roles = sim.deck_roles()
    turns = sorted(res.role_games)
    if not turns:
        return
    n = res.games
    head = f"  {'role':<13}{'in deck':>9}{'% deck':>8}" + "".join(f"{'≥1 by T' + str(t):>11}" for t in turns) \
        + f"{'avg by T' + str(turns[-1]):>11}"
    print("\n  card roles: share of the deck, and how often you'd seen one")
    print(head)
    roles = [r for r in ROLE_ORDER if deck_roles.get(r)] + sorted(r for r in deck_roles if r not in ROLE_ORDER)
    for r in roles:
        line = f"  {r:<13}{deck_roles[r]:>9}{deck_roles[r] / len(sim.cards):>8.0%}"
        for t in turns:
            line += f"{res.role_games[t].get(r, 0) / n:>11.0%}"
        line += f"{res.role_cards[turns[-1]].get(r, 0) / n:>11.1f}"
        print(line)
    print("  (roles come from your profile plus rules-text matching; a card can have several)")


def _write_csv(path, header, rows):
    import csv
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    print(f"  wrote {path}", file=sys.stderr)


def _csv_sim(path, res, sim):
    rows = [["win_by_turn", t, f"{p:.4f}", ""] for t, p in enumerate(res.cumulative(), 1)]
    rows += [["first_win_line", k, f"{v / res.games:.4f}", v] for k, v in res.by_kit.most_common()]
    last = max(res.role_games) if res.role_games else None
    for r, n in sim.deck_roles().items():
        rows.append(["role", r, f"{res.role_games[last].get(r, 0) / res.games:.4f}" if last else "", n])
    _write_csv(path, ["section", "name", "rate", "count"], rows)


def _progress(i, n, what):
    print(f"\r  [{i}/{n}] {what[:60]:<60}", end="", file=sys.stderr, flush=True)
    if i == n:
        print(file=sys.stderr)


def _prepared(args):
    deck = _load(args)
    prof = _profile(args, deck)
    if args.turns:
        prof.max_turn = args.turns
    db = _db(args)
    return deck, prof, db


def cmd_optimize(args):
    deck, prof, db = _prepared(args)
    turn = prof.max_turn
    # candidates: profile cards not in the deck, cards that complete a Spellbook combo, and --try
    cands = list(args.try_card or [])
    if not args.only_try:
        profile_cands = sorted(prof.known_cards() - set(deck.main) - set(deck.commanders))
        try:
            res = wincons.spellbook(deck, db=db)
            near = {}
            for cb in res["almost"]:
                if len(cb.missing) == 1 and cb.wins and not cb.conditional:
                    near[cb.missing[0]] = max(near.get(cb.missing[0], 0), cb.popularity)
            cands += [c for c, _ in sorted(near.items(), key=lambda kv: -kv[1])][: args.spellbook_candidates]
            # their combos need to be in the simulator for the candidate to count
            union = Deck(commanders=list(deck.commanders), main=deck.main.copy())
            for c in near:
                union.main[c] += 1
            prof.kits += wincons.auto_kits(union, db)
        except FetchError as e:
            print(f"  (Commander Spellbook unavailable: {e})", file=sys.stderr)
        cands += profile_cands
    prof.kits += _extra_kits(args, deck, prof, db)
    seen, ordered = set(), []
    for c in cands:
        if c not in seen:
            seen.add(c)
            ordered.append(c)
    db.ensure(set(ordered) | set(deck.cards()) | set(deck.commanders), prices=args.max_price is not None)
    probe = _sim_for(deck, prof, db, prof.mulligans, args=args)      # resolves format, commander, play/draw
    fmt = probe.fmt
    cmd_card = probe.commander if probe.has_commander else None
    opt.SIM_OPTS.update(fmt=fmt, on_play=probe.on_play, extra_hand=probe.extra_hand)
    filters = _filters(args)
    from .suggest import gc_room
    room = gc_room(filters, None, sum(1 for n in deck.main if db.get(n) and db.get(n).game_changer))
    identity = set(cmd_card.color_identity) if cmd_card else set("WUBRG")

    def legal(c):
        return not fmt.legality or not c.legalities or c.legalities.get(fmt.legality) in ("legal", "restricted")
    ordered = [c for c in ordered if db.get(c) and set(db.get(c).color_identity) <= identity and legal(db.get(c))
               and not db.get(c).is_land and filters.ok(db.get(c), room)][: args.candidates]
    cards = deck.cards()
    if not args.no_auto_roles:
        auto_fill(prof, set(cards) | set(ordered), db, "".join(sorted(identity)))
    colors = not args.no_colors
    out = {"kind": "optimize", "turn": turn}
    if ordered:
        print(f"Testing {len(ordered)} candidate adds over {args.games} games each…", file=sys.stderr)
        try:
            base, vs, replaced = opt.best_adds(cards, cmd_card, db, prof, ordered, args.games, args.seed,
                                               args.workers, replace=args.replace, colors=colors, progress=_progress)
        except ValueError as e:
            sys.exit(str(e))
        vs.sort(key=lambda v: -opt.objective_score(v.delta[:turn], args.objective))
        out["base"] = base.to_dict()
        out["adds"] = [{"card": v.label, "by_turn": v.result.cumulative(), "delta": v.delta, "se": v.se,
                        "sure": opt.sureness(v.gain(turn), v.se[turn - 1]) if v.se else "unclear"} for v in vs]
        out["replaced"] = replaced
        if not args.json:
            where = f"in place of {replaced}" if replaced else "in an empty slot"
            print(f"\nBaseline: {opt.ci_text(base.cumulative()[turn - 1], base.games)} set up by turn {turn}")
            print(f"\nBest adds ({where}), change in games set up to win:")
            print(f"  {'card':<36}{'by T' + str(turn - 1):>9}{'by T' + str(turn):>9}{'new T' + str(turn):>9}  price")
            for v in vs[: args.show]:
                c = db.get(v.label)
                price = f"${c.price:.2f}" if c and c.price is not None else ""
                print(f"  {v.label[:36]:<36}{100 * v.gain(turn - 1):>+8.1f} {100 * v.gain(turn):>+8.1f} "
                      f"{v.result.cumulative()[turn - 1]:>8.1%}  {price}{' [GC]' if c and c.game_changer else ''}")
    if args.cuts:
        print(f"Measuring each card's value (leave-one-out, {args.games} games each)…", file=sys.stderr)
        base, vs = opt.card_values(cards, cmd_card, db, prof, args.games, args.seed, args.workers,
                                   include_lands=args.include_lands, colors=colors, progress=_progress)
        vs.sort(key=lambda v: -opt.objective_score(v.delta[:turn], args.objective))
        out["values"] = [{"card": v.label, "delta": v.delta, "se": v.se,
                          "sure": opt.sureness(v.gain(turn), v.se[turn - 1]) if v.se else "unclear"} for v in vs]
        if not args.json:
            print(f"\nLeast valuable cards (change in games set up by turn {turn} if replaced by a blank):")
            for v in vs[: args.show]:
                print(f"  {v.label[:40]:<40}{100 * v.gain(turn - 1):>+8.1f} by T{turn - 1} {100 * v.gain(turn):>+8.1f} by T{turn}"
                      f"  ±{100 * 1.96 * (v.se or [0] * turn)[turn - 1]:.1f} ({opt.sureness(v.gain(turn), (v.se or [0] * turn)[turn - 1])})")
            print("\nMost valuable:")
            for v in vs[::-1][: min(8, args.show)]:
                print(f"  {v.label[:40]:<40}{100 * v.gain(turn):>+8.1f} by T{turn}")
            print("  (counterspells and removal always look worthless to a goldfish)")
    if args.csv:
        rows = [["add", a["card"]] + [f"{100 * d:.2f}" for d in a["delta"]] for a in out.get("adds", [])]
        rows += [["cut", v["card"]] + [f"{100 * d:.2f}" for d in v["delta"]] for v in out.get("values", [])]
        _write_csv(args.csv, ["kind", "card"] + [f"delta_T{t}_points" for t in range(1, turn + 1)], rows)
    if args.json:
        print(json.dumps(out))


def cmd_mulligan(args):
    deck, prof, db = _prepared(args)
    prof.kits += _extra_kits(args, deck, prof, db)
    sim = _sim_for(deck, prof, db, 3, args=args)       # ensures card data + auto roles
    opt.SIM_OPTS.update(fmt=sim.fmt, on_play=sim.on_play, extra_hand=sim.extra_hand)
    turn = prof.max_turn
    print(f"Trying keep rules over {args.games} games each…", file=sys.stderr)
    results = opt.tune_mulligans(sim.cards, sim.commander if sim.has_commander else None, db, prof, args.games, args.seed, args.workers,
                                 colors=sim.check_colors, progress=_progress)
    results.sort(key=lambda cr: (-cr[1].cumulative()[turn - 1], -cr[1].cumulative()[max(0, turn - 2)]))
    if args.json:
        print(json.dumps({"kind": "mulligan", "turn": turn,
                          "rules": [{"rule": opt.describe_keep(c), **c, "result": r.to_dict()} for c, r in results]}))
        return
    cur = next((r for c, r in results if c["mulligans"] == 3 and c["keep7"] == 3
                and (c["min_lands"], c["max_lands"]) == (prof.min_lands, prof.max_lands)), None)
    print(f"\nKeep rules ranked by games set up by turn {turn}:")
    for c, r in results[: args.show]:
        cum = r.cumulative()
        mark = "  ← current" if r is cur else ""
        print(f"  {cum[turn - 1]:6.1%} by T{turn}  {cum[max(0, turn - 2)]:6.1%} by T{turn - 1}   {opt.describe_keep(c)}{mark}")
    if cur and all(r is not cur for _, r in results[: args.show]):
        print(f"  current rule: {cur.cumulative()[turn - 1]:.1%} by T{turn}")
    best = results[0][0]
    print(f"\nTo use the best rule, set in the profile: [mulligan] min_lands = {best['min_lands']}, "
          f"max_lands = {best['max_lands']}, keep_score = {best['keep7']}, mulligans = {best['mulligans']}")
    if args.csv:
        _write_csv(args.csv, ["rule", "mulligans", "keep7", "min_lands", "max_lands"] + [f"by_T{t}" for t in range(1, turn + 1)],
                   [[opt.describe_keep(c), c["mulligans"], c["keep7"], c["min_lands"], c["max_lands"]]
                    + [f"{x:.4f}" for x in r.cumulative()] for c, r in results])


def cmd_import(args):
    deck = _load(args)
    db = _db(args)
    missing = db.ensure(deck.all_names())
    print(deck.to_text(), end="")
    print(f"\n# {sum(deck.main.values())} cards + {len(deck.commanders)} commander(s) = {deck.size}", file=sys.stderr)
    fmt = FORMATS[args.format] if args.format else guess_format(deck)
    db.ensure(deck.all_names(), prices=True)
    probs = legality_problems(deck, db, fmt)
    print(f"# format: {fmt.name}" + ("" if args.format else " (guessed; set with --format)"), file=sys.stderr)
    for pr in probs:
        print(f"#   ! {pr}", file=sys.stderr)
    if not probs:
        print("#   legal", file=sys.stderr)
    if missing:
        print(f"# not found on Scryfall: {', '.join(missing)}", file=sys.stderr)


def cmd_sim(args):
    deck = _load(args)
    prof = _profile(args, deck)
    if args.turns:
        prof.max_turn = args.turns
    db = _db(args)
    prof.kits += _extra_kits(args, deck, prof, db)
    if not any(not k.engine for k in prof.kits) and not prof.thresholds:
        sys.exit("No win lines: pass --profile, --win \"A + B + C\", --auto-wincons, --alt or --damage.")
    sim = _sim_for(deck, prof, db, 0 if args.no_mulligan else prof.mulligans, args=args)
    t0 = time.time()
    res, _ = run_parallel(sim, args.games, args.seed, args.workers)
    if args.csv:
        _csv_sim(args.csv, res, sim)
    if args.json:
        print(json.dumps({"kind": "sim", "result": res.to_dict(), "deck_roles": dict(sim.deck_roles()),
                          "names": [list(x) for x in deck.aliases],
                          "deck_size": len(sim.cards), "format": sim.fmt.name, "on_play": sim.on_play}))
        return
    _print_result(f"{deck.name or 'deck'} — {sim.fmt.name}" + ((", on the play" if sim.on_play else ", on the draw")
                  if not sim.fmt.multiplayer else ""), res, res.games)
    _print_roles(sim, res)
    empties = sim.cards.count(EMPTY)
    if empties:
        print(f"  note: {empties} empty slot(s) counted as blank cards (deck has {deck.size} of 100)")
    print(f"  ({time.time() - t0:.0f}s)")


def _engine_inputs(args, deck, prof, db, sim):
    combos = []
    for k in prof.kits:
        # a slot marked "@lib" is a card the line tutors from the library: it needn't be drawn first
        slots = [set(sl.keys()) for sl in k.slots if not any(str(n).endswith("@lib") for n in sl)]
        slots = [sl for sl in slots if sl]
        if k.commander and deck.commanders:
            slots.append(set(deck.commanders))
        if len(slots) >= 2:
            combos.append(slots)
    names = set(deck.main) | set(deck.commanders)
    cards = {n: db.get(n) for n in names if db.get(n) is not None}
    return combos, cards


def _model_priors(deck, db) -> dict:
    """The keep-or-cut model's view of each card in this deck (z-scored), to steer the engine's player."""
    try:
        from . import cutnet, deckai
        v = deckai.DeckView(deck.commanders, dict(deck.main), db, None)
        keep = cutnet.keep_scores(v, "commander" if deck.commanders else "60")
    except Exception:                                      # noqa: BLE001  no numpy or no model
        return {}
    vals = {n: d["score"] for n, d in keep.items() if isinstance(d, dict) and "score" in d}
    if len(vals) < 5:
        return {}
    m = sum(vals.values()) / len(vals)
    sd = (sum((x - m) ** 2 for x in vals.values()) / len(vals)) ** 0.5 or 1.0
    return {n: (x - m) / sd for n, x in vals.items()}


def cmd_engine(args):
    """Play goldfish games with the full rules engine (Forge card scripts), next to the fast simulator."""
    from .rules import run_games, coverage
    deck = _load(args)
    prof = _profile(args, deck)
    if args.turns:
        prof.max_turn = args.turns
    db = _db(args)
    prof.kits += _extra_kits(args, deck, prof, db, adds=args.add or [])
    sim = _sim_for(deck, prof, db, 0 if args.no_mulligan else prof.mulligans, args=args)
    T = prof.max_turn
    combos, cards = _engine_inputs(args, deck, prof, db, sim)
    opps = sim.fmt.opponents if sim.fmt.multiplayer else 1
    life = prof.life or sim.fmt.life
    priors = _model_priors(deck, db)

    def play(d, label):
        main = [n for n, k in d.main.items() for _ in range(k)]
        last = [0.0]

        def tick(i, n):
            if time.time() - last[0] > 2:
                last[0] = time.time()
                print(f"  {label}: game {i}/{n}", file=sys.stderr, flush=True)
        return run_games(main, d.commanders, games=args.games, turns=T, seed=args.seed, opponents=opps, life=life, logs=1,
                         on_play=sim.on_play, draw_first=sim.fmt.multiplayer, combos=combos, cards=cards, time_limit=args.time_limit, progress=tick,
                         disruption=DISRUPTION.get(getattr(args, "disruption", "none"), 0.0), priors=priors)
    fast, _ = run_parallel(sim, min(2000, max(400, args.games * 4)), args.seed, args.workers)
    r = play(deck, "rules engine")
    rb = None
    label = ""
    if args.add or args.cut:
        d2 = copy.deepcopy(deck)
        for c in args.cut or []:
            if d2.main.get(c):
                d2.main[c] -= 1
                if d2.main[c] <= 0:
                    del d2.main[c]
        for a in args.add or []:
            d2.main[a] = d2.main.get(a, 0) + 1
        label = " ".join([f"+{x}" for x in args.add or []] + [f"-{x}" for x in args.cut or []])
        rb = play(d2, label)
    cov = coverage(set(deck.main) | set(deck.commanders))
    if args.json:
        sample = [l for l in (r.logs[0] if r.logs else []) if " moved " not in l][:400]
        print(json.dumps({"kind": "engine", "turns": T, "engine": r.to_dict(), "fast": fast.cumulative()[:T], "sample": sample,
                          "label": label, "b": rb.to_dict() if rb else None,
                          "coverage": {"ok": len(cov["ok"]), "partial": cov["partial"], "missing": cov["missing"]}}))
        return
    print(f"Rules engine: {r.games} games in {r.seconds:.0f}s ({len(cov['ok'])} of {len(cov['ok']) + len(cov['partial']) + len(cov['missing'])} cards fully scripted)")
    print("  turn   engine   simulator")
    for t in range(T):
        print(f"  {t + 1:>4}   {100 * r.wins_by_turn[t]:5.1f}%   {100 * fast.cumulative()[t]:5.1f}%")
    if rb:
        print(f"\n  with {label} (engine):")
        for t in range(T):
            print(f"    by turn {t + 1}: {100 * (rb.wins_by_turn[t] - r.wins_by_turn[t]):+.1f} points")
    names = {"no_land": "no land", "stuck_mana": "too expensive", "stuck_other": "cast nothing", "out_of_gas": "no spells"}
    if r.stall:
        print("\n  turns that went nowhere (share of games):")
        print("  turn  " + "  ".join(f"{names[k]:>13}" for k in names))
        for t in range(T):
            print(f"  {t + 1:>4}  " + "  ".join(f"{100 * r.stall.get(k, [0] * T)[t]:12.0f}%" for k in names))
    if r.dead:
        print("\n  stuck in hand 3+ turns (share of games drawn): " +
              ", ".join(f"{k} {100 * v:.0f}%" for k, v in list(r.dead.items())[:10]))
    gaps = {**{k: v for k, v in cov["partial"].items()}, **{k: ["no Forge script"] for k in cov["missing"]}}
    for k, v in r.unsupported.items():
        gaps.setdefault(k, []).extend(x for x in v if x not in gaps.get(k, []))
    if gaps:
        print("\n  not run exactly:")
        for k, v in sorted(gaps.items()):
            print(f"    {k}: {', '.join(sorted(set(v)))}")


def cmd_lands(args):
    """Land-count sweep and colour odds by turn."""
    from . import tune
    deck = _load(args)
    prof = _profile(args, deck)
    if args.turns:
        prof.max_turn = args.turns
    db = _db(args)
    prof.kits += _extra_kits(args, deck, prof, db)
    mull = 0 if args.no_mulligan else prof.mulligans

    def sim_for(d):
        return _sim_for(d, prof, db, mull, args=args)
    sweep = tune.land_sweep(deck, prof, db, sim_for, games=args.games, seed=args.seed, span=args.span)
    odds, need = tune.colour_odds(deck, db, sim_for(deck), games=max(2000, args.games))
    if args.json:
        print(json.dumps({"kind": "lands", "sweep": sweep, "colours": odds, "pips": need}))
        return
    T = prof.max_turn
    print(f"Land count (games set up to win by turn {T}, change vs now ± 95%):")
    base = next(x for x in sweep if x["change"] == 0)
    for x in sweep:
        d = x["by_turn"][T - 1] - base["by_turn"][T - 1]
        print(f"  {x['lands']:>3} lands  {100 * x['by_turn'][T - 1]:5.1f}%  {100 * d:+5.1f} ±{196 * x['se'][T - 1]:.1f}")
    print("\nChance of a land for each colour by turn:")
    for col, by in odds.items():
        print(f"  {col} ({need.get(col, 0)} pips): " + "  ".join(f"T{t} {100 * v:.0f}%" for t, v in by.items()))


def cmd_compare(args):
    deck = _load(args)
    prof = _profile(args, deck)
    if args.turns:
        prof.max_turn = args.turns
    db = _db(args)
    prof.kits += _extra_kits(args, deck, prof, db, adds=args.add or [])
    if not any(not k.engine for k in prof.kits) and not prof.thresholds:
        sys.exit("No win lines: pass --profile, --win \"A + B + C\", --auto-wincons, --alt or --damage.")
    mull = 0 if args.no_mulligan else prof.mulligans
    a = _sim_for(deck, prof, db, mull, args=args)
    b = _sim_for(deck, prof, db, mull, swap=(args.cut or [], args.add or []), args=args)
    ra, rb = run_parallel(a, args.games, args.seed, args.workers, sim_b=b)
    label = " ".join([f"+{x}" for x in args.add or []] + [f"-{x}" for x in args.cut or []])
    if args.csv:
        _write_csv(args.csv, ["turn", "current", label, "difference_points"],
                   [[t, f"{x:.4f}", f"{y:.4f}", f"{100 * (y - x):.2f}"]
                    for t, (x, y) in enumerate(zip(ra.cumulative(), rb.cumulative()), 1)])
    if args.json:
        print(json.dumps({"kind": "compare", "label": label, "a": ra.to_dict(), "b": rb.to_dict()}))
        return
    _print_result("current", ra, ra.games, kits=False)
    _print_result(f"with {label}", rb, rb.games)
    print("\n  difference (same shuffles):")
    for t, (x, y) in enumerate(zip(ra.cumulative(), rb.cumulative()), 1):
        print(f"    by turn {t}: {100 * (y - x):+.1f} points")


def _filters(args) -> Filters:
    return Filters(max_price=getattr(args, "max_price", None),
                   game_changers="none" if getattr(args, "no_game_changers", False) else "auto",
                   gc_limit=getattr(args, "gc_limit", None), max_mv=getattr(args, "max_mv", None))


def _add_filter_args(p):
    p.add_argument("--max-price", type=float, metavar="USD", help="only suggest cards up to this price (cheapest printing)")
    p.add_argument("--no-game-changers", action="store_true", help="never suggest Game Changers")
    p.add_argument("--gc-limit", type=int, metavar="N",
                   help="Game Changer cap for the deck (default: by bracket: 0 for exhibition/core, 3 for upgraded)")


def cmd_wincons(args):
    deck = _load(args)
    db = _db(args)
    prof = _profile(args, deck) if args.profile else None
    if getattr(args, "json", False):
        print(json.dumps(wincons.report_data(deck, db, limit=args.count)))
        return
    try:
        print(wincons.format_report(deck, db, prof.known_cards() if prof else None, limit=args.count))
        if args.write_kits:
            kits = wincons.auto_kits(deck, db)
            with open(args.write_kits, "w") as f:
                f.write("# Win lines found by Commander Spellbook. Paste into a profile, or include with\n"
                        "# goldfish sim --auto-wincons.\n\n" + wincons.kits_to_toml(kits))
            print(f"\nWrote {len(kits)} kits to {args.write_kits}")
    except FetchError as e:
        sys.exit(f"Couldn't reach Commander Spellbook/EDHREC: {e}")


def cmd_limited(args):
    from . import limited as lim
    try:
        pool_deck = load_deck(_read_source(args.deck))
    except ImportFailed as e:
        sys.exit(f"Import failed: {e}")
    pool = pool_deck.main.copy()
    for c in pool_deck.commanders + list(pool_deck.side):   # sealed pools have no sections that matter
        pool[c] += pool_deck.side.get(c, 1) if c in pool_deck.side else 1
    db = _db(args)
    missing = db.ensure(set(pool), prices=True)
    if missing:
        print(f"warning: Scryfall didn't recognise: {', '.join(missing)}", file=sys.stderr)
    pool = {n: q for n, q in pool.items() if db.get(n) and "basic" not in db.get(n).type_line.lower()}
    ratings, source = {}, "built-in estimate"
    if args.ratings:
        ratings = lim.load_ratings_file(args.ratings)
        source = f"your file ({len(ratings)} cards)"
    elif not args.no_17lands:
        code = args.set or lim.pool_set_code(pool, db)
        if code:
            got = lim.seventeen_lands(code, args.draft_format)
            if got:
                ratings, source = got, f"17lands {code.upper()} {args.draft_format}"
            else:
                source = f"built-in estimate (no 17lands data for {code.upper()})"
    builds = lim.build_options(pool, db, ratings, n_options=args.options, allow_splash=not args.no_splash)
    if not builds:
        sys.exit("Couldn't build a deck: the pool needs at least ~18 playables in two colours.")
    if args.clock_games:
        for b in builds:
            b.clock = lim.goldfish_clock(b, db, games=args.clock_games)
    if args.json:
        print(json.dumps({"kind": "limited", "ratings": source, "builds": [
            {"label": b.label, "colors": b.colors, "splash": b.splash, "score": b.score, "creatures": b.creatures,
             "removal": b.removal, "curve": {str(k): v for k, v in b.curve.items()}, "notes": b.notes,
             "spells": [{"name": n, "mv": db.get(n).mv, "type": db.get(n).main_type} for n in b.spells],
             "lands": dict(b.lands), "clock": b.clock, "text": b.to_text()} for b in builds]}))
        return
    print(lim.format_builds(builds, db, source))
    if args.write:
        base, ext = os.path.splitext(args.write)
        for i, b in enumerate(builds, 1):
            path = f"{base}-{i}{ext or '.txt'}"
            with open(path, "w") as f:
                f.write(b.to_text())
            print(f"wrote {path}", file=sys.stderr)


def cmd_suggest(args):
    deck = _load(args)
    db = _db(args)
    fmt = FORMATS[args.format] if args.format else guess_format(deck)
    if not fmt.edhrec:
        sys.exit(f"suggest compares with EDHREC's Commander data, so it only works for Commander-style formats "
                 f"({fmt.name} given). sim, compare, optimize, mulligan and wincons work for every format.")
    protect = set()
    if args.profile:
        protect = _profile(args, deck).known_cards()
    two = 0
    try:  # never suggest cutting pieces of a combo that's already complete
        inc = wincons.spellbook(deck, db=db)["included"]
        protect |= {c for cb in inc for c in cb.cards}
        two = sum(1 for cb in inc if wincons.combo_size(cb) <= 2 and cb.wins)
    except FetchError:
        pass
    try:
        r = suggest(deck, db, theme=args.theme, count=args.count, protect=protect,
                    scryfall_fill=not args.no_scryfall, max_mv=args.max_mv, bracket=args.bracket,
                    filters=_filters(args), two_card=two)
    except (FetchError, ValueError) as e:
        sys.exit(str(e))
    if getattr(args, "json", False):
        from .suggest import report_json
        print(json.dumps(report_json(r)))
        return
    print(format_report(r))



def cmd_top16(args):
    from . import edhtop16
    from .suggest import BRACKETS, FAST_MANA_GC, bracket_number, deck_bracket
    deck = _load(args)
    if not deck.commanders:
        sys.exit("EDH Top 16 covers Commander decks: no commander found in the list.")
    db = _db(args)
    db.ensure(deck.all_names(), prices=True)
    n = bracket_number(args.bracket)
    if n is None and args.bracket == "auto":
        gc = sum(1 for c in deck.main if db.get(c) and db.get(c).game_changer)
        try:
            two = sum(1 for cb in wincons.spellbook(deck, db=db)["included"] if cb.wins and wincons.combo_size(cb) <= 2)
        except FetchError:
            two = 0
        n = deck_bracket(gc, sum(1 for c in deck.main if c in FAST_MANA_GC), two)
    try:
        r = edhtop16.report(deck, db, BRACKETS.get(n), min_play=args.min_play, count=args.count)
    except FetchError as e:
        sys.exit(str(e))
    r["bracket"] = n
    if args.json:
        print(json.dumps(r))
        return
    print(f"EDH Top 16 — {r['commander']}: {r['entries']} tournament entries, {r['top_cuts']} top cuts ({r['source']})")
    if not r["staples_known"]:
        print("No staples data (too few entries).")
        return
    print(f"You play {r['shared']} of its {r['staples_known']} most-played cards.\n")
    print("Played in tournament lists, not in yours:")
    for m in r["missing"]:
        print(f"  {100 * m['play']:5.1f}%  {m['name']}" + ("  [Game Changer]" if m["game_changer"] else ""))
    print("\nIn your list, rare or absent in tournament lists:")
    for m in r["rare"]:
        rate = "—" if m["play"] is None else f"{100 * m['play']:.0f}%"
        print(f"  {rate:>5}  {m['name']}")


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.fn(args)


def build_parser():
    ap = argparse.ArgumentParser(prog="goldfish", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, sim=True):
        p.add_argument("deck", help="decklist: URL (Moxfield/Archidekt/MTGGoldfish/ManaBox/MTGO), file path "
                                    "(.txt or MTGO .dek), '-' for stdin, or the pasted list in quotes")
        p.add_argument("--commander", action="append", help="commander name (repeat for partners)")
        p.add_argument("--profile", help="profile TOML (path, or a name from profiles/, e.g. uugguu)")
        p.add_argument("--offline", action="store_true", help="use cached card data only")
        p.add_argument("--format", choices=list(FORMATS), help="format (default: from the profile, or guessed from the list)")
        if sim:
            p.add_argument("--games", type=int, default=2000)
            p.add_argument("--seed", type=int, default=1)
            p.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
            p.add_argument("--turns", type=int, help="last turn to check (default from profile, 5)")
            p.add_argument("--no-mulligan", action="store_true")
            p.add_argument("--json", action="store_true")
            p.add_argument("--csv", metavar="FILE", help="also write the results as CSV")
            p.add_argument("--no-colors", action="store_true", help="don't check coloured mana for spells")
            p.add_argument("--no-auto-roles", action="store_true",
                           help="don't guess roles (mana, tutors, draw) for cards the profile doesn't mention")
            p.add_argument("--win", action="append", metavar='"A + B + C"',
                           help="a winning board state to count (commander allowed; 'A|B' for alternatives)")
            p.add_argument("--auto-wincons", action="store_true", default=True,
                           help="count every winning combo Commander Spellbook finds in the deck (on by default)")
            p.add_argument("--no-auto-wincons", dest="auto_wincons", action="store_false",
                           help="only count the profile's lines and --win")
            p.add_argument("--no-damage-race", action="store_true",
                           help="don't count wins by combat damage and drains")
            p.add_argument("--alt", action="append", metavar='"CARD=NEEDS"',
                           help="alternate-win card and the infinite resource it needs (mana, life, creatures, "
                                "death, draw, treasures, artifacts, storm, etb), e.g. \"Helix Pinnacle=mana\"")
            p.add_argument("--no-auto-altwins", action="store_true",
                           help="don't automatically use known alternate-win cards found in the deck")
            p.add_argument("--damage", type=int, nargs="?", const=0, metavar="N",
                           help="also win by dealing N total combat damage (default: life x opponents)")
            p.add_argument("--power", type=int, nargs="?", const=0, metavar="N",
                           help="also win with N power attacking in one turn (default: life x opponents)")
            p.add_argument("--commander-damage", type=int, nargs="?", const=0, metavar="N",
                           help="also count N commander damage (default 21: kills one opponent)")
            p.add_argument("--life", type=int, help="starting life (default from the format)")
            p.add_argument("--play", action="store_true", help="1v1: simulate going first (skip the first draw)")
            p.add_argument("--draw", action="store_true", help="1v1: simulate going second")
            p.add_argument("--opponents", type=int, help="number of opponents (default from the format)")
            p.add_argument("--disruption", choices=["none", "light", "typical", "heavy"], default="none",
                           help="opponents who interact: how often each draws removal or a counterspell (default none: goldfish)")

    p = sub.add_parser("import", help="load a deck and print it as a normalised list")
    common(p, sim=False)
    p.set_defaults(fn=cmd_import)

    p = sub.add_parser("sim", help="goldfish win rates by turn")
    common(p)
    p.set_defaults(fn=cmd_sim)

    p = sub.add_parser("compare", help="paired test of adding/cutting cards")
    common(p)
    p.add_argument("--add", action="append", help="card to add (repeatable)")
    p.add_argument("--cut", action="append", help="card to cut (repeatable)")
    p.set_defaults(fn=cmd_compare)

    p = sub.add_parser("lands", help="land-count sweep and colour odds by turn")
    common(p)
    p.add_argument("--span", type=int, default=3, help="test this many lands fewer and more")
    p.set_defaults(fn=cmd_lands, games=2000)

    p = sub.add_parser("engine", help="play games with the full rules engine (Forge card scripts), next to the simulator")
    common(p)
    p.add_argument("--add", action="append", help="card to add (repeatable)")
    p.add_argument("--cut", action="append", help="card to cut (repeatable)")
    p.add_argument("--time-limit", type=float, help="stop after this many seconds")
    p.set_defaults(fn=cmd_engine, games=200)

    p = sub.add_parser("optimize", help="rank candidate adds and find the cards that matter least")
    common(p)
    p.add_argument("--try", dest="try_card", action="append", metavar="CARD", help="a card to test (repeatable)")
    p.add_argument("--only-try", action="store_true", help="test only the --try cards")
    p.add_argument("--candidates", type=int, default=25, help="max candidates to test")
    p.add_argument("--spellbook-candidates", type=int, default=15,
                   help="how many one-card-away combo pieces from Commander Spellbook to include")
    p.add_argument("--replace", metavar="CARD", help="card the candidates replace when the deck is full")
    p.add_argument("--cuts", action="store_true", help="also rank every card by leave-one-out value")
    p.add_argument("--include-lands", action="store_true", help="include lands in --cuts")
    p.add_argument("--objective", choices=["reliable", "fast", "balanced"], default="reliable",
                   help="what 'better' means: most wins by the last turn (default), earliest wins, or the whole curve")
    p.add_argument("--show", type=int, default=15)
    _add_filter_args(p)
    p.set_defaults(fn=cmd_optimize, games=1500)

    p = sub.add_parser("mulligan", help="find the keep rule that wins most")
    common(p)
    p.add_argument("--show", type=int, default=10)
    p.set_defaults(fn=cmd_mulligan, games=1500)

    p = sub.add_parser("limited", help="build 2-3 Limited decks from a sealed pool or draft picks")
    p.add_argument("deck", help="the card pool: file, '-' for stdin, or pasted text")
    p.add_argument("--options", type=int, default=3, help="how many decks to build")
    p.add_argument("--ratings", metavar="CSV", help="your own ratings: name,rating (0-5), or a 17lands export")
    p.add_argument("--set", help="set code for 17lands ratings (default: the pool's main set)")
    p.add_argument("--draft-format", default="PremierDraft", help="17lands format, e.g. PremierDraft, Sealed")
    p.add_argument("--no-17lands", action="store_true", help="use the built-in rating estimate only")
    p.add_argument("--no-splash", action="store_true")
    p.add_argument("--clock-games", type=int, default=1000, help="games to goldfish each deck (0 to skip)")
    p.add_argument("--write", metavar="FILE.txt", help="save each deck as FILE-1.txt, FILE-2.txt, ...")
    p.add_argument("--json", action="store_true")
    p.add_argument("--offline", action="store_true")
    p.set_defaults(fn=cmd_limited)

    p = sub.add_parser("wincons", help="find win conditions: Commander Spellbook + EDHREC combos")
    common(p, sim=False)
    p.add_argument("--count", type=int, default=15)
    p.add_argument("--write-kits", metavar="FILE.toml", help="save the found combos as profile kits")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_wincons)

    p = sub.add_parser("suggest", help="types/mana values to add or cut, with card suggestions")
    common(p, sim=False)
    p.add_argument("--theme", help="EDHREC theme slug, e.g. clones, reanimator (listed in the report)")
    p.add_argument("--count", type=int, default=10)
    p.add_argument("--max-mv", type=int, help="only suggest cards up to this mana value")
    p.add_argument("--bracket", default="auto",
                   choices=["auto", "all", "1", "2", "3", "4", "5", "exhibition", "core", "upgraded", "optimized", "cedh"],
                   help="Commander bracket 1-5: limits Game Changers / fast mana / two-card combos in suggestions and "
                        "picks the EDHREC decks to compare with (auto: the bracket your deck is in now)")
    _add_filter_args(p)
    p.add_argument("--no-scryfall", action="store_true", help="skip the Scryfall gap-filling search")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_suggest)

    p = sub.add_parser("profile", help="write a profile for any deck from what the engine detects (and optionally an LLM)")
    common(p, sim=False)
    p.add_argument("--write", metavar="FILE.toml")
    p.add_argument("--prompt", action="store_true", help="print the LLM prompt (guide + deck + draft) instead")
    p.add_argument("--llm", metavar="ollama:MODEL", help="ask a local open model (Ollama) for extra win lines, e.g. ollama:qwen2.5:14b")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=lambda a: __import__("goldfish.autoprofile", fromlist=["x"]).cmd_profile(a))

    p = sub.add_parser("top16", help="what cEDH tournament lists for your commander play (EDH Top 16)")
    common(p, sim=False)
    p.add_argument("--bracket", default="auto", help="1-5 or auto: hide cards the bracket can't fit")
    p.add_argument("--min-play", type=float, default=0.15, help="smallest play rate to list (0-1)")
    p.add_argument("--count", type=int, default=30)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_top16)
    return ap


if __name__ == "__main__":
    main()
