"""Full-deck analysis for the web page: the steps behind one "Run".

The page runs Simulate and Mulligans with the usual commands, then these steps to build an
optimized list:

  meta    deck facts: interaction pieces, cards the simulator uses, candidate adds
  values  leave-one-out value of some cards (the page splits the list across its workers)
  adds    value of some candidate adds, each put in place of a card that does nothing in the sim
  plan    pick swaps (best adds in, least valuable cards out), keeping a minimum of interaction

Then the page checks the whole new list against the old one with `compare` (same shuffles).
Each worker keeps its prepared deck between steps, so Commander Spellbook and Scryfall are only
read once per worker.
"""

from __future__ import annotations

import hashlib
import json
import shlex

from . import cli, wincons
from . import optimize as opt
from .decklist import Deck
from .net import FetchError
from .profile import auto_fill
from .sim import EMPTY
from .suggest import interaction_floor, BRACKETS, FAST_MANA_GC, Filters, bracket_number, deck_bracket, role_tags

INTERACTION = {"removal", "counterspell", "board wipe"}
_CTX: dict = {}


class Ctx:
    def __init__(self, argv: list[str], max_price=None, no_gc=False, bracket=None):
        args = cli.build_parser().parse_args(["sim", "/tmp/deck.txt"] + argv)
        self.args = args
        deck, prof, db = cli._prepared(args)
        self.deck, self.prof, self.db = deck, prof, db
        prof.kits += cli._extra_kits(args, deck, prof, db)
        # cards one away from a winning Commander Spellbook combo: their combos must be known to the
        # simulator for the candidate to count
        self.near: list[str] = []
        self.near_two: set[str] = set()        # cards that would complete a two-card combo
        self.two_card: list[list[str]] = []     # two-card winning combos already in the deck
        try:
            near = {}
            sb = wincons.spellbook(deck, db=db)
            self.two_card = [cb.cards + (["(commander)"] if cb.needs_commander else [])
                             for cb in sb["included"] if cb.wins and wincons.combo_size(cb) <= 2]
            for cb in sb["almost"]:
                if len(cb.missing) == 1 and cb.wins and wincons.combo_size(cb) <= 2:
                    self.near_two.add(cb.missing[0])
                if len(cb.missing) == 1 and cb.wins and not cb.conditional:
                    near[cb.missing[0]] = max(near.get(cb.missing[0], 0), cb.popularity)
            self.near = [c for c, _ in sorted(near.items(), key=lambda kv: -kv[1])][:15]
            if self.near:
                union = Deck(commanders=list(deck.commanders), main=deck.main.copy())
                for c in self.near:
                    union.main[c] += 1
                have = {k.name for k in prof.kits}
                prof.kits += [k for k in wincons.auto_kits(union, db) if k.name not in have]
        except FetchError:
            pass
        self.sim = cli._sim_for(deck, prof, db, prof.mulligans, args=args)
        self.cmd = self.sim.commander if self.sim.has_commander else None
        self.identity = set(self.cmd.color_identity) if self.cmd else set("WUBRG")
        self.filters = Filters(max_price=max_price, game_changers="none" if no_gc else "auto")
        db.ensure(set(deck.main), prices=True)
        self.gc_now = sum(1 for n, q in deck.main.items() if db.get(n) and db.get(n).game_changer)
        self.fast_now = sum(1 for n in deck.main if n in FAST_MANA_GC)
        self.deck_bracket = deck_bracket(self.gc_now, self.fast_now, len(self.two_card)) if self.sim.fmt.edhrec else None
        self.bracket = bracket_number(bracket) or self.deck_bracket
        self.turn = prof.max_turn
        self._base = {}

    def sim_opts(self):
        opt.SIM_OPTS.clear()
        opt.SIM_OPTS.update(fmt=self.sim.fmt, on_play=self.sim.on_play, extra_hand=self.sim.extra_hand,
                            disruption=self.sim.disruption)

    def base(self, games, seed):
        key = (games, seed)
        if key not in self._base:
            self.sim_opts()
            self._base[key] = opt._run(self.sim.cards, self.cmd, self.db, self.prof, games, seed, 1,
                                       colors=self.sim.check_colors)
        return self._base[key]

    def run(self, cards, games, seed):
        self.sim_opts()
        return opt._run(cards, self.cmd, self.db, self.prof, games, seed, 1, colors=self.sim.check_colors)


