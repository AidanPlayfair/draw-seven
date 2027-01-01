"""Keep-or-cut scores from a small mixture of theme experts (trained by tools/cutnet_train.py).

Each card in a deck gets a feature vector (what it does, what it really costs here, how it fits the
deck's themes and roles, how often it's played with the rest of the list). One general expert scores
every card; one expert per deck theme (tokens, sacrifice, cheat, ...) adds its opinion, weighted by a
gate that reads how strongly the deck leans into that theme. A deck with two themes uses two experts.

The model was trained to tell the cards strong players actually chose from plausible cards they
didn't (Commander decks from Archidekt and EDHREC averages, 60-card MTGO Challenge decks). Higher
score = keep. Weights live in data/cutnet.json; inference is plain numpy.
"""

from __future__ import annotations

import json
import math
import os

from . import deckai

ROLES = ["ramp", "tutor", "draw", "counterspell", "removal", "reanimation", "sac outlet", "board wipe", "recursion",
         "protection", "card advantage", "enabler", "threat", "steal", "interaction", "stax", "counters"]
TYPES = ["creature", "artifact", "enchantment", "instant", "sorcery", "planeswalker", "battle", "legendary"]
THEMES = list(deckai.THEMES) + ["tribe"]
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _roles(c) -> set[str]:
    from .suggest import role_tags
    return role_tags(c) | deckai.plan_roles(c)


def _hits(v, c) -> dict[str, str]:
    h = v.hits.get(c.name)
    if h is None:
        h = deckai.theme_hits(c, v.tribe)
    out = {}
    for k, val in h.items():
        out["tribe" if k.startswith("tribe:") else k] = val
    return out


class DeckCtx:
    """Deck-level facts the features need, computed once per deck."""

    def __init__(self, v, fmt: str = "commander", coplay=None, vecs=None):
        self.v = v
        self.fmt = fmt
        self.coplay = coplay
        self.vecs = vecs
        self.names = list(v.cards) + list(v.commanders)
        self.nonland = [c for c, _ in v.nonland]
        n = max(1, len(self.nonland))
        self.n = n
        self.role_frac = {}
        for c in self.nonland:
            for r in _roles(c):
                self.role_frac[r] = self.role_frac.get(r, 0) + 1
        self.role_frac = {k: x / n for k, x in self.role_frac.items()}
        self.type_frac = {t: sum(1 for c in self.nonland if t in (c.type_line or "").lower()) / n for t in TYPES}
        self.avg_mv = sum(deckai.effective_mv(v, c) for c in self.nonland) / n
        tc = {}
        for k, x in v.theme_count.items():
            tc["tribe" if k.startswith("tribe:") else k] = tc.get("tribe" if k.startswith("tribe:") else k, 0) + x
        self.theme_strength = {t: tc.get(t, 0) / n for t in THEMES}
        act = {("tribe" if k.startswith("tribe:") else k) for k in v.themes}
        cmd = {("tribe" if k.startswith("tribe:") else k) for k in v.cmd_themes}
        self.theme_active = {t: float(t in act) for t in THEMES}
        self.theme_cmd = {t: float(t in cmd) for t in THEMES}

    def gate_input(self):
        """[strength, active, commander] per theme."""
        return [[self.theme_strength[t], self.theme_active[t], self.theme_cmd[t]] for t in THEMES]


