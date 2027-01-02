# draw-seven

A goldfish simulator and deck-tuning helper for combo decks: Commander (multiplayer and 1v1), Oathbreaker, Brawl, every 60-card format, and Limited.

* **`sim`**: how often your deck has a win set up by turns 1–5 with nobody interacting.
* **`compare`**: paired test of a change: same shuffles with and without the cards you add or cut.
* **`optimize`**: ranks candidate adds by how many more games they win, and (with `--cuts`) every
  card in the deck by how much worse the deck is without it.
* **`mulligan`**: tries keep rules (mulligan depth, what a 7 needs, land range) and ranks them.
* **`wincons`**: finds win conditions in your list using [Commander Spellbook](https://commanderspellbook.com)
  and EDHREC, including combos you're one card away from.
* **Role breakdown** (in `sim`): what share of the deck is ramp, draw, tutors, removal, combo pieces
  and so on, how often you've seen at least one by turn 3 and turn 5, and how many on average.
* **`suggest`**: compares your card types and mana curve with EDHREC decks for your commander (by
  bracket or theme), and suggests cards to add and cut, using EDHREC and Scryfall.
  The cut list comes from a small keep-or-cut model (`goldfish/cutnet.py`): one expert per deck theme plus a
  general one, trained on about 225,000 Commander and constructed tournament decks (through December 2026) to tell the cards players
  chose from ones they passed on, combined with the role/theme formula. Tested on held-out decks and by the
  simulator taking each card out (`bench/README.md`).
* **`import`**: loads a deck from a paste, a file or a link and prints a clean list.

Decks can come from a **pasted list**, a **file** (`.txt` or MTGO `.dek`), or a **link** to
Moxfield, Archidekt, MTGGoldfish, ManaBox or an mtgo.com decklist page.

Python 3.11+, standard library only.

## Run it from the repo page (no install)

**Web page (GitHub Pages).** Repo **Settings → Pages → Source: GitHub Actions**. The
"Deploy web page" workflow then publishes `https://aidanplayfair.github.io/draw-seven/` on every push. The
page runs the same Python code in your browser through [Pyodide](https://pyodide.org): paste a list,
pick a profile and press Run. One run fills in Simulate, Mulligans, Win cons, Recommend and Optimize (an optimized list that keeps at least the interaction you ask for). Compare and Limited are separate modes. Your inputs are remembered
in that browser. Browsers block reading Moxfield/Archidekt/etc. links from a web page, so paste the
list there. Commander Spellbook blocks requests from other sites, so the deploy ships a compact copy of its combo database (rebuilt weekly by `tools/build_spellbook_index.py`) and the page finds your combos locally.

**"Run goldfish" button (GitHub Actions).** **Actions → Run goldfish → Run workflow**. Choose the
command, give a deck link or a file in the repo (put your lists in `decks/`), a profile, and options.
It runs on GitHub's servers, so deck links and Commander Spellbook work. The report shows on the
run's summary page and as a downloadable file.

## Install

```bash
git clone https://github.com/AidanPlayfair/draw-seven.git
cd draw-seven
pip install -e .          # adds the `goldfish` command; or run `python -m goldfish ...`
```

## Quick start

```bash
# win rates by turn, using the Uugguu profile in profiles/
goldfish sim examples/uugguu.txt --profile uugguu --games 20000

# also count every winning combo Commander Spellbook finds, plus a board state of your own
goldfish sim examples/uugguu.txt --profile uugguu --auto-wincons \
    --win "Uugguu, the Omniplasm + Omni-Changeling + Biovisionary + Carrion Feeder|Viscera Seer"

# does Artificial Evolution help, in place of Junji?
goldfish compare examples/uugguu.txt --profile uugguu --add "Artificial Evolution" --cut "Junji, the Midnight Sky"

# which cards would help most, and which matter least? (results also as CSV)
goldfish optimize examples/uugguu.txt --profile uugguu --cuts --max-price 30 --csv optimize.csv

# best mulligan rule for this deck
goldfish mulligan examples/uugguu.txt --profile uugguu

# win conditions: complete combos, one-card-away combos, EDHREC's most-played combos
goldfish wincons https://archidekt.com/decks/123456 --write-kits found.toml

# what to add and cut (compares with the cEDH bracket automatically for high-power lists)
goldfish suggest examples/uugguu.txt --profile uugguu
goldfish suggest examples/uugguu.txt --theme clones --bracket optimized

# paste a list straight in
pbpaste | goldfish sim - --profile uugguu        # macOS; on Linux use xclip -o, on Windows Get-Clipboard
```

## Deck input

| Source | How |
|---|---|
| Paste | `-` (stdin), or the whole list in quotes |
| Text file | Moxfield/Archidekt/ManaBox/Arena/MTGO text exports. `1 Card`, `1x Card`, `Card (SET) 123 *F*`, section headers (`Commander`, `Deck`, `Sideboard`, `Maybeboard`) and `*CMDR*` tags all work. Without a header, a trailing block of 1–2 cards after a blank line is taken as the commander. |
| MTGO | `.dek` files (commander from the sideboard), or an mtgo.com decklist URL (add `#playername` to pick a deck) |
| Moxfield | `https://moxfield.com/decks/<id>`. Moxfield often blocks scripts; if it does, use More → Export and paste. |
| Archidekt | `https://archidekt.com/decks/<id>/...` |
| MTGGoldfish | `https://www.mtggoldfish.com/deck/<id>` (uses the text download) |
| ManaBox | `https://manabox.app/decks/<id>`, best effort. If it fails, Share → Copy as text and paste. |

Use `--commander "Name"` (repeat for partners) if the commander isn't marked.

### Mechanics read from card text

Cards your profile doesn't mention get a role from their rules text, so any deck works without a profile:

- **Mana:** rocks and dorks (with how much they make: Sol Ring +2, Basalt Monolith +3), moxes (Mox Diamond costs a land, Mox Amber needs a legend), rituals, Lotus Petal, Lion's Eye Diamond, Spirit Guides, land ramp (Rampant Growth, Cultivate, Sakura-Tribe Elder), fixed treasure makers. Lands that always enter tapped lose a mana on the turn they're played (played early when possible); lands that tap for {C}{C} add one.
- **Tutors:** what they find (creature, artifact, instant or sorcery, mana value N or less, colour, legendary) and where it goes: hand, top of library (Vampiric, Worldly), battlefield for free (Natural Order), or graveyard (Entomb, Buried Alive, for reanimation lines). Creatures that tutor when they enter, repeatable tutors (Survival of the Fittest, Fauna Shaman from the next turn) and transmute.
- **Cards:** draw spells, card selection (Ponder, Impulse), draw-on-enter creatures (Mulldrifter for its evoke cost), upkeep draw engines (Phyrexian Arena, Dark Confidant: one card per turn after they land), wheels (counted as 4 new cards).
- **Copies:** clones (Phantasmal Image, Spark Double, Kiki-Jiki) stand in for extra copies of a creature a win line needs more than one of. Commanders and cards that copy things as part of a combo come in through the Commander Spellbook lines.

- **Cost reducers:** Foundry Inspector, Goblin Electromancer, Baral, the Medallions, Helm of Awakening, Herald's Horn (counted for any creature): once one is out, matching win-line pieces cost less (never below their coloured mana).
- **Extra land drops:** Exploration, Azusa (+2), Dryad of the Ilysian Grove, Oracle of Mul Daya, Burgeoning: more lands a turn while you have them in hand. Explore-style spells count as one extra land.
- **Cheating big things in:** warp (a card's own warp cost, or one a commander grants, like Tannuk's {2}{R} for artifacts and red creatures: the creature attacks with haste, is exiled at end step and can be cast again later at full price), Sneak Attack every turn, Through the Breach, Ilharg (back to hand at end step), dash, free colorless spells once a turn (Darksteel Monolith), hasty token copies (Kiki-Jiki, Orthion, Flameshadow Conjuring), myriad (Cybermen Squadron), free spells off the top (Etali, Sunbird's Invocation, Deep Space 9). **Blinks beat end-step triggers:** a creature that would be exiled, sacrificed or returned at end step stays if something blinks it first (Conjurer's Closet or Thassa at end step, Ephemerate, Ghostly Flicker or a flash blinker with spare mana, or a warped/sneaked Worldgorger Dragon, which brings everything back when it leaves). Worldgorger is never hard-cast for damage, since its enter trigger exiles everything you control. **Ending the turn** (Sundial of the Infinite, Obeka, Time Stop, Discontinuity) with those triggers on the stack keeps every warped/sneaked creature and every hasty token copy (Kiki-Jiki, Flameshadow) for good. **Treasures:** made on attack or combat damage (Goldspan, Ragavan, Ancient Copper Dragon's d20, RMS Titanic's damage), each upkeep or from opponents' draws (Smothering Tithe), worth two with Goldspan, spent after lands. **Mana from earlier:** Neheb's postcombat mana and, with Vedalken Orrery-style flash, unspent mana (spent at the last opponent's end step) count toward the next turn. Also read: Terror of the Peaks, Myojin, Overlords (enter or attack), team double strike when attacking, Skitterbeam's cast copies (tokens, so warp doesn't take them), Jeska's Will, Charred Foyer and other impulse draw, Chimil's end-step discover, Riders of the Mark, Calamity, Dragon's Smile and Warped Space (free spells from exile, so a warped card comes back free), Wild-Magic Sorcerer. The deck advice also reads this as a plan ("cheating big things into play": enablers that cheat, payoffs that are big creatures), since EDHREC has no tag for it.
- **Untap keys:** Voltaic Key and Manifold Key untap your best artifact rock each turn (Sol Ring + Key = one more mana a turn).

### Card names

Every list is checked first: alternate names (Universes Beyond/Within and other flavour names, e.g. *Starfleet HQ, Under Assault* is **Phyrexian Tower**) and close misspellings are read as the real card, so combos, EDHREC, EDH Top 16 and profiles all match; the same card listed twice under two names in a singleton deck, and names Scryfall doesn't know, are flagged. Profiles are renamed the same way. The notes appear at the top of the Simulate tab.

### Engines found automatically (any deck, any format)

Profiles are optional. Every simulation also reads these off the list:

- **Commander Spellbook combos** are counted by default (`--no-auto-wincons` turns them off), in every format: Spellbook's combos aren't Commander-only. Infinite-mana combos use mana sinks in the deck (Walking Ballista, Fireball) as their payoff.
- **A race to lethal** runs for every deck (`--no-damage-race` turns it off). It reads every card's text and plays out each way EDHREC strategies win (see [docs/STRATEGIES.md](docs/STRATEGIES.md) for all 427 of them, with a benchmark deck each):
  - **Bigger and wider boards:** tokens from any trigger, token and counter doublers, anthems and lords, +1/+1 counters, team pumps (Craterhoof), */* creatures, Doran-style toughness damage.
  - **Voltron:** equipment and auras with equip costs, double strike, exalted; commander damage counts at 21.
  - **More combat:** extra combats and turns, haste, attack triggers, vehicles with crew.
  - **Poison and mill:** infect, toxic and proliferate (10 poison kills); mill to empty libraries, with Bruvac-style doublers.
  - **Burn and drains:** burn and X spells, damage doublers, pingers, drains on every kind of trigger (Gray Merchant devotion, Nekusar, Sulfuric Vortex, Yuriko), aristocrats with sac outlets.
  - **Lifegain and landfall:** lifegain payoffs (Sanguine Bond, Vito); landfall from land drops, ramp spells and fetch lands.
  - **Cheats and spells:** reanimation and Sneak Attack; storm, cast triggers (Talrand, Vivi), prowess, cascade and discover.
  - **Card flow:** cantrips and draw engines add cards, blink re-triggers enter effects (Brago), clones copy the best creature, the monarch draws.
  - **The initiative:** the Undercity is ventured into when you take it and every upkeep after (you keep it in a goldfish), along the best path for damage: Secret Entrance, Forge, Trap! (5 life), Catacombs (4/1 Skeleton), Throne of the Dead Three (best creature of the top ten with three counters), then again.
  - **Alternate wins** that need no combo (Felidar Sovereign, Epic Struggle, Mayael's Aria).

  A game counts as won when the opponents' worth of damage, commander damage, poison and mill adds up to all of them, and the win is credited to whichever did the most.
- **Copy engines:** "whenever a [type] creature you control dies, create token copies of it" (Uugguu). Type enablers (Maskwood Nexus, Arcane Adaptation, Leyline of Transformation, Unnatural Selection, Artificial Evolution) and changelings are detected. With a free sac outlet, drain creatures are sacrificed for copies that drain again, so Gray Merchant + a clone with Uugguu is found as lethal.
- **Tutor bursts:** a copy engine plus a creature that tutors when it enters or exploits (Spellseeker, Rune-Scarred Demon, Sidisi, Formidable Speaker) tutors 1 + N times. Any combo the deck has whose pieces those tutors can find becomes a line, including graveyard routes (Entomb + Shallow Grave for Scholar of the Ages) and loops that fetch their own payoff. With no profile, Uugguu finds Spellseeker into Scholar this way.

### Combos and commander engines without a profile

- **Where pieces start.** Commander Spellbook says whether each piece must be on the battlefield, in hand, in the graveyard or in the library. Graveyard pieces count when they're in the graveyard (Entomb, Buried Alive, or a dig engine), and library pieces only need to be in the deck, because the combo finds them itself (Spellseeker chains).
- **Summoning sickness.** When Spellbook says a piece "does not have summoning sickness" (Devoted Druid tapping for mana), it has to be cast on an earlier turn; the same goes for the commander.
- **Self-mill commanders.** A commander's "pay X: mill N cards, then return a permanent card ..." ability is read as a dig engine (Tayam), and Spellbook's commander self-mill loops (Tayam + Devoted Druid) are used to mill the whole library, even when Spellbook lists conditions for them.

With no profile at all, Tayam now sets up a win by turn 5 in about 49% of games (74% with the hand-written profile), and Uugguu in about 6% (25%). A profile still knows lines and enablers Commander Spellbook doesn't.

- **Mana doublers:** Mana Reflection and Nyxbloom Ancient (all your mana x2 / x3), Zendikar Resurgent, Mirari's Wake, Caged Sun, Gauntlet of Power, Heartbeat of Spring (+1 per land), Virtue of Strength (lands x3), from the turn after they land.
- **Untap all lands:** Early Harvest, Turnabout, High Tide count as one-shot mana equal to your lands in play minus their cost.
- **Alternative costs:** free spells (Force of Will, Snuff Out, Daze, Fierce Guardianship) cost nothing; Phyrexian mana is paid with life; convoke uses your creatures (and the commander), and Fallaji Wayfarer gives multicolored spells convoke; affinity and improvise use your artifacts; delve uses about two graveyard cards a turn; "costs {1} less for each artifact/creature" counts what you've cast.
- **Drains:** recurring "each opponent loses life / takes damage" from the commander or the deck (Eriette's end step for each Aura, Impact Tremors and Purphoros on creatures entering, Guttersnipe on instants and sorceries, Nekusar, Underworld Dreams, Sheoldred and Orcish Bowmasters on every card opponents draw: in their draw steps, plus extra draws from Howling Mine-style cards, plus wheels and "each player draws" spells you cast, which are held until a punisher is out) are added to the damage race, which turns on automatically when a deck has one. Auras and spells that target an opponent's creature or permanent are assumed to have a legal target.

Not modelled, because they need an opponent to do something: Rhystic Study, Mystic Remora, Smothering Tithe, Dockside Extortionist, and interaction (a goldfish never needs it).

## Generate a profile (with optional on-device AI)

```bash
python -m goldfish profile my-deck.txt --write my.toml           # everything the engine detects, editable
python -m goldfish profile my-deck.txt --prompt                  # prompt for any LLM: guide + deck + draft
python -m goldfish profile my-deck.txt --llm ollama:qwen2.5:14b  # ask a local open model (Ollama) for extra lines
```

On the web page, the profile is **written automatically on Run** when none is picked (shown as "Generated from this deck"), or with **Generate profile from deck**. No AI is involved: the rules engine reads the cards, and in our benchmarks it reads them more accurately than the models did (84% vs 76% on 50 cards newer than any training data, with no invented effects against 13%). Under **On-device AI (optional)**, **Add lines with on-device AI** runs the biggest open-source model your device can handle, in your browser (WebLLM: Auto picks the largest instruct model that fits, about 8B on a computer and 3B on a phone, and steps down if it won't load; downloaded once and cached; needs WebGPU: Chrome or Edge on a computer, Safari 26+ on Apple devices). The model follows [docs/PROFILE_GUIDE.md](docs/PROFILE_GUIDE.md); every line it writes is parsed and checked (card names matched to your deck, made-up cards dropped) before it's added, named "AI: …".

## EDH Top 16 (cEDH tournament lists)

```bash
python -m goldfish top16 my-deck.txt            # what tournament lists for your commander play that you don't
```

Shows entries, top cuts, the most-played cards in tournament lists from the last year that aren't in your list (within your bracket's limits), and the cards in your list those decks rarely play. On the web page it's part of the Recommend tab, and its staples are among the cards Optimize tries. EDH Top 16 has no public API and blocks other websites, so the page uses a weekly snapshot (`tools/build_edhtop16_snapshot.py`, commanders with at least 5 entries); the command line asks the site directly.

## Limited deck builder (sealed and draft)

Give it your pool and it builds 2–3 deck options:

```bash
python -m goldfish limited my-pool.txt                 # 3 options
python -m goldfish limited my-pool.txt --options 2 --no-splash
python -m goldfish limited my-pool.txt --ratings my-ratings.csv --write best.txt
```

- **Card ratings.** It uses 17lands games-in-hand win rates for the set when 17lands returns data (`--set FDN`, `--draft-format PremierDraft`). Otherwise it uses a built-in estimate based on rarity, removal, stats for the cost, evasion and card advantage. For the best results, pass `--ratings` with a `name,rating` CSV or a 17lands card-ratings export.
- **Colours.** It tries every colour pair and mono-colour, plus a splash (up to 3 strong single-pip cards) when the splash scores better. The options it returns use different colour pairs.
- **Shape.** Each deck has 23 playables with at most 2 six-drops and at most 5 cards at 5 or more mana. It swaps cards in to reach at least 14 creatures and 5 two-drops.
- **Lands.** It plays 16 lands (with a 24th spell) for low curves and 17 otherwise. On-colour duals from the pool go in first, and basics are split by coloured pips, with at least 1–2 sources for a splash.
- **Clock.** Each option is goldfished for 20 damage, so you can see how fast it kills.

The web page has a **Limited builder** tab. Each option there has a copy button, and the copied text pastes into Arena.

## Formats

`--format` (or `format = "..."` in a profile) sets deck size, life, opponents, mulligan rules,
play/draw and the legality check. Without it, the format is guessed from the list: a commander
and ~100 cards means Commander, 40 cards means Limited, anything else is a 60-card deck.

| | Formats |
|---|---|
| Commander-style | `commander`, `cedh`, `duel` (1v1, 20 life), `brawl` / `standardbrawl` (59 + commander, 25 life), `oathbreaker` (the signature spell counts as always available), `paupercommander`, `predh` |
| 60-card | `standard`, `pioneer`, `modern`, `legacy`, `vintage`, `pauper`, `premodern`, `timeless`, `historic`, `constructed` (no legality check) |
| Limited | `limited` (40 cards) |

What changes with the format:

* **Multiplayer Commander:** you draw on turn 1 and the first mulligan is free.
* **1v1 formats:** you're on the play by default, so you skip the first draw (use `--draw` for the other
  case), and mulligans are plain London mulligans.
* **No commander:** 60-card and Limited decks have none, so lines don't need one.
* **Deck size, life and opponents** follow the format.

`goldfish import --format modern deck.txt` reports deck size, too many copies, and banned or
not-legal cards using Scryfall's legality data. `suggest` uses EDHREC's Commander data, so it only
works for Commander-style formats. Every other command works for every format.

`profiles/druid-combo.toml` with `examples/druid-combo-60.txt` is an illustrative Modern example
(Devoted Druid + Vizier of Remedies):

```bash
goldfish sim examples/druid-combo-60.txt --profile druid-combo            # on the play
goldfish sim examples/druid-combo-60.txt --profile druid-combo --draw
```

## Profiles

A profile (TOML) tells the simulator what your deck is trying to do. On the web page, **Import profile** loads a .toml file from your device (it's remembered as "Imported from a file" and goes into share links) and **Download profile** saves whatever is in Edit profile. `profiles/uugguu.toml` is a
full example; `profiles/template.toml` is a starting point. Cards a profile mentions that aren't
in your deck are ignored, so it's fine to leave lines in for cards you're only considering.

* **`[mana.rocks]`** permanents (cost, extra mana per turn from next turn, colours)
* **`[mana.oneshot]`** rituals, Petal, LED: used on the combo turn
* **`[mana.commander_mox]`** Mox Amber-style; **`[mana.land_mox]`** Mox Diamond-style
* **`[draw]`** cantrips: cost on an earlier turn, extra cards seen
* **`[[tutor]]`** `finds` uses a small filter language: `any`, card types, colour words,
  `multicolored`, `legendary`, `nonland`, `mv<=2` / `mv=3` / `mv>=6`, with `|` for "or".
  `timing`: `now`, `next_turn` (sorcery to top), `instant_top` (instant to top, same turn from turn 2).
* **`[enablers]`** for decks like Uugguu that need a type-changer; `free_in_opening_hand` for Leyline-style cards
* **`[[kit]]`** a win line: slots of `{card = combo-turn cost}`, `commander`, `enabler`, `extra` mana, and `setup` pieces that may be cast on earlier turns. `[groups]` lets you reuse slot sets as `"@NAME"`.
* **`[[win]]`** the easy way: a **winning board state** as a list of cards (`"A|B"` for alternatives). Costs come from Scryfall, and permanents count as setup. You can also pass these on the command line with `--win "A + B + C"`.

## Optimize and mulligan tuning

`goldfish optimize` tests candidates one at a time on the same shuffles as your current list. It
puts each one in an empty slot, or in place of `--replace CARD` if the deck is full. Candidates are:

* cards your profile knows that aren't in the deck
* the pieces that would complete the most winning Commander Spellbook combos
* anything you pass with `--try`

`--cuts` does leave-one-out: it replaces each card with a blank and reports the change, least
valuable first. Interaction always scores zero here, because nobody interacts with a goldfish.

`goldfish mulligan` tries every combination of:

* mulligan depth: none, free 7, down to 6, down to 5
* what a 7 needs to keep: the right land count, a key card from `keep_if_any`, or both
* several land ranges

It prints the lines to put in your profile's `[mulligan]` section.

Both commands accept `--max-price`, `--no-game-changers` and `--gc-limit`.

## Opponents who interact (optional)

Settings → *Opponents interact* (or `--disruption light|typical|heavy`) turns the goldfish into a game against
opponents who answer you. Each opponent draws removal or a counterspell with some chance each turn (light 12%,
typical 25%, heavy 45%) and holds up to two. In the simulator a win attempt is stopped while they hold more
answers than the protection you've seen (counterspells, protection spells, hexproof and indestructible givers),
costing a turn. In the rules engine they counter your best spells (unless you counter back from hand) and
remove your best creature or planeswalker before combat; hexproof, shroud and indestructible work as printed.
With it on, the optimizer values protection and redundancy instead of treating them as dead cards. The Druid
combo deck goes from 74% to 48% (typical) and 27% (heavy) by turn 5.

## How sure a result is

Card tests and swaps are played on the same shuffles, so each difference comes with a standard error from the
game-by-game differences. The Optimize tab and the `optimize` command show each value ± its 95% range and
call every swap *clearly better* (over two standard errors), *probably better* (over one) or *can't tell yet*.
Swaps between one and two standard errors automatically get three times the games before they're shown.

**What "better" means** (More settings → Optimise for, or `--objective`): *most wins by the last turn*
(default), *earliest wins* (earlier turns count more), or *the whole curve* (every turn counts the same).
For resilience, optimise with opponents interacting (above).

## Understanding results, history and offline use

* **Watch a sample game**: after a rules engine check, one game turn by turn (what was cast, combo lines found,
  what the opponents answered).
* **Why this swap**: each swap says why the cut goes (never part of a win, or no measurable difference) and
  what the add does.
* **Whole-deck search**: plays 60 random lists built from the best adds and least useful cards, fits what
  each add and cut is worth together (a surrogate model), builds the best list on it and checks it against the
  one-swap-at-a-time plan. On Tannuk (300 games a list, checked on fresh shuffles) it found +11.3 ±2.5 points
  where the plan found +4.4 ±2.2.
* **Search combinations of these swaps**: plays random subsets of the planned swaps, fits what each swap and
  each pair adds, and picks the best set (swaps that only work together, or get in each other's way).
* **Keep optimizing from this list**: runs the whole analysis again on the optimized list (repeat to climb).
* **Version history**: every changed list you run is saved in your browser with its result and what changed;
  load any earlier version back.
* **Installable and offline**: add the page to your home screen; after the first visit it works offline.
* **Share with the project** (opt-in): opens a GitHub issue with the list and its results; nothing is sent
  unless you submit it.
* **New sets**: a weekly job repacks Forge's card scripts, so new cards run in the rules engine as soon as
  Forge has them.

## Output: charts, CSV and share links

* `--csv FILE` on `sim`, `compare`, `optimize` and `mulligan`; `--json` for scripts.
* The web page draws a win-by-turn chart and tables for each result. It has **Copy CSV**,
  **Download CSV** and **Copy share link**. The link holds your deck and settings, compressed into
  the URL (`#s=…`). Nothing is uploaded anywhere: whoever opens it gets the same inputs and presses Run.

## Non-combo wins: damage and alternate-win cards

**Damage.** `--damage [N]`, `--power [N]` and `--commander-damage [N]` add win states:
* `--damage`: total combat damage dealt so far.
* `--power`: power attacking in a single turn.
* `--commander-damage`: commander damage; 21 kills one opponent.

The first two default to lethal, which is life × opponents: set them with `--life` and
`--opponents`, or in `[win_states]`. Each turn the race casts what adds the most damage per mana
(creatures, tokens, pumps, equipment, drains, burn: everything in the list above), then attacks with
everything that can, with no blockers. Cards listed in `[damage_cards]` (e.g. Gray Merchant = 4)
deal that much to each opponent when cast. In a profile:

```toml
[[threshold]]
name = "Beatdown"
kind = "damage"        # damage | power | commander_damage
amount = 120
```

**Alternate-win cards.** Cards like Helix Pinnacle, Felidar Sovereign, Laboratory Maniac, Epic
Struggle, Revel in Riches and Mechanized Production win once you have an infinite amount of
something. Each win line can say what it makes infinite with `produces = ["mana", "creatures", ...]`;
Commander Spellbook combos are tagged automatically. The simulator then adds "engine + alt-win
card" lines, with the card replacing the line's usual payoff (`payoff_slot`). Known alt-win cards
are used automatically when they're in the deck. Add others with `--alt "Card=needs"` (append
`@upkeep` if it wins at your next upkeep) or a profile entry:

```toml
[[altwin]]
card = "Helix Pinnacle"
needs = "mana"         # mana | life | creatures | death | draw | treasures | artifacts | storm | etb
upkeep = true
```

```bash
goldfish compare mydeck.txt --profile uugguu --add "Helix Pinnacle"      # alt-win picked up automatically
goldfish sim mydeck.txt --profile uugguu --turns 8 --damage --commander-damage
```

The web page has the same settings under "Other ways to win".

## Self-mill commanders and dig engines (Tayam, Hermit Druid, …)

Profiles can describe engines that mill cards and play from the graveyard:

```toml
[[dig]]
name = "Tayam"
commander = true          # the engine is the commander (or: card = "Hermit Druid")
cost = 3                  # mana per activation
mill = 3                  # cards per activation (or until_basic = true for Hermit Druid)
returns = "permanent mv<=3"   # one card matching this goes from the graveyard to the battlefield per activation
counters = 3              # counters removed per activation...
counter_per_creature = 1  # ...and how many each creature brings (Tayam's vigilance counters)
taps = false              # true if the ability has {T} (engine must have been out a turn)
```

On each turn the simulator tries:

* **No digging.**
* **1, 2, 3… activations**, as far as mana and counters allow. Milled cards that match `returns` can fill
  a line's slots for free. Slots written as `"Card@gy"` are filled by that card being in the graveyard
  (reanimation targets, flashback, Gravecrawler-style cards).
* **A full mill of the library**, once a line tagged `produces = ["dig"]` is assembled (e.g. Tayam +
  Devoted Druid). Then every line made of returnable permanents can be completed from the graveyard.
  Commander Spellbook's "infinite self-mill" combos are tagged automatically.

Wins found by digging are labelled, e.g. "… (dug 2x with Tayam)" or "… (milled the library with Tayam +
Devoted Druid)". A line's `earlier = [...]` marks pieces that must already be in play because they
tap: Devoted Druid has to tap for mana, so it can't be summoning sick.

`profiles/tannuk.toml` and `examples/tannuk.txt` are a mono-red warp/cheat example, built card by card for the list: rocks, reducers, draw and cascade, a mulligan tuned by simulation for a 33-land top-heavy list, and 24 one-turn lines in four families, each hard-cast, warped (Tannuk) and through Sneak Attack: Worldgorger loops (Kiki-Jiki, Flameshadow Conjuring or The Fire Crystal copying it, with Terror of the Peaks or Overlord as the payoff), Port Razer infinite combats (Kiki-Jiki or Calamity), Orthion's five copies of Terror of the Peaks or Craterclaw Colossus, and Blightsteel + Cybermen Squadron. Everything else is the damage race.

`profiles/tayam.toml` and `examples/tayam.txt` (the EDHREC cEDH average list) are a worked example:

```bash
goldfish sim examples/tayam.txt --profile tayam
goldfish compare examples/tayam.txt --profile tayam --cut "Devoted Druid" --add "Plains"
```

## Win-condition finder

`goldfish wincons DECK` asks Commander Spellbook which combos are complete in your list and which are
one card away. It ranks the one-away cards by how many winning combos they'd complete, and adds
EDHREC's most-played combos for your commander. Combos that make something infinite but don't win on
their own (infinite deaths, ETBs, storm) are paired with payoffs found in your list (e.g. Blood
Artist, Zulaport Cutthroat, storm cards).

Commander Spellbook's requirements are read too:

* **Templates** like "a Zombie" or "a permanent castable for {C}" are matched against your deck with
  the template's Scryfall query.
* **Zones** matter: battlefield pieces count as setup, and graveyard pieces just need to be in the deck.
* The **mana a combo needs** is added to the combo turn.
* **Conditional combos** are listed but not simulated: ones that only go near-infinite, or that need
  "sufficient" creatures in graveyards and the like.

`--auto-wincons` on `sim`/`compare` turns all of those into simulator kits. `--write-kits FILE`
saves them as TOML so you can edit them into a profile.

## Suggestions

`goldfish suggest` compares card types and the nonland mana curve with EDHREC. It uses the cEDH
bracket automatically for lists with 4+ Game Changers and ≤31 lands, or set `--bracket` / `--theme`.
It then lists:

* **adds** from EDHREC's pages for your commander, weighted toward the types and mana values you're short on
* **gap fillers** from Scryfall (in your colours, legal in Commander, sorted by EDHREC popularity)
* **cuts**: lowest-inclusion cards in over-full types and mana values. Pieces of your profile's lines
  and of any complete Spellbook combo are protected. Interaction is down-weighted, since a goldfish
  can't measure it.

Filters: `--max-price USD` (cheapest printing, from Scryfall) and `--no-game-changers`. Game
Changer limits follow the bracket you compare with: none for exhibition and core, up to 3 for
upgraded, or set `--gc-limit N`. Game Changers and prices are shown next to each card. Small brackets (e.g. cEDH pages for niche commanders) are built from few
decks, so read their averages loosely.

## Deck-specific advice

The Recommend tab's **For this list** section reads your deck's own plan, not just the commander's
EDHREC page. It finds the themes your cards build (tokens, +1/+1 counters, sacrifice, graveyard,
landfall, a creature type, ...) and what the list is short of: payoffs for a well-fed engine, more
enablers for its payoffs, cheap on-plan cards, protection for a commander that drives the plan,
recursion, the roles decks at your bracket run, lands and colour fixing. For each gap it lists cards
that do that job, legal and in your colours, bracket and budget, ranked by how they fit this list:
how often real decks play them with your distinctive cards, the commander's EDHREC synergy, and
creature type. Cards in the simulator's winning lines are never suggested as cuts, and once the
Optimize step has run its measured value of each card is used too.

**Keep or mulligan?** (Mulligan tab) plays a specific seven, dealt at random or typed in, against a
fresh seven and says which finishes faster.

**What do you want from this deck?** (Analyze tab) takes a request in your own words, such as
"casual, under $150, no tutors" or "more tokens, no board wipes", and turns it into settings: bracket,
price cap, no Game Changers, minimum interaction, max swaps, themes to lean into or away from, and
categories to avoid (stax, tutors, extra turns, land destruction, combos, counterspells, board wipes).
The fills skip avoided cards, cards in the list that go against the request are listed first to cut,
and with a price cap each card over it gets the closest cheaper cards that do the same job.

Card similarity: every card has 64 numbers worked out from its rules text (`data/cardvec.json`, made by
`tools/cardvec.py` with TF-IDF, no model), so cards that do similar jobs sit close together. The ranker
uses it as one more input, and it finds the cheaper swaps.

How the AI parts were tested, and why most of the tool doesn't use one: [docs/ADVICE.md](docs/ADVICE.md).

## Rules engine (exact rules, Forge card scripts)

`goldfish/rules/` is a second, much more exact engine. It plays goldfish games under the real rules: the
stack, triggered abilities, replacement effects (token and counter doublers, enters-tapped, damage doublers),
state-based actions, continuous effects in layer order (rule 613: Humility, Blood Moon, anthems, copies),
first and double strike, commander tax and commander damage, and costs and mana paid the way the rules say.
What each card does comes from [Forge](https://github.com/Card-Forge/forge)'s card scripts (34,000+ cards),
interpreted in Python, so cards behave as printed instead of as read by regular expressions. Keyword abilities
Forge builds in Java (overload, cumulative upkeep, station, class levels, persist, unearth, foretell, delve,
spree and ~90 more) are in `goldfish/rules/keywords.py`; 99.4% of card slots in real Commander decks run exactly.
Keywords granted to cards in your hand count (Tannuk's warp {2}{R} on artifacts and red creatures), and a warped card exiled at end step can be cast again later. "Pay {0} rather than pay the mana cost" effects (Dragon's Smile, Warped Space, Darksteel Monolith) are an extra way to cast a card you could already cast from that zone, once a turn per source; they don't let you cast any exiled card. Wild-Magic Sorcerer's cascade applies to the first spell cast from exile each turn.

Combos have to actually work. When a known combo's pieces are out (from Commander Spellbook or the profile),
the engine searches short sequences of casting and activating on copies of the game. A sequence that wins is
played; one that returns the board to where it started with something gained (mana, damage, tokens, counters)
is a loop, and it's repeated until the game is won. Devoted Druid + Vizier of Remedies + Walking Ballista, or
Thassa's Oracle + Demonic Consultation, win because the rules let them, not because a list says so. Any of your
permanents' abilities can start a line (a sac outlet, an untapper), and when no line wins outright, one that gets
closer to a combo (a tutor burst that finds missing pieces) is played and the search carries on from there.
Profile slots marked `@lib` (a card the line tutors) don't have to be drawn first. Long setups the engine's player
doesn't plan yet, like Uugguu's (a type-changer, a sac outlet and a death trigger together) or Tayam's self-mill
loop, still win less often in the engine than in the simulator.

Where it's used:

* **Simulate tab → "Check with the rules engine"**: win rates by turn under the full rules next to the
  simulator's, how the engine's games were won, and every card it couldn't run exactly. **Why games stall**:
  for each turn, the share of games where you cast nothing and why (no land to play, spells cost more than your
  lands, castable-looking spells left in hand, no spells left), the biggest cause on turns 2–5 with what would
  help, and the cards that sat in hand 3+ turns most often.
* **Optimize → rules engine verdict** (automatic): every swap the simulator picks is played under the full rules
  on the same shuffles as your list, in batches of 100, until it's clearly better, clearly worse (past 2.6
  standard errors) or clearly no different (95% range within ±0.5 points), up to 1,500 games. Swaps the engine
  finds worse are left out, the rest are checked together, and that list can go straight into the decklist box.
* **Simulate → "Test the mana base with the rules engine"**: ±1 and ±2 lands (basics in the colour your spells
  are shortest of, for your least valuable spells), moving a basic between colours, and a ramp package, each
  tested the same way, with how each change moves the stalled turns.
* **Mulligan → "Learn keep rules with the rules engine"**: about 2,000 games keeping any seven and 1,000
  taking a mulligan; each seven is scored by how its game went, and the keep rule (land range, cheap spells) that
  beats the average mulligan most is checked against the engine's own rule on fresh games.
* **`engine` command**: the same from the command line, also with `--add`/`--cut` to check a swap.
  `python3 -m goldfish.cli engine examples/druid-combo-60.txt --games 200`
* **The keep-or-cut model steers the engine's player**: cards the model rates highly for this deck are
  cast and tutored for first.
* **The simulator reads cheats from Forge**: what a "put onto the battlefield" card can cheat in (its
  creature type, colour or mana value limit) comes from Forge's script when there is one.

**It runs in Rust.** `engine/` is a line-by-line Rust port of `goldfish/rules/`, compiled to WebAssembly for
the page and to a native binary for the command line and tools. It plays the same games: with the same seed
every game ends the same way, turn by turn (checked on 2,320 games across 58 Commander decks plus the example
combo decks, `tools/engine_parity.py`; `tests/test_engine_rust.py` runs in CI). It's 15–40 times faster than
the Python engine (about 1 ms a game natively, 2 ms in the browser; combo decks gain the most). The Python
code stays the reference: `run_games` uses Rust when it's there and falls back to Python otherwise
(`GOLDFISH_ENGINE=python` forces Python). Build it with `cargo build --release --manifest-path engine/Cargo.toml`.

It's still slower than the simulator (~1,200 games a second), so it runs fewer games, and its player is a
simple goldfish AI: a big gap between the two can mean a line the AI doesn't know how to play, not only a
card the simulator misreads. Cards Forge hasn't scripted yet are
played as vanilla cards from their Scryfall type, cost and stats, and listed. Benchmarks: [bench/README.md](bench/README.md).

Forge's scripts are packed into `data/forge/` by `tools/forge_pack.py` (1,024 shards; the page fetches only
the ones a deck needs).

## What the model does and doesn't do

* Multiplayer: you draw on turn 1. Free mulligan to 7, then London mulligans to 6 and 5, with a simple
  keep rule (land count plus a key card from `keep_if_any`). Bottomed cards: extra lands first, then
  interaction.
* One land per turn. Rocks/dorks are cast as early as possible.
* **Colours are checked:** the commander must be castable (lands, fetches, dorks, rituals, moxen). Every
  coloured pip of the spells cast on the combo turn must be payable from that turn's sources (checked
  as a matching problem). Turn this off with `--no-colors`.
* **Cards the profile doesn't mention** get a simple automatic role where it's clear-cut: mana
  rocks/dorks, "search for a card" tutors, cheap card draw. Turn this off with `--no-auto-roles`.
* A line counts as "set up" when its pieces are in hand (or tutorable, up to two tutors deep) and the
  mana works out: setup pieces fit in earlier turns, everything else on the combo turn.
* Nobody interacts, and lines are assumed to work once assembled. Counterspells and removal show up as
  dead cards unless something rewards casting them (Talrand, prowess), in which case opponents are assumed
  to give them targets. Things a goldfish can't have aren't played out: goad, stealing, voting, dungeons other than the Undercity,
  coin flips and die rolls (the deck's other wins still count). Use the sim to compare versions of your deck, not as a prediction of real games.
* Typical speed: about 1,200 games/second per core for a profile with ~30 lines. The command line
  uses all cores but one (`--workers`). The web page runs one Python worker per core, up to 4.

## Data sources

Card data from [Scryfall](https://scryfall.com/docs/api), combos from
[Commander Spellbook](https://commanderspellbook.com), averages and recommendations from
[EDHREC](https://edhrec.com). Responses are cached in `~/.cache/edh-goldfish` (set
`EDH_GOLDFISH_CACHE` to move it), and requests are rate-limited. Please be kind to these free services.

## Tests

```bash
python -m unittest discover -s tests -t .
```

Copyright (c) 2026 Aidan Playfair. Licensed under the GNU General Public License v3 or later (see LICENSE); earlier
versions were MIT. Card effects are partly translated from [Forge](https://github.com/Card-Forge/forge)'s card scripts
(GPL-3). Not affiliated with Wizards of the Coast or any of the sites above.