def _ctx(req) -> Ctx:
    key = hashlib.sha1(json.dumps([req.get("deck"), req.get("profile"), req.get("args"),
                                   req.get("max_price"), req.get("no_gc"), req.get("bracket")]).encode()).hexdigest()
    if key not in _CTX:
        _CTX.clear()
        argv = shlex.split(req.get("args") or "")
        if (req.get("profile") or "").strip():
            argv += ["--profile", "/tmp/profile.toml"]
        _CTX[key] = Ctx(argv, req.get("max_price"), bool(req.get("no_gc")), req.get("bracket"))
    return _CTX[key]


def is_interaction(c) -> bool:
    return bool(c and role_tags(c) & INTERACTION)


def meta(ctx: Ctx, extra: list[str], limit: int = 20, owned: set | None = None) -> dict:
    deck, db, prof = ctx.deck, ctx.db, ctx.prof
    flat = [n for x in extra for n in (x if isinstance(x, list) else [x])]
    db.ensure(set(flat) | set(ctx.near), prices=ctx.filters.max_price is not None)
    used = prof.known_cards() | {n for k in prof.kits for n in k.setup} | set(prof.keep_if_any or ())
    if prof.thresholds:
        used |= {n for n in deck.main if db.get(n) and db.get(n).is_type("creature")}
    cards = []
    for n, q in sorted(deck.main.items()):
        c = db.get(n)
        if c is None:
            continue
        cards.append({"name": n, "count": q, "mv": c.mv, "type": c.main_type, "land": c.is_land,
                      "interaction": is_interaction(c), "used": n in used and not c.is_land,
                      "gc": bool(c.game_changer), "fast": n in FAST_MANA_GC,
                      "roles": sorted(ctx.sim.roles.get(n, ()) | role_tags(c))})
    fmt = ctx.sim.fmt
    rules = BRACKETS.get(ctx.bracket) if fmt.edhrec else None
    no_gc = ctx.filters.game_changers == "none"
    in_deck = set(deck.main) | set(deck.commanders)
    seen, cands = set(), []
    # take candidates from each source in turn: one-away combo cards, cards the profile knows,
    # and the page's extras (EDH Top 16 staples, EDHREC recommendations)
    sources = [list(ctx.near), sorted(prof.known_cards() - in_deck)] + \
        ([list(x) for x in extra] if extra and isinstance(extra[0], list) else [list(extra)])
    order = []
    for i in range(max(map(len, sources)) if sources else 0):
        order += [src[i] for src in sources if i < len(src)]
    for n in order:
        c = db.get(n)
        if n in seen or n in in_deck or c is None or c.is_land:
            continue
        seen.add(n)
        if owned is not None and n.lower() not in owned and n.split(" // ")[0].lower() not in owned:
            continue
        if not set(c.color_identity) <= ctx.identity:
            continue
        if fmt.legality and c.legalities and c.legalities.get(fmt.legality) not in ("legal", "restricted"):
            continue
        if not ctx.filters.ok(c, None) or (no_gc and c.game_changer):
            continue
        if rules:     # bracket: what can never fit (Game Changers can still come in for a Game Changer)
            if c.game_changer and rules["gc"] == 0:
                continue
            if n in FAST_MANA_GC and rules["fast"] == 0:
                continue
            if n in ctx.near_two and not rules["two_card"]:
                continue
        cands.append(n)
    cands = cands[:limit]
    auto_fill(prof, set(cands), db, "".join(sorted(ctx.identity)))
    # the slot each candidate is tested in: a card the simulator never uses (worth the same as a blank)
    filler = next((x["name"] for x in cards if not x["used"] and not x["land"] and not x["interaction"]), None) \
        or next((x["name"] for x in cards if not x["used"] and not x["land"]), None)
    flags = {n: {"gc": bool(db.get(n).game_changer), "fast": n in FAST_MANA_GC, "price": db.get(n).price} for n in cands}
    cand_roles = {n: sorted(role_tags(db.get(n))) for n in cands}
    bracket = None
    if rules:
        bracket = {"number": ctx.bracket, "name": rules["name"], "gc_limit": rules["gc"], "fast_limit": rules["fast"],
                   "two_card_ok": rules["two_card"], "deck_bracket": ctx.deck_bracket, "gc": ctx.gc_now,
                   "fast": ctx.fast_now, "two_card": ctx.two_card,
                   "game_changers": sorted(n for n in deck.main if db.get(n) and db.get(n).game_changer)}
    return {"kind": "meta", "turn": ctx.turn, "cards": cards, "candidates": cands, "filler": filler,
            "flags": flags, "bracket": bracket, "candidate_roles": cand_roles,
            "commanders": deck.commanders, "format": fmt.name, "singleton": bool(fmt.commander),
            "interaction": sum(x["count"] for x in cards if x["interaction"]),
            "interaction_floor": interaction_floor(ctx.bracket or ctx.deck_bracket) if fmt.edhrec else None,
            "near": [n for n in ctx.near if n in cands]}


