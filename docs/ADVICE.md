# Deck-specific advice

The Recommend tab's **For this list** section, the Mulligan tab's **Keep or mulligan?** check, and the
on-device model's advice tasks. Code: `goldfish/deckai.py`, `goldfish/handcheck.py`; benchmarks and
training data: `tools/advice.py`; training: `tools/train_advice.py`.

## Who does what

The code does everything that has a right answer, so the model can't get it wrong:

- **Reading the deck.** Themes from the cards' own text (tokens, +1/+1 counters, sacrifice, graveyard,
  spells, artifacts, enchantments, landfall, lifegain, draw, blink, voltron, and a creature type when
  the commander names one or a third of the creatures share it), each split into enablers (feed the
  plan) and payoffs (turn it into value). Role counts (removal, ramp, draw, ...) and mana.
- **Finding gaps.** Thin engines and payoff/enabler imbalance, too few cheap on-plan cards, protection
  for a commander that drives the plan, recursion for graveyard/sacrifice plans, the roles decks at
  the bracket usually run, land count, colours the lands can't pay for, and (when the simulator ran)
  where games stalled.
- **Candidates.** Every card that does the gap's job, legal in Commander, inside the colour identity,
  within the bracket's Game Changer limit and the budget. On the web page they come from the
  commander's EDHREC page, cards played alongside this deck's distinctive cards in real decks, and a
  Scryfall search built for the gap.
- **The no-model ranking.** Co-play with this list (lift over chance, ignoring staples), the
  commander's EDHREC inclusion and synergy, overall popularity, and creature-type fit. Weights are
  fitted on masked training decks only (`tools/advice.py tune`).
- **Cuts.** Cards that do least for the deck's themes and roles. Cards in the simulator's winning
  lines, drain and damage cards it reads, and clones are never listed; when the Optimize step has run,
  each card's measured leave-one-out value is used too.
- **Keep or mulligan.** The simulator plays the exact seven many times and compares it with a fresh
  seven under the deck's normal mulligan rules.

The model only ever re-ranks a shortlist the code built and explains its picks. Parsers throw away
any card that isn't on the list, so it can't recommend an illegal, off-colour, over-budget or
made-up card.

## Model tasks

| Task | Prompt | Answer |
|---|---|---|
| Gap order | deck summary + detected gaps | `{"order": [gap ids]}` |
| Fill a gap | deck, gap, shuffled shortlist | `{"picks": [{"card", "why"}]}` |
| Cuts | deck + lowest-rated cards | `{"cuts": [{"card", "why"}]}` |
| Counts per bracket | deck without its role cards | `{"removal": n, ..., "lands": n}` |
| Keep or mulligan | deck + seven cards | `{"keep": bool, "why"}` |
| How it wins | deck + the simulator's winning lines | `{"text"}` (checked: only deck cards, only pairs that win together) |

## Training data (training commanders only)

- **Masked real decks** (Archidekt): a deck loses 3–6 cards that do one job; the answer is the
  shortlisted cards the owner actually played, and the gap that was emptied.
- **Real later edits** (Archidekt keeps when each card was added): cards added three or more weeks
  after the deck was built, as answers to the gaps the earlier list had.
- **EDHREC bracket averages**: what the optimized version adds to and cuts from the core version.
- **Counts**: each real deck's role counts at its owner's stated bracket.
- **Mulligans**: hands labelled by the simulator.
- **Simulator preferences** (DPO): two refills of the same masked theme gap, the faster one preferred.
  Only for theme gaps: a goldfish can't value removal or other interaction, so it isn't allowed to
  teach the model to cut it.
- A replay of the original card and deck data, so the model keeps what it learned before.

## Benchmarks (held-out commanders; `bench/advice*`)

Every deck of a test commander is held out: the 217 commanders of the first benchmark plus a fifth
of the rest by hash. Co-play statistics and tuned weights come only from training decks.

| Benchmark | What it measures | Baselines |
|---|---|---|
| masked: gap found | the emptied job is in the top 1 / top 3 gaps | the code's own order |
| masked: exact@8 | share of the removed cards in the top 8 | EDHREC most-played for the job, random legal card, no-model ranker |
| masked: plausible@8 | share of picks that the removed card or other real decks of that commander play | same |
| masked: beyond EDHREC | share of plausible picks outside the commander's EDHREC top 50 | same |
| fill speed | the simulator plays the gutted deck refilled by each method: turns slower than the original | same |
| history adds@20 | real later adds predicted | EDHREC top 20, random |
| versions adds@20, cuts@8 | EDHREC core → optimized (favours EDHREC: those lists are EDHREC's) | EDHREC, random |
| counts error | mean absolute error per role at the stated bracket | bracket norms |
| mulligan | agreement with the simulator, turns lost on wrong calls | 2–5 lands rule |
| explain | faithful (no made-up cards or pairings), covers the top lines | template |
| new cards | 50 cards from after all training data, labelled by hand | rules engine alone |
| blind rating | `web/rate.html`: AI picks vs EDHREC picks, sides hidden | — |

A goldfish only measures speed, so the speed benchmark is reported next to the ones built from what
real players did, never folded into one score.

## Where an AI is and isn't used (December 2026 review)

After the 4B v2 benchmarks, every AI job was compared against the best no-model version:

| Job | Best version | AI on the page? |
|---|---|---|
| Reading cards / writing profiles | Rules engine (84% on new cards, 0 invented effects; tuned 4B 76%, 13% invented) | Optional button only |
| Ranking fills for a gap | No-model ranker (52% vs v2 18% on the same decks) | No |
| Cuts, mulligans, explanations, role counts | Simulator and templates (the model's wins were within a few points) | No |
| Similar cards / cheaper swaps | TF-IDF vectors; a neural embedding was no better | No model at run time |
| Plain-English requests | Rules, plus a model when the rules understand nothing (54% → 62% on held-out wording) | Yes, on request |
| New-set rules patterns | Rules written by hand; Qwen3-14B drafts only fit their own card | Developer tool, nothing merged |

So the tool runs without any model. The on-device AI stays under **On-device AI (optional)** and in the
"let the on-device AI read it" link for requests the rules don't understand.

Request settings (`goldfish/intent.py`): `bracket`, `bracket_delta`, `deck_budget`, `card_budget`, `nogc`,
`min_interaction`, `min_interaction_delta`, `max_swaps`, `focus`, `drop`, `avoid`. A deck budget becomes a
per-card cap of budget/40 (about twice an even share per slot). `avoid` categories are read from card text
and roles (`deckai.avoided`); "combos" uses the simulator's winning lines.
