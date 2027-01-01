"""A rules engine for goldfish games that runs Forge's card scripts.

It plays real Magic rules for one player against opponents who do nothing: the stack, triggered abilities,
replacement effects, state-based actions, continuous effects applied in layer order (rule 613), combat with
first and double strike, commander tax and commander damage, and costs and mana paid the way the rules say.

Card behaviour comes from Forge's card scripts (https://github.com/Card-Forge/forge, GPL-3), interpreted here
in Python; see forge.py for the script format. Anything the engine can't run yet is recorded per card
(Engine.unsupported), so a result always says how much of the deck it played exactly.

It's much slower than the simulator in sim.py, so the tool uses it where exactness matters more than volume:
a precise check of a deck, re-ranking the shortlist of cards to add, and finding cards the simulator misreads.

run_games uses the Rust build of this engine (engine/, see fast.py) when it's available: the same games, much
faster. The Python code here stays the reference implementation.
"""

from .core import Game, Obj, RulesError                              # noqa: F401
from .run import run_games as run_games_py, EngineResult, coverage  # noqa: F401


def run_games(*args, **kwargs) -> EngineResult:
    """Play goldfish games (see run.run_games): with the Rust engine when available, else in Python."""
    from . import fast
    if fast.available():
        try:
            return fast.run_games(*args, **kwargs)
        except Exception:                                      # noqa: BLE001  fall back to the reference engine
            pass
    return run_games_py(*args, **kwargs)
