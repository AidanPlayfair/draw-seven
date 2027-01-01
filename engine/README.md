# draw-seven rules engine (Rust)

A line-by-line port of `goldfish/rules/` (the Python rules engine that runs Forge's card scripts) to Rust, built
two ways:

* **WebAssembly** for the web page: `cargo build --release --target wasm32-unknown-unknown`, deployed as
  `engine/drawseven.wasm` by the Pages workflow. The page's workers load it and the Python code calls it through
  `goldfish/rules/fast.py`.
* **Native** for the command line and tools: `cargo build --release`, then `target/release/engine CONFIG.json REPO_ROOT`
  (card scripts are read from `REPO_ROOT/data/forge`).

It uses the same random number generator as Python (`rng.rs` is CPython's Mersenne Twister and seeding), the same
data structures in the same order and the same decisions, so the two engines play identical games from the same
seed. `tools/engine_parity.py` compares them game by game; `tests/test_engine_rust.py` checks it in CI.

Module map (Rust file -> Python file): `data.rs` -> `forge.py` + `carddata.py`, `core.rs` + `core2.rs` -> `core.py`,
`effects.rs` -> `effects.py`, `actions.rs` -> `actions.py`, `ai.rs` -> `ai.py`, `turn.rs` -> `turn.py`,
`keywords.rs` -> `keywords.py`, `combo.rs` -> `combo.py`, `run.rs` -> `run.py`.

Change the Python engine first (it's the reference), then port the change here and run the parity check.

## Config (JSON)

`deck`, `commanders`, `games`, `turns`, `seed`, `opponents`, `life`, `on_play`, `draw_first`, `combos` (lists of
slots, each a card name or a list of alternatives), `cards` (Scryfall data for unscripted cards), `search`,
`disruption`, `priors`, `game_seconds`, `time_limit`, `logs`, `per_game`. The result has the fields of Python's
`EngineResult.to_dict()`.

License: GPL-3.0-or-later (it interprets Forge's GPL-3 card scripts, like the Python engine).
