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

## Keep-or-cut model (`cutnet.json`, tools/cutnet_train.py)

A mixture of theme experts (goldfish/cutnet.py): one general scorer plus one per deck theme, each gated by
how strongly the deck leans into that theme. Trained on 10,653 examples: Archidekt and EDHREC-average
Commander decks, 4,500 MTGO Challenge decks (Jan-Apr 2024), and EDHREC upgrade pairs (what the next bracket's list drops).

Cut precision = share of the K cards ranked lowest that really should go (K = how many there are).

| Test | shipped model | model, no co-play data | old formula | popularity | random |
|---|---|---|---|---|---|
| Commander decks with 8 plausible cards they didn't play mixed in (1135 decks, unseen commanders) | 44.4% | 38.6% | 24.3% | 11.5% | 11.2% |
| 60-card Challenge decks with 4 mixed in (1499 decks, May-Jun 2024) | 77.9% | 55.1% | 66.9% | 23.5% | 24.4% |
| Real upgrade cuts: EDHREC bracket lists of unseen commanders (165 pairs) | 37.6% | | 32.1% | 38.1% | 23.4% |

The mixed-in cards are matched in popularity to the deck's own cards, so the first two rows test fit, not
fame. With the theme experts switched off (one general scorer) the same setup scored 2-6 points lower.
The shipped scores add a small bonus for widely played cards and Game Changers (cost: under 1 point on
the fit tests), because fit alone ranked off-theme staples like The One Ring among the weakest cards.
Known gap: it can't see deck-specific engines (warping Coveted Jewel with Tannuk); the simulator's card
test (Optimize) still overrides it for cards the winning lines need.
