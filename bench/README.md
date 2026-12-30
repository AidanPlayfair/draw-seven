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