def values(ctx: Ctx, names: list[str], games: int, seed: int) -> dict:
    variants = []
    for n in names:
        if n not in ctx.sim.cards:
            continue
        v = list(ctx.sim.cards)
        v[v.index(n)] = EMPTY
        variants.append((n, v))
    res = opt.screened(lambda c, g: ctx.run(c, g, seed), lambda g: ctx.base(g, seed), variants, games, seed)
    T = len(res[0][2]) if res else 0
    out = [{"card": n, "delta": d, "games": r.games, "se": se, "sure": opt.sureness(d[T - 1], se[T - 1]) if T else "unclear"}
           for n, r, d, full, se in res]
    return {"kind": "values", "base": ctx.base(games, seed).cumulative(), "games": games, "values": out}


def combos(ctx: Ctx, swaps: list[dict], games: int, seed: int, objective: str = "reliable", rounds: int = 0) -> dict:
    """Whole-list search over the planned swaps: play random subsets of them, fit how much each swap and each
    pair of swaps adds (least squares on the subsets' results), and pick the best subset. Catches swaps that
    only work together, or that get in each other's way, which one-at-a-time tests miss."""
    import random
    k = len(swaps)
    if k < 2:
        return {"kind": "combos", "best": [s["add"] for s in swaps], "note": "nothing to combine"}
    rng = random.Random(seed)
    base = ctx.base(games, seed)

    def variant(mask):
        v = list(ctx.sim.cards)
        for i, s in enumerate(swaps):
            if mask[i] and s["cut"] in v:
                v[v.index(s["cut"])] = s["add"]
        return v
    rounds = rounds or min(40, 4 * k + 8)
    rows = []
    masks = [tuple(1 for _ in range(k))] + [tuple(int(rng.random() < 0.5) for _ in range(k)) for _ in range(rounds - 1)]
    for m in masks:
        r = ctx.run(variant(m), games, seed)
        d = [y - x for x, y in zip(base.cumulative(), r.cumulative())]
        rows.append((m, opt.objective_score(d, objective)))
    # features: each swap, plus each pair (ridge regression, solved with plain Python)
    pairs = [(i, j) for i in range(k) for j in range(i + 1, k)] if k <= 8 else []
    def feats(m):
        return [1.0] + [float(x) for x in m] + [float(m[i] and m[j]) for i, j in pairs]
    X = [feats(m) for m, _ in rows]
    y = [v for _, v in rows]
    n = len(X[0])
    lam = 0.02
    A = [[sum(X[r][i] * X[r][j] for r in range(len(X))) + (lam if i == j and i else 0) for j in range(n)] for i in range(n)]
    b = [sum(X[r][i] * y[r] for r in range(len(X))) for i in range(n)]
    for i in range(n):                                  # Gauss-Jordan
        piv = max(range(i, n), key=lambda r: abs(A[r][i]))
        A[i], A[piv], b[i], b[piv] = A[piv], A[i], b[piv], b[i]
        if abs(A[i][i]) < 1e-12:
            continue
        f = A[i][i]
        A[i] = [x / f for x in A[i]]
        b[i] /= f
        for r in range(n):
            if r != i and A[r][i]:
                g = A[r][i]
                A[r] = [x - g * z for x, z in zip(A[r], A[i])]
                b[r] -= g * b[i]
    w = b
    best_m, best_v = None, -1e9
    import itertools
    for m in itertools.product((0, 1), repeat=k) if k <= 12 else masks:
        v = sum(a * c for a, c in zip(feats(m), w))
        if v > best_v:
            best_m, best_v = m, v
    rb = ctx.run(variant(best_m), games * 2, seed + 7)
    ra = ctx.run(variant(masks[0]), games * 2, seed + 7)
    b2 = ctx.base(games * 2, seed + 7)
    d_best = [y - x for x, y in zip(b2.cumulative(), rb.cumulative())]
    d_all = [y - x for x, y in zip(b2.cumulative(), ra.cumulative())]
    T = len(d_best)
    pair_fx = sorted(((w[1 + k + p], swaps[i]["add"], swaps[j]["add"]) for p, (i, j) in enumerate(pairs)), key=lambda t: -abs(t[0]))[:5]
    return {"kind": "combos", "best": [swaps[i]["add"] for i in range(k) if best_m[i]],
            "dropped": [swaps[i]["add"] for i in range(k) if not best_m[i]],
            "best_gain": d_best[T - 1], "best_se": opt.paired_se(b2, rb)[T - 1],
            "all_gain": d_all[T - 1], "all_se": opt.paired_se(b2, ra)[T - 1], "subsets": len(rows),
            "pairs": [{"a": a, "b": c, "effect": e} for e, a, c in pair_fx if abs(e) > 0.004]}