def features(ctx: DeckCtx, c, others: list[str] | None = None) -> list[float]:
    v = ctx.v
    roles = _roles(c)
    tl = (c.type_line or "").lower()
    em = deckai.effective_mv(v, c)
    x = [1.0 if r in roles else 0.0 for r in ROLES]
    x += [1.0 if t in tl else 0.0 for t in TYPES]
    b = min(7, int(em))
    x += [1.0 if i == b else 0.0 for i in range(8)]
    x += [min(c.mv, 12) / 10, (em - ctx.avg_mv) / 3]
    pop = (-math.log(c.edhrec_rank or 30000) / 4 + 2.5) if c.edhrec_rank else -0.5
    x += [pop / 3, len(c.colors or "") / 5, 0.0 if c.colors else 1.0, 1.0 if c.game_changer else 0.0]
    h = _hits(v, c)
    for t in THEMES:
        val = h.get(t)
        x += [1.0 if val in ("enabler", "both") else 0.0, 1.0 if val in ("payoff", "both") else 0.0]
    on = [t for t in THEMES if t in h and ctx.theme_active[t]]
    x += [len(on) / 4, max((ctx.theme_strength[t] for t in h if t in ctx.theme_strength), default=0.0),
          1.0 if any(ctx.theme_cmd.get(t) for t in h) else 0.0]
    fr = [ctx.role_frac.get(r, 0.0) for r in roles if r in ROLES]
    x += [sum(fr) / len(fr) if fr else 0.0, min(fr) if fr else 0.0, 0.0 if roles else 1.0]
    main = next((t for t in TYPES[:7] if t in tl), None)
    x += [ctx.type_frac.get(main, 0.0) if main else 0.0]
    others = others if others is not None else [n for n in ctx.names if n != c.name]
    if ctx.coplay is not None:
        lift = ctx.coplay.lift(c.name, others)
        x += [max(-3.0, min(3.0, lift)) / 2, 1.0]
    else:
        x += [0.0, 0.0]
    if ctx.vecs is not None and ctx.vecs.has(c.name):
        x += [ctx.vecs.sim(c.name, others), 1.0]
    else:
        x += [0.0, 0.0]
    x += [1.0 if ctx.fmt == "commander" else 0.0]
    br = v.bracket if ctx.fmt == "commander" else None
    x += [1.0 if br == i else 0.0 for i in (1, 2, 3, 4, 5)] + [1.0 if br is None else 0.0]
    return x


N_FEAT = None   # filled on first load


class CutNet:
    """numpy forward pass of the trained mixture of experts."""

    def __init__(self, data: dict):
        import numpy as np
        self.np = np
        self.mu = np.array(data["mu"], dtype=np.float32)
        self.sd = np.array(data["sd"], dtype=np.float32)
        self.W1 = np.array(data["W1"], dtype=np.float32)     # experts x D x H
        self.b1 = np.array(data["b1"], dtype=np.float32)     # experts x H
        self.W2 = np.array(data["W2"], dtype=np.float32)     # experts x H
        self.b2 = np.array(data["b2"], dtype=np.float32)     # experts
        self.G = np.array(data["G"], dtype=np.float32)       # themes x 3
        self.gb = np.array(data["gb"], dtype=np.float32)     # themes
        self.meta = data.get("meta", {})
        eh = data.get("engine_head")                      # what the rules engine measures (tools/cutnet_engine.py)
        self.engine_w = np.array(eh["w"], dtype=np.float32) if eh else None
        self.engine_blend = float(eh.get("blend", 0)) if eh else 0.0

    def scores(self, X, gate_in):
        np = self.np
        X = (np.asarray(X, dtype=np.float32) - self.mu) / self.sd
        h = np.maximum(0.0, np.einsum("nd,edh->enh", X, self.W1) + self.b1[:, None, :])
        out = np.einsum("enh,eh->en", h, self.W2) + self.b2[:, None]          # experts x n
        gi = np.asarray(gate_in, dtype=np.float32)
        g = 1 / (1 + np.exp(-((gi * self.G).sum(1) + self.gb)))              # themes
        return out[0] + (g[:, None] * out[1:]).sum(0), g


STAPLE_W = 2.0     # keep bonus per sqrt(share of decks that play the card); see tools/cutnet_train.py "shipped"
GC_W = 0.75        # Game Changers are the format's strongest cards


def staple_blend(scores, cards, coplay):
    """The experts judge fit; widely played cards and Game Changers are strong regardless of fit, so they get
    a bonus. Without it, off-theme staples (The One Ring, Thoughtseize) look like the weakest cards."""
    out = []
    for x, c in zip(list(scores), cards):
        share = (coplay.count.get(c.name, 0) / coplay.n) if (coplay is not None and coplay.n) else 0.0
        out.append(float(x) + STAPLE_W * math.sqrt(share) + (GC_W if c.game_changer else 0.0))
    return out


