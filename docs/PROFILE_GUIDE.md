# Writing draw-seven win lines (for people and LLMs)

You are adding **win lines** ("kits") to a draw-seven profile for one Magic deck. The simulator
checks every game: on each turn, are all the pieces of some line in hand (or findable by a tutor),
and is there enough mana to cast them? The engine already found Commander Spellbook combos, mana,
tutors, draw, drains and copy engines. Your job is only the **deck-specific lines it missed**.

## Output format

Output only TOML `[[kit]]` blocks. No prose, no other sections. Example:

```toml
[[kit]]
name = "Gray Merchant + clone drain"
enabler = true
slots = [{ "Gray Merchant of Asphodel" = 5 }, { "Phantasmal Image" = 2, "Phyrexian Metamorph" = 3 }, { "Viscera Seer" = 1 }]
setup = ["Viscera Seer"]
```

## Fields

- `name`: a short description of the line.
- `slots`: a list of slots. **Each slot is one piece the line needs.** A slot is a table of
  alternatives: any ONE of its cards fills it. The number is the mana you pay for that card on the
  winning turn (usually its mana value; 0 if it's free or already counted).
- Card names must be copied **exactly** from the deck list. Never invent cards. Never use a card
  that isn't in the deck.
- Do not put the commander in `slots`. Use `commander = true` (the default for Commander decks) if
  the line needs the commander on the battlefield, `commander = false` if it doesn't.
- `enabler = true`: the line also needs an "enabler" the profile lists (for example a card that
  makes all creatures the type the commander cares about).
- `setup = [...]`: pieces that can be cast on an earlier turn (permanents) instead of the winning
  turn.
- `extra = N`: extra mana the line needs beyond the slot costs (activations, a second spell, ...).
- Zone markers on a card name: `"Card@gy"` means the card must be in the graveyard (Entomb, Buried
  Alive and self-mill put it there); `"Card@lib"` means it only has to be in the library because
  the line finds it itself.
- `produces = [...]` (optional): what the line makes infinitely, from: mana, life, creatures,
  death, draw, treasures, artifacts, storm, etb, dig. Lines that win on their own don't need it.

## What counts as a line

A line is a set of cards that **wins the game, or makes an infinite loop with a payoff in the
line**, when assembled. Good lines to add:

- Finite kills: drain or damage that adds up to lethal (40 life x 3 opponents in Commander, 20 x 1
  in 1v1). Show your arithmetic in the name if it helps.
- Loops the commander enables that Commander Spellbook doesn't know about.
- Reanimation lines: put a creature in the graveyard, reanimate it, and its effect wins or tutors
  the rest.
- Tutor chains: a creature whose enter trigger tutors the remaining pieces.

Do not add: lines that only draw cards or make mana without a payoff; lines with cards not in the
deck; lines the draft already has (same cards).

## Rules of thumb

- Fewer slots is better. Each slot must be a card the deck really runs.
- Put cheap alternatives in the same slot (for example every free sacrifice outlet in one slot).
- If you aren't sure a line works, leave it out.