def deep(ctx: Ctx, meta_d: dict, value_list: list[dict], add_list: list[dict], plan_d: dict, games: int, seed: int,
         objective: str = "reliable", max_swaps: int = 8, samples: int = 0) -> dict:
    """Whole-deck search with a surrogate model. Plays many random multi-swap lists drawn from the best adds
    and the least valuable cards, fits how much each add and each cut changes the result (least squares), then
    builds the best list on that model and checks it against the one-swap-at-a-time plan with more games."""
    import random
    T = len(value_list[0]["delta"]) if value_list else 5
    rng = random.Random(seed)
    flags = meta_d.get("flags") or {}
    br = meta_d.get("bracket") or {}
    cards = {c["name"]: c for c in meta_d["cards"]}
    gc_now = sum(c["count"] for c in meta_d["cards"] if c.get("gc"))
    fast_now = sum(c["count"] for c in meta_d["cards"] if c.get("fast"))
    gc_room = (br.get("gc_limit") if br.get("gc_limit") is not None else 99) - gc_now
    fast_room = (br.get("fast_limit") if br.get("fast_limit") is not None else 99) - fast_now
    inter = sum(c["count"] for c in meta_d["cards"] if c.get("interaction"))
    floor = plan_d.get("interaction_floor") or 0
    gains = sorted(((opt.objective_score(a["delta"][:T], objective), a["card"]) for a in add_list), reverse=True)
    add_pool = [n for g, n in gains if g > -0.01 and not (flags.get(n, {}).get("gc") and gc_room <= 0)
                and not (flags.get(n, {}).get("fast") and fast_room <= 0)][:16]
    vals = sorted(((opt.objective_score(v["delta"][:T], objective), v["card"]) for v in value_list), reverse=True)
    cut_pool = [n for g, n in vals if n in cards and n not in (ctx.deck.commanders or [])
                and not (cards[n].get("interaction") and inter <= floor)][:16]
    if len(add_pool) < 2 or len(cut_pool) < 2:
        return {"kind": "deep", "note": "not enough candidates"}
    base = ctx.base(games, seed)

    def variant(adds_, cuts_):
        v = list(ctx.sim.cards)
        for a, c in zip(adds_, cuts_):
            if c in v:
                v[v.index(c)] = a
        return v
    samples = samples or 60
    X, y = [], []
    for _ in range(samples):
        k = rng.randint(1, min(max_swaps, len(add_pool), len(cut_pool)))
        a_ = rng.sample(add_pool, k)
        c_ = rng.sample(cut_pool, k)
        r = ctx.run(variant(a_, c_), games, seed)
        d = [q - p for p, q in zip(base.cumulative(), r.cumulative())]
        X.append([1.0] + [1.0 if n in a_ else 0.0 for n in add_pool] + [1.0 if n in c_ else 0.0 for n in cut_pool])
        y.append(opt.objective_score(d[:T], objective))
    w = _ridge(X, y, 0.05)
    wa = dict(zip(add_pool, w[1:1 + len(add_pool)]))
    wc = dict(zip(cut_pool, w[1 + len(add_pool):]))
    adds_sorted = sorted(add_pool, key=lambda n: -wa[n])
    cuts_sorted = sorted(cut_pool, key=lambda n: -wc[n])              # least harmful to cut first
    best_a, best_c = [], []
    for a, c in zip(adds_sorted, cuts_sorted):
        if len(best_a) >= max_swaps or wa[a] + wc[c] <= 0.002:
            break
        best_a.append(a)
        best_c.append(c)
    g2, s2 = games * 3, seed + 11
    b2 = ctx.base(g2, s2)
    out = {"kind": "deep", "samples": samples, "adds": best_a, "cuts": best_c,
           "effects": {"adds": {n: round(wa[n], 4) for n in adds_sorted}, "cuts": {n: round(wc[n], 4) for n in cuts_sorted}}}
    for key, (aa, cc) in (("deep", (best_a, best_c)), ("plan", ([x["add"] for x in plan_d.get("swaps", [])], [x["cut"] for x in plan_d.get("swaps", [])]))):
        if not aa:
            out[key] = {"gain": 0.0, "se": 0.0}
            continue
        r = ctx.run(variant(aa, cc), g2, s2)
        d = [q - p for p, q in zip(b2.cumulative(), r.cumulative())]
        out[key] = {"gain": d[T - 1], "se": opt.paired_se(b2, r)[T - 1], "score": opt.objective_score(d[:T], objective)}
    out["deck_text"] = apply_swaps(ctx.deck, [{"add": a, "cut": c} for a, c in zip(best_a, best_c)]).to_text() if best_a else None
    return out


