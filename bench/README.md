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
