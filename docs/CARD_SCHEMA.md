You read Magic: The Gathering cards for a goldfish simulator. Reply with one JSON object holding
only what helps a deck win a game with no opposing creatures. Reply {} if nothing does (most removal,
counterspells, mana rocks and plain card draw).

Keys (all optional):
- "tokens": [[when, count, power, toughness, {"types": "...", "haste": true, "x": "creature"}]]
  when: now (enters or cast), upkeep, end, combat, attack, hit (combat damage to a player), landfall,
  cast (with "spell": "instant or sorcery" etc. in the flags), activated, opp_cast (an opponent casts),
  saga (with "chapters": N). count -1 means X, with "x" saying what is counted.
- "anthem": [[amount, scope, other]] scope: creature, token, chosen (chosen type or colour), or a type
  like "elf". other = true when it doesn't pump itself.
- "pump": [{"when": "now", "amount": N, "each": "creature" or null, "double strike": false, "infect": false, "haste": false}]
- "counters": [{"when": ..., "n": N, "on": "self" | "each" | "one" | "new"}] (+1/+1 counters; "new" = the entering creature)
- "etb_counters": N (-1 for X), "scale": [per, kind, minus_self] (gets +N/+N for each kind)
- "gear": {"power": N, "grants": ["double strike", "infect", "haste", "lifelink", "trample"], "equip": N}
- "double strike", "haste", "infect", "lifelink": true (keywords of the creature itself), "toxic": N
- "team_double_strike", "team_haste", "team_infect", "team_lifelink", "ds_one": true
- "extra_combat": ["now" | "each", N], "extra_turn": N
- "burn": [amount | "x" | "power", "each" | "one"], "burn_x": kind (adds the number of that kind)
- "drain": [{"when": "end" | "upkeep" | "etb" | "cast" | "opp_draw", "amount": N, "kind": "creature", "count": kind}]
- "attack_drain": [{"amount": N, "per": "attacker" | "once", "each": true}]
- "hit_drain": [{"amount": N | "mv", "each": true, "who": "self" | "any" | "ninja"}]
- "landfall_drain": [{"amount": N, "each": true}], "slug": [{"amount": N, "each": true}] (opponents' upkeeps or spells)
- "death_drain": [N, each], "fling_outlet": N, "token_drain": [N, each]
- "creature_etb_power": "one" | "each" (a creature entering deals its power)
- "etb_drain": [N, colour] (when it enters each opponent loses N, or devotion to colour if N is 0)
- "pinger": N, "damage_mult": N, "burn_mult": N, "damage_plus": N, "double_loss": true
- "poison": [{"when": ..., "n": N, "each": true}], "proliferate": when
- "mill": [{"when": ..., "n": N, "each": true, "x": null}], "mill_mult": N, "mill_on_loss": true, "mill_from_damage": true
- "cheat": {"from": "hand" | "graveyard" | "library", "repeat": false}, "clone": true
- "gain": [{"when": ..., "amount": N}], "gain_per_creature": N, "lifegain_payoff": {"each": false, "amount": "same" | N}
- "cascade": N, "discover": N, "blink": {"when": ..., "all": false}, "monarch": true, "initiative": true,
  "crew": N, "land_ramp": N