def _ridge(X, y, lam):
    n = len(X[0])
    A = [[sum(r[i] * r[j] for r in X) + (lam if i == j and i else 0.0) for j in range(n)] for i in range(n)]
    b = [sum(r[i] * t for r, t in zip(X, y)) for i in range(n)]
    for i in range(n):
        piv = max(range(i, n), key=lambda q: abs(A[q][i]))
        A[i], A[piv], b[i], b[piv] = A[piv], A[i], b[piv], b[i]
        if abs(A[i][i]) < 1e-12:
            continue
        f = A[i][i]
        A[i] = [x / f for x in A[i]]
        b[i] /= f
        for q in range(n):
            if q != i and A[q][i]:
                gq = A[q][i]
                A[q] = [x - gq * z for x, z in zip(A[q], A[i])]
                b[q] -= gq * b[i]
    return b


def adds(ctx: Ctx, names: list[str], replace: str | None, games: int, seed: int) -> dict:
    base = ctx.base(games, seed)
    cards = list(ctx.sim.cards)
    if replace and replace in cards:
        slot = cards.index(replace)
    elif EMPTY in cards:
        slot = cards.index(EMPTY)
    else:
        return {"kind": "adds", "adds": [], "error": "no free slot to test candidates in"}
    variants = []
    for n in names:
        v = list(cards)
        v[slot] = n
        variants.append((n, v))
    res = opt.screened(lambda c, g: ctx.run(c, g, seed), lambda g: ctx.base(g, seed), variants, games, seed)
    T = len(res[0][2]) if res else 0
    out = [{"card": n, "delta": d, "se": se, "sure": opt.sureness(d[T - 1], se[T - 1]) if T else "unclear"}
           for n, r, d, full, se in res]
    return {"kind": "adds", "base": base.cumulative(), "adds": out, "replace": replace}


