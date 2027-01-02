# Behaviour benchmarks

- `readings.json`: what stock Qwen3-4B and the trained model wrote for the 110 held-out cards.
- `impact.json`: first run (rules engine as it was at training time). On the 34 held-out cards with real
  effects the trained model read 13 the rules engine missed (stock: 1), and it gave effects to 22 of the
  76 cards that do nothing in a goldfish.
- `impact_after_rules.json`: after commit ef4b184 taught the rules engine the patterns that run exposed.
  The rules engine now plays 32 of the 34 the same as the hand-checked answer, but those patterns were
  written from this test set, so this run is no longer a fair held-out test for the rules engine. On the
  6,766-card training set (not used to write them) the same change took the rules engine from 2,536 to
  2,551 matching readings, with 2 new disagreements on blank cards.
- With the rules first, the vetted AI (`aireads.vet`) adds no accuracy on this test set and still gives
  effects to 14 of the 76 blank cards; its value is for new cards with unusual text.

## Deck advice, 4B v2 (`advice_results_4b.json`)

Held-out commanders; the models answered a sample (211 masked decks, ~1,300 prompts each).

- Gap ordering: v2 puts the emptied job first 22% of the time (no-model order 16%, stock 17%).
- Filling a gap: on the same 211 decks the no-model ranker recovers 52% of the removed cards in its top 8;
  v2 18%, stock Qwen3-4B 31%. v2 returns ~4 picks (its training answers listed only the hidden cards) and
  is no more precise per pick than stock (21% vs 21%; ranker 31%). The page therefore shows the no-model
  ranking first and the AI's picks only on request.
- Counts per bracket: mean error 2.4 cards per role (bracket norms 2.7, stock 3.7).
- Mulligans: agrees with the simulator 75% (2–5 lands rule 71%); 0.12 turns lost per hand vs 0.17.
- Explanations: 100% faithful to the simulator's lines (stock 27%, v1 77%).
- New cards (50, after all training data): v2 alone plays the same as the hand label 72% and invents effects
  for 27% of blank cards; the rules engine alone is 84% with none, so card reading stays rules-first.
- No preference tuning: only 3 simulator-judged pairs survived the 0.3-turn margin.

## Card similarity (`similarity.json`, `tools/simeval.py`)

Ranker weights refit on 300 masked training decks with and without a similarity input, scored on the 777
held-out masked decks (top 8, removed cards found):

| | with EDHREC data | without EDHREC data |
|---|---|---|
| no similarity | 48.1% | 33.5% |
| TF-IDF vectors (no model) | 48.5% | 35.3% |
| MiniLM sentence embeddings | 48.9% | 34.9% |