FORMULA_W = 1.0   # weight of the hand-written role/theme formula next to the model (both standardised per deck)


def zs(xs):
    xs = [float(x) for x in xs]
    if not xs:
        return xs
    m = sum(xs) / len(xs)
    sd = (sum((x - m) ** 2 for x in xs) / len(xs)) ** 0.5 or 1.0
    return [(x - m) / sd for x in xs]


def with_formula(keep: list[float], formula: list[float], w: float | None = None) -> list[float]:
    """The model knows what strong players choose; the formula knows what each card does for this deck's
    goldfish speed (roles, real cost, themes). The simulator test (tools/cutnet_loo.py) favours the formula,
    the decks test favours the model, so the page uses both."""
    w = FORMULA_W if w is None else w
    return [a + w * b for a, b in zip(zs(keep), zs(formula))]


_MODEL = {}


def load(path: str | None = None):
    p = path or os.path.join(HERE, "data", "cutnet.json")
    if p not in _MODEL:
        data = None
        try:
            if os.path.exists(p):
                data = json.load(open(p))
            elif path is None and os.environ.get("GOLDFISH_SITE"):     # web page: fetched the first time it's needed
                from .net import fetch_json
                data = fetch_json(os.environ["GOLDFISH_SITE"] + "data/cutnet.json")
        except Exception:                                # noqa: BLE001  no model: the formula is used
            data = None
        try:
            _MODEL[p] = CutNet(data) if data else None
        except ImportError:                              # no numpy: the formula is used
            _MODEL[p] = None
    return _MODEL[p]


def engine_blend(m, X, s):
    """Blend the engine head (what the rules engine measures, tools/cutnet_engine.py) into the model's scores."""
    if getattr(m, "engine_w", None) is None or not m.engine_blend or len(X) <= 2:
        return s
    import numpy as np
    head = np.array([list(x) + [1.0] for x in X], dtype=np.float32) @ m.engine_w
    raw = [float(x) for x in s]
    mu = sum(raw) / len(raw)
    sd = (sum((x - mu) ** 2 for x in raw) / len(raw)) ** 0.5 or 1.0
    comb = zs([a + m.engine_blend * b for a, b in zip(zs(raw), zs(list(head)))])
    return [mu + sd * z for z in comb]                   # back on the model's own scale for the staple blend


def engine_scores(v, fmt: str = "commander", model=None) -> dict[str, float]:
    """name -> the engine head's value for each nonland card (z-scored in the deck): how much the rules engine's
    games lose without it, learned from package labels (tools/cutnet_packages.py). Empty without a head."""
    m = model or load()
    if m is None or getattr(m, "engine_w", None) is None:
        return {}
    import numpy as np
    ctx = DeckCtx(v, fmt, None, None)
    cards = ctx.nonland
    if len(cards) < 3:
        return {}
    head = np.array([list(features(ctx, c)) + [1.0] for c in cards], dtype=np.float32) @ m.engine_w
    return dict(zip([c.name for c in cards], zs(list(head))))


def keep_scores(v, fmt: str = "commander", coplay=None, vecs=None, model=None) -> dict[str, dict]:
    """name -> {"score": keep score, "experts": themes whose expert weighed in most}. Empty without a model."""
    m = model or load()
    if m is None:
        return {}
    ctx = DeckCtx(v, fmt, coplay, vecs)
    cards = ctx.nonland
    if not cards:
        return {}
    X = [features(ctx, c) for c in cards]
    s, g = m.scores(X, ctx.gate_input())
    s = engine_blend(m, X, s)
    s = staple_blend(s, cards, coplay)
    top = [THEMES[i] for i in sorted(range(len(THEMES)), key=lambda i: -g[i]) if g[i] > 0.5][:3]
    return {c.name: {"score": s[i], "experts": top} for i, c in enumerate(cards)}