def plan(meta_d: dict, value_list: list[dict], add_list: list[dict], min_interaction: int | None,
         max_swaps: int = 8, min_gain: float = 0.005, keep: set[str] | None = None, noise: float = 0.005,
         objective: str = "reliable") -> dict:
    """Pair the best adds with the least valuable cards. Unused cards are worth 0 (they act as blanks)."""
    T = meta_d["turn"]
    keep = set(keep or ())

    def score(delta):        # by default: games set up by the last turn, with the turn before as a tiebreak
        return opt.objective_score(delta[:T], objective)
    val = {v["card"]: -score(v["delta"]) for v in value_list}          # how much worse without it
    val_se = {v["card"]: (v.get("se") or [0] * T)[T - 1] for v in value_list}
    add_se = {a["card"]: (a.get("se") or [0] * T)[T - 1] for a in add_list}
    cards = {c["name"]: c for c in meta_d["cards"]}
    inter = meta_d["interaction"]
    # default: keep what the deck has, but never below what most decks at its bracket run
    bf = meta_d.get("interaction_floor")
    floor = (min(inter, bf) if bf is not None else inter) if min_interaction is None else min_interaction
    cut_pool = []
    for c in meta_d["cards"]:
        if c["land"] or c["name"] in keep:
            continue
        v = val.get(c["name"], 0.0) if c["used"] else 0.0
        cut_pool.append((v, max(v, 0.0) if v > noise else 0.0, c["used"], -(c["mv"] or 0), c["name"]))
    # least valuable first; values within noise count as 0, then cards the sim never uses, then expensive ones
    cut_pool.sort(key=lambda t: t[1:4])
    cut_pool = [(t[0], None, t[4]) for t in cut_pool]
    gains = sorted(((score(a["delta"]), a["card"]) for a in add_list), reverse=True)
    br = meta_d.get("bracket") or {}
    flags = meta_d.get("flags") or {}
    gc = sum(c["count"] for c in meta_d["cards"] if c.get("gc"))
    fast = sum(c["count"] for c in meta_d["cards"] if c.get("fast"))
    gc_cap = br.get("gc_limit")
    fast_cap = br.get("fast_limit")
    gc_cap = None if gc_cap is None else max(gc_cap, gc)          # never force cuts to get under the cap
    fast_cap = None if fast_cap is None else max(fast_cap, fast)
    swaps, used_cuts, skipped = [], set(), []
    for g, add in gains:
        if len(swaps) >= max_swaps or g < min_gain:
            break
        f = flags.get(add, {})
        need_gc = bool(f.get("gc")) and gc_cap is not None and gc + 1 > gc_cap        # must cut a Game Changer
        need_fast = bool(f.get("fast")) and fast_cap is not None and fast + 1 > fast_cap
        done = False
        for v, _, cut in cut_pool:
            cc = cards[cut]
            if cut in used_cuts:
                continue
            if need_gc and not cc.get("gc"):
                continue
            if need_fast and not cc.get("fast"):
                continue
            if cc["interaction"] and inter - 1 < floor:
                continue
            if g - max(v, 0.0) < min_gain:
                break
            se = (add_se.get(add, 0) ** 2 + (val_se.get(cut, 0) if cards[cut]["used"] else 0) ** 2) ** 0.5
            net = g - max(v, 0.0)
            swaps.append({"add": add, "cut": cut, "gain": g, "cut_value": v, "se": se,
                          "sure": opt.sureness(net, se),
                          "note": "Game Changer for a Game Changer" if need_gc else ("fast mana for fast mana" if need_fast else "")})
            used_cuts.add(cut)
            inter -= 1 if cc["interaction"] else 0
            gc += (1 if f.get("gc") else 0) - (1 if cc.get("gc") else 0)
            fast += (1 if f.get("fast") else 0) - (1 if cc.get("fast") else 0)
            done = True
            break
        if not done and (need_gc or need_fast):
            skipped.append({"card": add, "gain": g, "why": "no Game Changer slot left" if need_gc else "no fast-mana slot left"})
    return {"kind": "plan", "swaps": swaps, "interaction_before": meta_d["interaction"],
            "interaction_after": inter, "floor": floor, "gc_after": gc, "fast_after": fast, "skipped": skipped[:6],
            "cuts_ranked": [{"card": n, "value": v, "interaction": cards[n]["interaction"]} for v, _, n in cut_pool[:20]]}