Small gains, within noise with EDHREC data, about 2 points without it (formats EDHREC doesn't cover). The
neural embedding is no better than plain TF-IDF, so the page ships the TF-IDF vectors. Their bigger use is
the cheaper-swap finder (closest cards under a price cap that do the same job).

## Plain-English requests (`intent_results.json`, `tools/intent_bench.py`)

A request counts as right only if every setting matches and nothing extra is added.

| | dev (116, same author as the parser) | held-out (50, written later, never tuned on) |
|---|---|---|
| rules (`goldfish/intent.py`) | 97% | 54% |
| Qwen3-1.7B alone, few-shot | 35% | 34% |
| rules, model only when rules find nothing | 97% | 62% |

The rules are far better than the model on their own, but unfamiliar wording ("dial the power back a notch",
"no time walk effects") is where they miss and a model helps: +8 points on the held-out set from a 1.7B model
on CPU. The page uses this: if the rules understand nothing, it offers the on-device AI (the model's answer
can only set the listed settings). Zero-shot the same model scored 10-12% (it filled every key).

## Drafting rules-engine patterns (`pattern_drafts.json`, `tools/draft_patterns.py`)

Qwen3-14B (4-bit, Kaggle T4) drafted 32 regex patterns for the 10 labelled new cards the engine reads
wrong. 4 passed every check (compiles, fixes a labelled card, breaks none, not a catch-all), but all 4
match only the card they were written for, so they generalise no better than a hand-written override.
11 matched no card at all and 7 were invalid. None were merged; the checker stays as the gate for any
pattern, hand-written or drafted.

## Keep-or-cut model (`cutnet.json`, tools/cutnet_train.py, tools/cutnet_loo.py, tools/cutnet_compare.py)

A mixture of theme experts (goldfish/cutnet.py): one general scorer plus one per deck theme, each gated by
how strongly the deck leans into that theme.

**Training set (v3):** 218,044 examples: about 15,200 Commander decks (23,700 Archidekt lists fetched,
including 5,000 of the newest, plus EDHREC averages; commanders in the test split held out), 200,000 constructed
tournament decks (MTGO leagues and challenges 2015-2025 from both MTGODecklistCache repositories, melee.gg,
Manatraders, TopDeck, CardsRealm and GetPaird events, identical lists once each, every 2025 deck first), and 386
EDHREC upgrade pairs. Test: 2,000 Commander decks of unseen commanders; 3,000 constructed decks from March 2026 on
(training stops at December 2025). 577,000 distinct constructed decks were available, 66,000 of them from 2026.

**Same 2026 test decks, v2 (trained to Dec 2023) vs v3 (trained to Dec 2025):** cut precision with 8 (Commander) /
4 (60-card) popularity-matched cards mixed in.

| | v2 | v3 | v3 + formula (shipped) | formula | popularity |
|---|---|---|---|---|---|
| Commander (1977 decks) | 45.3% | 45.8% | 40.7% | 24.4% | 11.8% |
| 60-card (2999 decks) | 70.5% | 72.6% | 68.1% | 56.4% | 21.6% |
| EDHREC upgrade cuts (165 pairs) | 37.1% | 37.2% | 36.6% | 33.9% | |

**Simulator test:** 49 Commander and 35 60-card held-out decks (kept out of training), every nonland
card replaced by a blank in turn and goldfished on the same shuffles (250 games). "Safe" = share of the K lowest-ranked
cards whose removal slows the deck no more than its median card; "harmful" = share among its most important quarter;
rho = rank correlation with the slow-down. Interaction is left out (a goldfish can't value it).

| | model | formula | shipped (model + formula) | random |
|---|---|---|---|---|
| Commander safe / harmful / rho | 59% / 19% / 0.15 | 65% / 17% / 0.17 | 61% / 18% / 0.17 | 49% / 29% / -0.05 |
| 60-card safe / harmful / rho | 64% / 26% / 0.05 | 69% / 21% / 0.15 | 66% / 21% / 0.09 | 60% / 24% / 0.04 |

The two tests disagree: the model is much better at telling what strong players choose, the hand-written formula
(roles, real cost, themes) is better at what keeps the goldfish fast. The page therefore ranks by both, each
standardised per deck. The simulator test is small (about 50 + 35 decks) and only measures goldfish speed.

The model the page ships was then retrained on every deck, 2026 and test commanders included (`--final`), so it
knows the newest cards; it has no held-out score of its own.

### Picking cards to ADD (`cutnet_adds.json`, tools/cutnet_adds.py)

The masked-deck benchmark (769 decks of held-out commanders, 3-6 cards that do one job removed; recall@8 = share of
them in a ranker's top 8 of the page's candidates for that job).

| | current ranker | cut model | cut model + staples | add model (`--task add`) | current + add model |
|---|---|---|---|---|---|
| with EDHREC | 49.1% | 27.5% | 30.1% | 35.9% | 49.3% |
| no EDHREC | 36.6% | 27.7% | 30.1% | 35.6% | 38.0% |

The cut model is the wrong tool for adds: it was trained with popularity neutralised, and the cards people really
add are often popular staples. An add model trained for the job (hide 4 real cards, rank them above popular decoys,
co-play counted on other decks) does about as well as the current ranker on its own but adds nothing once EDHREC
data is there (+0.3 points), and about 1.4 points without it, which is close to the noise of 769 decks. The page
keeps the current ranker; the tools stay for the next try.

## Rules engine (`engine.json`, tools/engine_bench.py)

**Coverage.** Across the 2,115,417 card slots of 31,599 distinct cards in the Archidekt Commander
decks, **99.4%** are cards whose Forge script the engine runs in full (up from 92.5% in the first
version, after adding ~100 keywords and ability types), 0.45% have a part it skips, and
0.13% have no Forge script yet. The largest remaining skipped parts: ability SkipPhase (0.01%), ability Planeswalk (0.01%), ability UnlockDoor (0.01%), replacement CopySpell (0.01%), ability DayTime (0.01%), replacement DrawCards (0.01%).
Some keywords are counted as covered because a goldfish never needs them, or the card is cast the normal way:
deck-building rules (Companion), optional costs it never pays (Exploit, Casualty, Replicate, Dredge), and
alternative forms (Mutate, Prototype, Bestow, Disturb are cast as the plain card).

**Win rates next to the simulator** (50 engine games per deck, Commander: 3 opponents at 40 life,
8 turns; the 60-card deck: 1 opponent at 20). "Sim" is the fast simulator with its automatic win lines.

| Set | Deck | Sim T6 | Engine T6 | Sim T8 | Engine T8 | s/game |
|---|---|---|---|---|---|---|
| example | uugguu | 46% | 0% | 63% | 0% | 0.03 |
| example | tayam | 68% | 0% | 84% | 0% | 0.75 |
| example | tannuk | 8% | 4% | 53% | 26% | 0.03 |
| example | druid-combo-60 | 86% | 36% | 95% | 68% | 0.29 |
| bracket 5 | K'rrik, Son of Yawgmoth | 18% | 0% | 33% | 0% | 0.03 |
| bracket 5 | Ulalek, Fused Atrocity | 0% | 0% | 1% | 0% | 0.03 |
| bracket 5 | Norin the Wary | 0% | 12% | 8% | 62% | 0.05 |
| bracket 5 | Imodane, the Pyrohammer | 0% | 0% | 3% | 2% | 0.02 |
| bracket 5 | Godo, Bandit Warlord | 1% | 50% | 11% | 74% | 0.06 |
| bracket 5 | Kinnan, Bonder Prodigy | 3% | 0% | 9% | 2% | 2.01 |
| bracket 5 | Raph & Mikey, Troublemakers | 2% | 16% | 14% | 24% | 0.02 |
| bracket 5 | K'rrik, Son of Yawgmoth | 18% | 0% | 37% | 0% | 0.04 |
| bracket 5 | Yuna, Hope of Spira | 0% | 0% | 1% | 2% | 0.03 |
| bracket 5 | Yuriko, the Tiger's Shadow | 10% | 42% | 41% | 68% | 0.06 |
| bracket 2-3 | The Tenth Doctor + Rose Tyler | 0% | 10% | 2% | 14% | 0.06 |
| bracket 2-3 | Aunt May | 1% | 0% | 22% | 6% | 0.05 |
| bracket 2-3 | Liesa, Shroud of Dusk | 0% | 0% | 12% | 2% | 0.04 |
| bracket 2-3 | Atraxa, Grand Unifier | 0% | 6% | 14% | 14% | 0.03 |
| bracket 2-3 | Stangg, Echo Warrior | 0% | 0% | 2% | 0% | 0.02 |

What the gaps mean:

* **Lower in the engine, combo decks** (Uugguu, Tayam, K'rrik, Druid combo): the simulator counts a line as
  won once its pieces and mana are there; the engine has to find and play it. Druid + Vizier + Ballista is
  found and played (68% by turn 8); Uugguu's copy-engine lines, Tayam's self-mill loop and K'rrik's
  life-for-mana lines aren't found by the engine's player yet.
* **Higher in the engine** (Godo, Norin, Yuriko, Aunt May, Liesa): the engine plays out interactions the
  simulator doesn't know about: Godo fetching Helm of the Host for endless combats, Norin's blink with
  enter-the-battlefield damage, many small triggers adding up.
* The engine's player is a simple goldfish AI, so neither column is the truth; a big disagreement is a
  place to look. Bugs found this way so far were fixed in both engines (delayed triggers firing early,
  commanders that exile themselves, cheat limits now read from Forge in the simulator).

## Calibration against real results (`calibration.json`, tools/calibrate.py)

Does a faster goldfish mean a deck does better in real events? 700 lists from melee.gg events in 2025–2026
with round-by-round standings, each played in the simulator (speed: games set up to win by turns 3–5, with
automatic win lines), compared with the player's match win rate.

| Format | Decks | Rank correlation, speed vs match win rate | Pairs of versions of the same deck (50+ of 60 cards shared) | Faster version had the better record |
|---|---|---|---|---|
| Standard | 255 | 0.04 | 280 | **60%** |
| Pauper | 152 | 0.07 | 132 | 51% |
| Modern | 197 | 0.14 | 82 | 46% |
| Legacy | 88 | −0.03 | 11 | 55% |

Across formats, goldfish speed barely predicts results (correlations near zero): what wins events depends on
interaction, matchups and play, which a goldfish doesn't see. Comparing versions of the same deck (what the
optimizer does) works a little better: over all 505 pairs the faster version had the better record 55% of the
time (Standard 60%, about three standard errors above a coin flip; the others are within noise). Match records
from 4–8 rounds are themselves very noisy, so this is a floor, not a ceiling. Takeaway: use the tool to compare
versions of your deck and to find cards that never do anything, with the opponents-interact setting on for
anything interactive; don't read its numbers as predicted tournament results.

## Keep-or-cut model trained on rules-engine results (`cutnet_engine.json`, tools/engine_loo.py, tools/cutnet_engine.py)

Labels: the rules engine's leave-one-out value of every nonland card in 58 Archidekt Commander decks
(brackets 2–4), scored by average progress toward lethal by turns 6 and 8 with opponents interacting
(typical). First run: 40 games per card (`bench/loo/engine.jsonl`, Python engine). Second run: 600 games per
card with the Rust engine (`bench/loo/engine600.jsonl`, 3,787 card values, no deck skipped). A ridge "engine
head" on the model's card features is blended into the keep score and judged by 5-fold deck-grouped
cross-validation (mean within-deck rank correlation with the engine's values on decks it never saw):

| Keep score | 40 games | 600 games |
|---|---|---|
| current model | 0.037 | 0.080 |
| model + head, blend 0.5 | — | 0.156 |
| model + head, blend 2.0 | 0.054 | 0.231 |
| engine head alone | 0.050 | 0.249 |

Label reliability: 14 decks played again on new shuffles (seed 8) agree with the seed-7 values at 0.18 on
average (−0.29 to 0.67), up from 0.13 at 40 games. One card of 99 still moves a goldfish very little.

Against real decks (tools/cutnet_compare.py, 1,979 held-out Commander decks and 165 version-to-version
upgrades), the head pulls the other way on cuts:

| Blend | Finds the real cuts | Picks the real upgrades |
|---|---|---|
| 0 (current) | 0.466 | 0.384 |
| 0.1 | 0.462 | 0.390 |
| 0.25 | 0.440 | 0.393 |
| 0.5 | 0.391 | 0.395 |
| 2.0 | 0.234 | 0.358 |

**Not blended in.** What the engine measures (goldfish speed) and what strong players cut disagree, and the
small gain on upgrades is within noise for 165 pairs.

### Package labels (`loo/packages.jsonl`, `cutnet_packages.json`, tools/engine_packages.py, tools/cutnet_packages.py)

One card of 99 moves a goldfish too little to measure, so each label is now a package: 5–12 random nonland
cards replaced by a blank card that can't be played, 300 paired games, same score. 40 packages for each of the
58 decks (2,320 labels, about 6 minutes with the Rust engine on 2 cores). The loss of a package is modelled as the
sum of its cards' values, a ridge regression from the model's card features.

* **Much less noise**: 12 decks replayed on new shuffles give package losses that agree at **0.78** on average
  (0.46 to 0.94), against 0.18 for the 600-game single-card labels.
* **On decks the fit never saw** (5-fold, grouped by deck), after taking out what the number of cards explains:

  | Which cards matter | Package loss (correlation) | 600-game single-card labels (rank correlation) |
  |---|---|---|
  | current model | 0.11 | 0.08 |
  | engine head from packages | **0.29** | 0.21 |

* **Against real decks** it pulls the same way as before: blending it in at 0.1 / 0.25 / 0.5 finds the real cuts
  0.464 / 0.443 / 0.391 of the time (now 0.466) and picks the real upgrades 0.391 / 0.393 / 0.388 (now 0.384).
  With labels this reliable that's not noise: goldfish speed and what players cut are different questions.

**Shipped as a separate score.** The head is in `data/cutnet.json` with blend 0, so the keep score is unchanged;
`cutnet.engine_scores` gives the engine's value of each card, used where the engine's view is the right one
(the spells the rules-engine mana test swaps for lands when the optimizer hasn't measured them).

## Tannuk profile: mulligan settings (1 January 2027 list)

6,000 simulator games per setting, seed 7, share of games won by turns 6 / 7 / 8. `keep` is the
keep score needed for a 7 (land count in range +1, a `keep_if_any` card +2).

| min lands | max lands | keep | T6 | T7 | T8 |
|---|---|---|---|---|---|
| 2 | 4 | 1 | 13.4% | 35.9% | 61.5% |
| 2 | 4 | 2 | 15.0% | 37.8% | 61.9% |
| 2 | 4 | 3 | 15.8% | 40.1% | 65.4% |
| 2 | 5 | 1 | 13.2% | 35.9% | 61.8% |
| 2 | 5 | 2 | 15.0% | 37.8% | 61.9% |
| **2** | **5** | **3** | **15.8%** | **40.2%** | **65.7%** |
| 3 | 4 | 1 | 14.4% | 37.9% | 63.9% |
| 3 | 4 | 3 | 14.3% | 37.5% | 63.8% |
| 3 | 5 | 1 | 14.1% | 37.9% | 64.1% |
| 3 | 5 | 3 | 14.5% | 37.8% | 64.1% |

The profile uses 2 / 5 / 3. The previous profile got 58.0% by turn 8 (3,000 games, seed 1) against
65.4% for the rebuilt one; the rules engine gets 47.2% by turn 8 with either.
