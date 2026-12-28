"""Command line: goldfish import | sim | compare | suggest"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from .cards import CardDB
from .importers import ImportFailed, load_deck
from .net import FetchError
from .profile import Profile, load_profile
from .sim import EMPTY, Simulator, run_parallel, wilson
from .suggest import format_report, suggest
from . import wincons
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
    return deck


def _profile(args, deck) -> Profile:
    if args.profile:
        path = args.profile
        if not os.path.exists(path):
            cand = os.path.join(HERE, "profiles", path if path.endswith(".toml") else path + ".toml")
            if os.path.exists(cand):
                path = cand
        return load_profile(path)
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
    if getattr(args, "auto_wincons", False):
        union = Deck(commanders=list(deck.commanders), main=deck.main.copy())
        for a in adds:
            union.main[a] += 1
        try:
            auto = wincons.auto_kits(union, db)
            print(f"  + {len(auto)} winning combos from Commander Spellbook", file=sys.stderr)
            kits += auto
        except FetchError as e:
            print(f"warning: Commander Spellbook unavailable ({e})", file=sys.stderr)
    return kits


def _sim_for(deck, profile, db, mulligans, swap=None) -> Simulator:
    cards = deck.cards()
    if swap:
        cuts, adds = swap
        for c, a in zip(cuts, adds):
            if c in cards:
                cards[cards.index(c)] = a
            elif EMPTY in cards or len(cards) < 99:
                cards.append(a)
            else:
                sys.exit(f"Can't cut {c!r}: it isn't in the deck.")
        for a in adds[len(cuts):]:
            if len(cards) >= 99:
                sys.exit("Deck is full: give a --cut for every --add.")
            cards.append(a)
    names = set(cards) | set(deck.commanders) | profile.known_cards()
    missing = db.ensure(names)
    missing = [m for m in missing if m in set(cards) | set(deck.commanders)]
    if missing:
        print(f"warning: Scryfall didn't recognise: {', '.join(missing)}", file=sys.stderr)
    cmd_name = profile.commander or (deck.commanders[0] if deck.commanders else None)
    if not cmd_name or db.get(cmd_name) is None:
        sys.exit("No commander: add a Commander section to the list, or pass --commander.")
    return Simulator(cards, db.get(cmd_name), db, profile, mulligans=mulligans)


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
        line = f"  {r:<13}{deck_roles[r]:>9}{deck_roles[r] / 99:>8.0%}"
        for t in turns:
            line += f"{res.role_games[t].get(r, 0) / n:>11.0%}"
        line += f"{res.role_cards[turns[-1]].get(r, 0) / n:>11.1f}"
        print(line)
    print("  (roles come from your profile plus rules-text matching; a card can have several)")


def cmd_import(args):
    deck = _load(args)
    db = _db(args)
    missing = db.ensure(deck.all_names())
    print(deck.to_text(), end="")
    print(f"\n# {sum(deck.main.values())} cards + {len(deck.commanders)} commander(s) = {deck.size}", file=sys.stderr)
    if missing:
        print(f"# not found on Scryfall: {', '.join(missing)}", file=sys.stderr)


def cmd_sim(args):
    deck = _load(args)
    prof = _profile(args, deck)
    if args.turns:
        prof.max_turn = args.turns
    db = _db(args)
    prof.kits += _extra_kits(args, deck, prof, db)
    if not prof.kits:
        sys.exit("No win lines: pass --profile, --win \"A + B + C\", or --auto-wincons.")
    sim = _sim_for(deck, prof, db, 0 if args.no_mulligan else 3)
    t0 = time.time()
    res, _ = run_parallel(sim, args.games, args.seed, args.workers)
    if args.json:
        print(json.dumps({"games": res.games, "by_turn": res.cumulative(), "by_kit": dict(res.by_kit),
                          "deck_roles": dict(sim.deck_roles()),
                          "roles_seen": {f"T{t}": {r: v / res.games for r, v in c.items()} for t, c in res.role_games.items()}},
                         indent=2))
        return
    _print_result(deck.name or "deck", res, res.games)
    _print_roles(sim, res)
    empties = sim.cards.count(EMPTY)
    if empties:
        print(f"  note: {empties} empty slot(s) counted as blank cards (deck has {deck.size} of 100)")
    print(f"  ({time.time() - t0:.0f}s)")


def cmd_compare(args):
    deck = _load(args)
    prof = _profile(args, deck)
    if args.turns:
        prof.max_turn = args.turns
    db = _db(args)
    prof.kits += _extra_kits(args, deck, prof, db, adds=args.add or [])
    if not prof.kits:
        sys.exit("No win lines: pass --profile, --win \"A + B + C\", or --auto-wincons.")
    mull = 0 if args.no_mulligan else 3
    a = _sim_for(deck, prof, db, mull)
    b = _sim_for(deck, prof, db, mull, swap=(args.cut or [], args.add or []))
    ra, rb = run_parallel(a, args.games, args.seed, args.workers, sim_b=b)
    _print_result("current", ra, ra.games, kits=False)
    label = " ".join([f"+{x}" for x in args.add or []] + [f"-{x}" for x in args.cut or []])
    _print_result(f"with {label}", rb, rb.games)
    print("\n  difference (same shuffles):")
    for t, (x, y) in enumerate(zip(ra.cumulative(), rb.cumulative()), 1):
        print(f"    by turn {t}: {100 * (y - x):+.1f} points")


def cmd_wincons(args):
    deck = _load(args)
    db = _db(args)
    prof = _profile(args, deck) if args.profile else None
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


def cmd_suggest(args):
    deck = _load(args)
    db = _db(args)
    protect = set()
    if args.profile:
        protect = _profile(args, deck).known_cards()
    try:  # never suggest cutting pieces of a combo that's already complete
        protect |= {c for cb in wincons.spellbook(deck)["included"] for c in cb.cards}
    except FetchError:
        pass
    try:
        r = suggest(deck, db, theme=args.theme, count=args.count, protect=protect,
                    scryfall_fill=not args.no_scryfall, max_mv=args.max_mv, bracket=args.bracket)
    except (FetchError, ValueError) as e:
        sys.exit(str(e))
    print(format_report(r))



def main(argv=None):
    ap = argparse.ArgumentParser(prog="goldfish", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, sim=True):
        p.add_argument("deck", help="decklist: URL (Moxfield/Archidekt/MTGGoldfish/ManaBox/MTGO), file path "
                                    "(.txt or MTGO .dek), '-' for stdin, or the pasted list in quotes")
        p.add_argument("--commander", action="append", help="commander name (repeat for partners)")
        p.add_argument("--profile", help="profile TOML (path, or a name from profiles/, e.g. uugguu)")
        p.add_argument("--offline", action="store_true", help="use cached card data only")
        if sim:
            p.add_argument("--games", type=int, default=2000)
            p.add_argument("--seed", type=int, default=1)
            p.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
            p.add_argument("--turns", type=int, help="last turn to check (default from profile, 5)")
            p.add_argument("--no-mulligan", action="store_true")
            p.add_argument("--json", action="store_true")
            p.add_argument("--win", action="append", metavar='"A + B + C"',
                           help="a winning board state to count (commander allowed; 'A|B' for alternatives)")
            p.add_argument("--auto-wincons", action="store_true",
                           help="also count every winning combo Commander Spellbook finds in the deck")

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

    p = sub.add_parser("wincons", help="find win conditions: Commander Spellbook + EDHREC combos")
    common(p, sim=False)
    p.add_argument("--count", type=int, default=15)
    p.add_argument("--write-kits", metavar="FILE.toml", help="save the found combos as profile kits")
    p.set_defaults(fn=cmd_wincons)

    p = sub.add_parser("suggest", help="types/mana values to add or cut, with card suggestions")
    common(p, sim=False)
    p.add_argument("--theme", help="EDHREC theme slug, e.g. clones, reanimator (listed in the report)")
    p.add_argument("--count", type=int, default=10)
    p.add_argument("--max-mv", type=int, help="only suggest cards up to this mana value")
    p.add_argument("--bracket", default="auto",
                   choices=["auto", "all", "exhibition", "core", "upgraded", "optimized", "cedh"],
                   help="which EDHREC decks to compare with (auto guesses from Game Changers and land count)")
    p.add_argument("--no-scryfall", action="store_true", help="skip the Scryfall gap-filling search")
    p.set_defaults(fn=cmd_suggest)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