def apply_swaps(deck: Deck, swaps: list[dict]) -> Deck:
    new = Deck(commanders=list(deck.commanders), main=deck.main.copy(), side=deck.side.copy(), name=deck.name)
    for s in swaps:
        new.main[s["cut"]] -= 1
        if new.main[s["cut"]] <= 0:
            del new.main[s["cut"]]
        new.main[s["add"]] += 1
    return new


def handle(req: dict) -> dict:
    ctx = _ctx(req)
    step = req["step"]
    games, seed = int(req.get("games", 800)), int(req.get("seed", 1))
    if step == "meta":
        owned = {x.strip().lower() for x in req.get("owned") or [] if x.strip()} or None
        return meta(ctx, req.get("extra") or [], int(req.get("limit", 20)), owned)
    if step == "values":
        return values(ctx, req.get("names") or [], games, seed)
    if step == "adds":
        return adds(ctx, req.get("names") or [], req.get("replace"), games, seed)
    if step == "deep":
        return deep(ctx, req["meta"], req.get("values") or [], req.get("adds") or [], req.get("plan") or {}, games, seed,
                    req.get("objective") or "reliable", int(req.get("max_swaps", 8)))
    if step == "combos":
        return combos(ctx, req.get("swaps") or [], games, seed, req.get("objective") or "reliable")
    if step == "plan":
        p = plan(req["meta"], req.get("values") or [], req.get("adds") or [], req.get("min_interaction"),
                 int(req.get("max_swaps", 8)), keep=set(req.get("keep") or ()), objective=req.get("objective") or "reliable")
        p["deck_text"] = apply_swaps(ctx.deck, p["swaps"]).to_text()
        # upgrade path: the same swaps, cheapest gain first (points per dollar)
        fl = (req["meta"].get("flags") or {})
        path = []
        for sw in p["swaps"]:
            price = (fl.get(sw["add"]) or {}).get("price")
            net = sw["gain"] - max(0.0, sw.get("cut_value") or 0)
            path.append({**sw, "price": price, "per_dollar": (100 * net / price) if price else None})
        path.sort(key=lambda x: -(x["per_dollar"] if x["per_dollar"] is not None else 1e9))
        p["upgrade_path"] = path
        return p
    raise ValueError(f"unknown step {step!r}")
