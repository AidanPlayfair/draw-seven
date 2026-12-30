# Strategies: how each one wins, and how the simulator plays it

Every strategy on [EDHREC's tag list](https://edhrec.com/tags), grouped by how the deck actually takes players out. The **benchmark** columns are a check that the simulator sees those wins: for each tag, EDHREC's most popular commander for it, EDHREC's average deck for that commander and tag, 600 goldfish games against 3 opponents at 40 life, Commander Spellbook combos on (the page's defaults).

Goldfish numbers are fast by design (no blockers, removal or counterspells) and an average deck isn't a tuned one, so read them as "the route is played", not as how fast the deck is in real games.

## Go wide: many creatures, then pump the team

**What the simulator plays:** Creature tokens from every trigger (enters, upkeep, end step, attack, landfall, spells cast, combat damage, tap abilities, X = number of something), token doublers, anthems and lords, team pumps (Overrun, Craterhoof), haste for the team.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Tokens | 213,466 | Baylen, the Haymaker | 32% | 94% | damage and drain to lethal 89%, commander damage to lethal 5% |
| Treasure | 22,172 | Mr. House, President and CEO | 7% | 34% | damage and drain to lethal 34% |
| Populate | 12,301 | Trostani, Selesnya's Voice | 21% | 78% | damage and drain to lethal 78% |
| Go Wide | 9,966 | Trostani, Selesnya's Voice | 35% | 87% | damage and drain to lethal 87% |
| Anthems | 5,875 | Edgar Markov | 12% | 69% | damage and drain to lethal 41%, combo: Exquisite Blood + Sanguine Bond 9% |
| Eggs | 3,267 | Atla Palani, Nest Tender | 1% | 44% | damage and drain to lethal 41%, combo: Polyraptor + Goblin Bombardment 1% |
| Squirrels | 2,618 | Chatterfang, Squirrel General | 18% | 78% | damage and drain to lethal 58%, commander damage to lethal 12% |
| Amass | 2,239 | Sauron, the Dark Lord | 0% | 46% | commander damage to lethal 38%, damage and drain to lethal 8% |
| Saprolings | 2,038 | Shroofus Sproutsire | 26% | 98% | damage and drain to lethal 98% |
| Weenies | 1,871 | Arabella, Abandoned Doll | 36% | 98% | damage and drain to lethal 98% |
| Party | 1,596 | The Destined Warrior | 77% | 99% | damage and drain to lethal 90%, commander damage to lethal 9% |
| Thopters | 1,221 | Breya, Etherium Shaper | 3% | 80% | damage and drain to lethal 75%, commander damage to lethal 4% |
| Myriad | 1,116 | Muddle, the Ever-Changing | 6% | 74% | damage and drain to lethal 71%, combo: Rionya, Fire Dancer + Port Razer 2% |
| Hare Apparent | 670 | Baylen, the Haymaker | 17% | 94% | damage and drain to lethal 91%, commander damage to lethal 3% |
| Offspring | 418 | Zinnia, Valley's Voice | 5% | 70% | damage and drain to lethal 70% |
| Incubate | 158 | Brimaz, Blight of Oreskos | 39% | 89% | damage and drain to lethal 56%, poison to lethal 30% |
| Servos | 60 | Cayth, Famed Mechanist | 26% | 89% | damage and drain to lethal 88% |
| Squad | 46 | Marneus Calgar | 19% | 88% | damage and drain to lethal 65%, commander damage to lethal 24% |

## Go tall: bigger creatures

**What the simulator plays:** +1/+1 counters (enters with N or X, each turn, on attack, on landfall, on each creature, when you gain life), counter doublers (Hardened Scales, Doubling Season), proliferate, */* and "+1/+1 for each" creatures, pump spells, toughness as damage (Doran, Arcades).

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| +1/+1 Counters | 169,485 | The Wise Mothman | 1% | 53% | damage and drain to lethal 40%, mill to lethal 12% |
| Big Mana | 18,186 | Zhulodok, Void Gorger | 4% | 81% | commander damage to lethal 54%, damage and drain to lethal 28% |
| -1/-1 Counters | 13,196 | Auntie Ool, Cursewretch | 8% | 68% | damage and drain to lethal 64%, commander damage to lethal 4% |
| Stompy | 10,827 | Pantlaza, Sun-Favored | 16% | 88% | damage and drain to lethal 87% |
| Proliferate | 10,556 | Atraxa, Praetors' Voice | 69% | 97% | poison to lethal 86%, damage and drain to lethal 5% |
| Eldrazi | 7,578 | Ulalek, Fused Atrocity | 2% | 48% | damage and drain to lethal 41%, commander damage to lethal 5% |
| Defenders | 7,137 | Arcades, the Strategist | 3% | 82% | damage and drain to lethal 78%, commander damage to lethal 3% |
| Modified Creatures | 6,859 | Cloud, Ex-SOLDIER | 9% | 83% | commander damage to lethal 60%, damage and drain to lethal 23% |
| Toughness Matters | 6,265 | Arcades, the Strategist | 4% | 83% | damage and drain to lethal 79%, commander damage to lethal 4% |
| Counters Matter | 4,268 | Tidus, Yuna's Guardian | 4% | 69% | damage and drain to lethal 47%, commander damage to lethal 21% |
| Mutate | 3,877 | Otrimi, the Ever-Playful | 0% | 66% | damage and drain to lethal 42%, commander damage to lethal 24% |
| Hydras | 2,976 | Zaxara, the Exemplary | 7% | 55% | damage and drain to lethal 49%, commander damage to lethal 4% |
| Power Matters | 2,569 | Eshki, Temur's Roar | 14% | 90% | damage and drain to lethal 90% |
| Power | 2,231 | Zilortha, Strength Incarnate | 14% | 94% | damage and drain to lethal 49%, commander damage to lethal 45% |
| Modular | 2,137 | Zabaz, the Glimmerwasp | 7% | 31% | damage and drain to lethal 31% |
| Devoid | 1,540 | Ulalek, Fused Atrocity | 2% | 48% | damage and drain to lethal 40%, commander damage to lethal 5% |
| Annihilator | 1,526 | Ulalek, Fused Atrocity | 2% | 42% | damage and drain to lethal 35%, commander damage to lethal 5% |
| Experience Counters | 1,521 | Atreus, Impulsive Son // Kratos, Stoic Father | 2% | 76% | damage and drain to lethal 75%, commander damage to lethal 1% |
| Charge Counters | 1,362 | Inspirit, Flagship Vessel | 15% | 51% | damage and drain to lethal 51% |
| Explore | 1,192 | Hakbal of the Surging Soul | 2% | 75% | damage and drain to lethal 62%, commander damage to lethal 13% |
| Rat Colony | 1,143 | Marrow-Gnawer | 52% | 98% | damage and drain to lethal 98% |
| Slime Against Humanity | 867 | Aeve, Progenitor Ooze | 5% | 77% | damage and drain to lethal 71%, commander damage to lethal 6% |
| Enrage | 806 | Wayta, Trainer Prodigy | 40% | 60% | combo: Boros Reckoner 26%, combo: Blazing Sunsteel 21% |
| Vanilla | 614 | Jasmine Boreal of the Seven | 5% | 87% | damage and drain to lethal 86%, commander damage to lethal 1% |
| Lhurgoyfs | 514 | Disa the Restless | 39% | 92% | damage and drain to lethal 83%, commander damage to lethal 9% |
| Relentless Rats | 429 | Marrow-Gnawer | 15% | 95% | damage and drain to lethal 95% |
| Spore Counters | 424 | Slimefoot, the Stowaway | 11% | 86% | damage and drain to lethal 84%, combo: Ashnod's Altar + Doubling Season 2% |
| Heroic | 297 | Feather, the Redeemed | 1% | 65% | damage and drain to lethal 48%, commander damage to lethal 16% |
| Bloodthirst | 99 | Indoraptor, the Perfect Hybrid | 1% | 42% | damage and drain to lethal 28%, commander damage to lethal 10% |
| Craft | 89 | Tetzin, Gnome Champion | 1% | 34% | damage and drain to lethal 31%, commander damage to lethal 4% |
| Power-up | 61 | Hulk, Gamma Goliath | 5% | 88% | commander damage to lethal 44%, damage and drain to lethal 44% |
| Level Up | 29 | Atraxa, Praetors' Voice | 11% | 60% | damage and drain to lethal 38%, commander damage to lethal 22% |
| Increment | 18 | Berta, Wise Extrapolator | 2% | 24% | damage and drain to lethal 23% |
| Training | 5 | Elder Arthur Maxson | 21% | 94% | damage and drain to lethal 61%, commander damage to lethal 33% |

## Voltron: one big attacker, usually the commander (21 commander damage kills)

**What the simulator plays:** Equipment and auras (+N/+N, double strike, infect, haste, lifelink, "+1/+1 for each"), equip costs, aura and equipment tutors that attach (Light-Paws), exalted, commander damage tracked separately.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Voltron | 63,636 | Cloud, Ex-SOLDIER | 31% | 91% | commander damage to lethal 46%, combo: The Reaver Cleaver + Aggravated Assault 31% |
| Equipment | 48,373 | Cloud, Ex-SOLDIER | 9% | 82% | commander damage to lethal 59%, damage and drain to lethal 23% |
| Flying | 29,981 | Giada, Font of Hope | 11% | 72% | damage and drain to lethal 72% |
| Auras | 26,878 | Eriette of the Charmed Apple | 12% | 89% | damage and drain to lethal 78%, commander damage to lethal 11% |
| Commander Matters | 16,945 | Y'shtola, Night's Blessed | 0% | 34% | damage and drain to lethal 34% |
| Unblockable | 5,146 | Jin Sakai, Ghost of Tsushima | 2% | 39% | damage and drain to lethal 27%, commander damage to lethal 12% |
| Deathtouch | 3,926 | Fynn, the Fangbearer | 90% | 100% | poison to lethal 100% |
| Keywords | 1,987 | Odric, Lunarch Marshal | 6% | 67% | damage and drain to lethal 64%, commander damage to lethal 3% |
| Indestructible | 892 | Inspirit, Flagship Vessel | 7% | 42% | damage and drain to lethal 42% |
| Sunforger | 838 | Feather, the Redeemed | 1% | 53% | damage and drain to lethal 36%, commander damage to lethal 17% |
| Cheerios | 786 | Flubs, the Fool | 6% | 15% | combo: Food Chain + Squee, the Immortal 15% |
| Exalted | 617 | Rafiq of the Many | 2% | 51% | commander damage to lethal 38%, damage and drain to lethal 13% |
| Landwalk | 526 | Hakbal of the Surging Soul | 1% | 70% | damage and drain to lethal 60%, commander damage to lethal 10% |
| Stoneblade | 461 | Nahiri, Forged in Fury | 2% | 67% | commander damage to lethal 41%, damage and drain to lethal 26% |
| Reach | 434 | Shelob, Child of Ungoliant | 5% | 85% | damage and drain to lethal 41%, commander damage to lethal 38% |
| Mounts | 427 | Jandor, Fortuned Traveler | 17% | 86% | damage and drain to lethal 82%, commander damage to lethal 4% |
| Skulk | 197 | MacCready, Lamplight Mayor | 4% | 43% | damage and drain to lethal 32%, poison to lethal 7% |
| Menace | 160 | J. Jonah Jameson | 15% | 61% | damage and drain to lethal 61% |
| Horsemanship | 64 | Sun Quan, Lord of Wu | 5% | 66% | poison to lethal 40%, damage and drain to lethal 22% |
| First Strike | 26 | Tsagan, Raider Warlord | 22% | 78% | damage and drain to lethal 78% |
| Dethrone | 18 | Marchesa, the Black Rose | 4% | 55% | damage and drain to lethal 31%, commander damage to lethal 13% |

## More combat: extra damage steps

**What the simulator plays:** Double strike, extra combat phases (one-shot and every turn), extra turns, attack triggers (Hellrider, Brimaz, Adeline), vehicles with crew, haste.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Aggro | 107,615 | Krenko, Mob Boss | 53% | 96% | damage and drain to lethal 82%, combo: Thornbite Staff + Skirk Prospector 7% |
| Extra Combats | 20,809 | Isshin, Two Heavens as One | 42% | 94% | damage and drain to lethal 89%, commander damage to lethal 5% |
| Vehicles | 14,026 | Shorikai, Genesis Engine | 1% | 36% | damage and drain to lethal 36% |
| Extra Turns | 10,945 | Tivit, Seller of Secrets | 50% | 70% | combo: Demonic Consultation + Thassa's Oracle 57%, combo: Tainted Pact + Thassa's Oracle 8% |
| Attack Triggers | 8,958 | Isshin, Two Heavens as One | 32% | 93% | damage and drain to lethal 92%, commander damage to lethal 1% |
| Tap / Untap | 5,924 | Hylda of the Icy Crown | 0% | 24% | commander damage to lethal 12%, damage and drain to lethal 11% |
| Zoo | 4,578 | Volo, Guide to Monsters | 5% | 72% | damage and drain to lethal 71%, commander damage to lethal 1% |
| Ninjutsu | 3,635 | Yuriko, the Tiger's Shadow | 27% | 91% | damage and drain to lethal 91% |
| Haste | 3,249 | Sonic the Hedgehog | 44% | 96% | damage and drain to lethal 70%, commander damage to lethal 26% |
| Spacecraft | 1,452 | Inspirit, Flagship Vessel | 14% | 51% | damage and drain to lethal 51% |
| Glass Cannon | 1,289 | Tifa Lockhart | 13% | 58% | commander damage to lethal 30%, damage and drain to lethal 9% |
| Freerunning | 649 | Ezio Auditore da Firenze | 8% | 78% | damage and drain to lethal 57%, commander damage to lethal 21% |
| Speed | 577 | Mendicant Core, Guidelight | 5% | 68% | damage and drain to lethal 42%, commander damage to lethal 27% |
| Mayhem | 338 | Norman Osborn | 0% | 20% | damage and drain to lethal 20% |
| Sneak | 317 | Splinter, Radical Rat | 7% | 73% | damage and drain to lethal 66%, commander damage to lethal 7% |
| Battles | 278 | Chief of the Wilds | 7% | 86% | damage and drain to lethal 73%, commander damage to lethal 14% |
| Banding | 256 | Soraya the Falconer | 0% | 65% | damage and drain to lethal 65% |
| Web-slinging | 242 | Peter Parker | 2% | 58% | damage and drain to lethal 58% |
| Double Strike | 56 | Tsagan, Raider Warlord | 16% | 78% | damage and drain to lethal 76%, commander damage to lethal 2% |
| Dash | 14 | Neriv, Heart of the Storm | 24% | 92% | damage and drain to lethal 87%, commander damage to lethal 5% |

## Poison: 10 poison counters

**What the simulator plays:** Infect (creatures, equipment, team pumps), toxic, poisonous, "gets a poison counter", proliferate.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Infect | 18,937 | Atraxa, Praetors' Voice | 70% | 98% | poison to lethal 94%, damage and drain to lethal 3% |
| Phyrexians | 3,721 | Atraxa, Praetors' Voice | 66% | 97% | poison to lethal 94%, damage and drain to lethal 1% |
| Oil Counters | 161 | Migloz, Maze Crusher | 16% | 80% | damage and drain to lethal 45%, commander damage to lethal 23% |

## Mill: empty their libraries

**What the simulator plays:** One-shot, every-turn, landfall, attack and combat-damage mill, tap abilities (Phenax's creatures mill their toughness), Persistent Petitioners groups, mill doublers (Bruvac, Fraying Sanity), Mesmeric Orb.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Mill | 45,083 | The Wise Mothman | 3% | 48% | damage and drain to lethal 29%, mill to lethal 15% |
| Rad Counters | 1,201 | The Wise Mothman | 2% | 63% | damage and drain to lethal 32%, commander damage to lethal 16% |
| Persistent Petitioners | 472 | Bruvac the Grandiloquent | 61% | 93% | mill to lethal 48%, combo: Fraying Sanity + Traumatize (milled the library with combo: Traumatize) 14% |
| Islands Matter | 60 | Eluge, the Shoreless Sea | 5% | 80% | commander damage to lethal 49%, damage and drain to lethal 31% |

## Burn and drain

**What the simulator plays:** Burn and X spells (X = the mana left), damage doublers (Fiery Emancipation, Torbran), pingers, end-step, upkeep, enter and cast drains, Gray Merchant devotion, opponents' upkeeps (Sulfuric Vortex, curses), opponents' draws (Nekusar, Sheoldred, wheels), combat-damage drains (Yuriko), "tap ten Elves" drains.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Burn | 70,451 | Kuja, Genome Sorcerer | 54% | 96% | damage and drain to lethal 85%, commander damage to lethal 11% |
| Group Slug | 26,343 | Valgavoth, Harrower of Souls | 2% | 68% | damage and drain to lethal 63%, commander damage to lethal 5% |
| Wheels | 17,806 | Nekusar, the Mindrazer | 40% | 92% | damage and drain to lethal 74%, combo: Peer into the Abyss + Underworld Dreams 13% |
| Lifedrain | 15,458 | Y'shtola, Night's Blessed | 0% | 48% | damage and drain to lethal 48% |
| X Spells | 14,193 | Zaxara, the Exemplary | 2% | 43% | damage and drain to lethal 38%, combo: Freed from the Real 2% |
| Self-Damage | 10,963 | Betor, Ancestor's Voice | 12% | 79% | damage and drain to lethal 68%, combo: Bloodthirsty Conqueror + Vito, Thorn of the Dusk Rose 5% |
| Energy (Energy isn't tracked; energy payoffs that just deal damage when they enter still count.) | 6,898 | Satya, Aetherflux Genius | 5% | 66% | damage and drain to lethal 65%, commander damage to lethal 2% |
| Pingers | 5,479 | Ghyrson Starn, Kelermorph | 0% | 41% | damage and drain to lethal 41% |
| Devotion | 5,122 | Clive, Ifrit's Dominant | 8% | 73% | damage and drain to lethal 66%, commander damage to lethal 7% |
| Fling | 1,659 | Ziatora, the Incinerator | 3% | 74% | damage and drain to lethal 54%, commander damage to lethal 20% |
| Firebending | 1,549 | Avatar Aang | 6% | 77% | damage and drain to lethal 71%, commander damage to lethal 6% |
| Shrines | 1,316 | Go-Shintai of Life's Origin | 0% | 25% | damage and drain to lethal 25% |
| Curses | 1,190 | Lynde, Cheerful Tormentor | 0% | 0% | – |
| Deserts | 1,163 | Hazezon, Shaper of Sand | 10% | 76% | damage and drain to lethal 73%, commander damage to lethal 3% |
| Life Exchange | 1,000 | Mister Negative | 0% | 30% | damage and drain to lethal 29%, commander damage to lethal 2% |
| Extra Upkeeps | 998 | Obeka, Splitter of Seconds | 32% | 69% | damage and drain to lethal 37%, combo: Mechanized Production 32% |
| Dragon's Approach | 948 | Niv-Mizzet, Visionary | 55% | 98% | damage and drain to lethal 93%, commander damage to lethal 5% |
| Hellbent | 264 | Flubs, the Fool | 0% | 3% | damage and drain to lethal 3% |
| Second Draw | 209 | Princess Irulan Corrino | 1% | 54% | damage and drain to lethal 54% |
| Swamps Matter | 30 | Korlash, Heir to Blackblade | 0% | 6% | commander damage to lethal 4%, damage and drain to lethal 2% |
| Mountains Matter | 26 | Themberchaud | 8% | 47% | damage and drain to lethal 34%, commander damage to lethal 12% |

## Aristocrats: sacrifice creatures for drains

**What the simulator plays:** Death drains (Blood Artist, Zulaport), fling outlets (Goblin Bombardment), free sac outlets, Teysa doubling death triggers, and the turn you sacrifice everything for lethal.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Aristocrats | 67,016 | Sephiroth, Fabled SOLDIER | 11% | 76% | damage and drain to lethal 62%, combo: Gravecrawler + Phyrexian Altar 10% |
| Sacrifice | 29,699 | Hearthhull, the Worldseed | 0% | 32% | damage and drain to lethal 32% |
| Food | 8,222 | Frodo, Adventurous Hobbit // Sam, Loyal Attendant | 3% | 27% | damage and drain to lethal 26%, commander damage to lethal 2% |
| Clues | 3,954 | Morska, Undersea Sleuth | 12% | 41% | damage and drain to lethal 33%, combo: Officious Interrogation + Mechanized Production 6% |
| Blood | 1,163 | Strefan, Maurer Progenitor | 0% | 57% | damage and drain to lethal 57% |
| LTB Effects | 553 | Henzie "Toolbox" Torre | 1% | 76% | damage and drain to lethal 76% |
| Rube Goldberg | 426 | Breya, Etherium Shaper | 14% | 55% | combo: Nim Deathmantle + Krark-Clan Ironworks + Weapons Manufacturing 21%, commander damage to lethal 17% |
| Self-Destruct | 296 | Hearthhull, the Worldseed | 1% | 31% | damage and drain to lethal 31% |
| Exploit | 88 | Henry Wu, InGen Geneticist | 4% | 51% | damage and drain to lethal 51% |

## Lifegain: turn life gained into damage

**What the simulator plays:** Life gained from creatures entering, lifelink (incl. team lifelink), "you gain N life" effects and drains, then payoffs (Sanguine Bond, Vito, Marauding Blight-Priest) and counters on gain (Ajani's Pridemate).

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Lifegain | 75,312 | Frodo, Adventurous Hobbit // Sam, Loyal Attendant | 3% | 28% | damage and drain to lethal 27%, commander damage to lethal 1% |

## Lands and landfall

**What the simulator plays:** Land drops, extra land drops, ramp spells and fetch lands that trigger landfall again, landfall tokens, counters, drains and mill, earthbend land creatures.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Ramp | 68,244 | Hearthhull, the Worldseed | 2% | 33% | damage and drain to lethal 33% |
| Lands Matter | 63,648 | Hearthhull, the Worldseed | 1% | 32% | damage and drain to lethal 32% |
| Landfall | 21,749 | Hearthhull, the Worldseed | 0% | 31% | damage and drain to lethal 31% |
| Snow | 4,023 | Jorn, God of Winter | 0% | 16% | damage and drain to lethal 10%, commander damage to lethal 6% |
| Earthbending | 2,667 | Toph, the First Metalbender | 21% | 89% | damage and drain to lethal 83%, combo: Bumi, Unleashed + Liquimetal Coating 2% |
| Guildgates | 2,183 | Nine-Fingers Keene | 2% | 53% | commander damage to lethal 33%, damage and drain to lethal 20% |
| Tron | 1,732 | Omo, Queen of Vesuva | 1% | 45% | damage and drain to lethal 45% |
| Land Animation (Lands that become creatures by a static effect aren't read; earthbend is.) | 1,640 | Toph, the First Metalbender | 26% | 89% | damage and drain to lethal 77%, commander damage to lethal 8% |
| Mana Dorks | 853 | Raggadragga, Goreguts Boss | 16% | 89% | damage and drain to lethal 62%, commander damage to lethal 20% |
| Mana Rocks | 342 | Aerid Konstrari | 20% | 86% | damage and drain to lethal 54%, commander damage to lethal 31% |
| Towns | 243 | The Wandering Minstrel | 5% | 96% | damage and drain to lethal 95% |
| Caves | 56 | Zoraline, Cosmos Caller | 0% | 72% | damage and drain to lethal 64%, commander damage to lethal 9% |
| Forests Matter | 41 | Titania, Nature's Force | 0% | 73% | commander damage to lethal 55%, damage and drain to lethal 18% |
| Plains Matter | 2 | Tataru Taru | 1% | 42% | damage and drain to lethal 42% |

## Cheat big creatures in

**What the simulator plays:** Reanimation (after Entomb, Buried Alive, discard outlets or a creature dying), Sneak Attack and Elvish Piper from hand, Natural Order from the library, Show and Tell.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Reanimator | 93,394 | Teval, the Balanced Scale | 16% | 82% | damage and drain to lethal 71%, commander damage to lethal 11% |
| Graveyard | 37,250 | Teval, the Balanced Scale | 15% | 84% | damage and drain to lethal 75%, commander damage to lethal 9% |
| Self-Mill | 24,143 | Teval, the Balanced Scale | 16% | 83% | damage and drain to lethal 74%, commander damage to lethal 9% |
| Dredge | 11,876 | The Necrobloom | 10% | 56% | damage and drain to lethal 56% |
| Birthing Pod | 7,472 | Henzie "Toolbox" Torre | 1% | 74% | damage and drain to lethal 74% |
| Flashback | 5,249 | Quintorius, History Chaser | 0% | 23% | damage and drain to lethal 23% |
| Unnatural | 4,706 | Bello, Bard of the Brambles | 0% | 33% | damage and drain to lethal 22%, commander damage to lethal 11% |
| Self-Discard | 3,804 | Hashaton, Scarab's Fist | 1% | 40% | damage and drain to lethal 40% |
| Polymorph | 1,606 | Jace, Multiverse Architect | 0% | 41% | damage and drain to lethal 41% |
| Sneak Attack | 1,321 | Obeka, Brute Chronologist | 2% | 65% | damage and drain to lethal 65% |
| Looting | 1,148 | Captain Howler, Sea Scourge | 12% | 84% | commander damage to lethal 44%, damage and drain to lethal 40% |
| Madness | 1,025 | Anje Falkenrath | 0% | 28% | damage and drain to lethal 27% |
| Primal Surge | 607 | Ruric Thar, the Unbowed | 10% | 91% | damage and drain to lethal 81%, commander damage to lethal 10% |
| Shadowborn Apostles | 581 | Athreos, God of Passage | 6% | 81% | commander damage to lethal 64%, damage and drain to lethal 17% |
| Delirium | 501 | Winter, Misanthropic Guide | 10% | 72% | damage and drain to lethal 70%, commander damage to lethal 2% |
| Descend | 230 | The Mycotyrant | 94% | 99% | commander damage to lethal 87%, damage and drain to lethal 12% |
| Retrace | 24 | Six | 1% | 35% | damage and drain to lethal 32%, commander damage to lethal 3% |

## Spells: casting lots of them

**What the simulator plays:** Storm (damage, drain, mill and token copies), cast triggers (Talrand, Young Pyromancer, Guttersnipe, Vivi), prowess, cantrips and draw engines feeding more spells, cascade and discover.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Spellslinger | 88,872 | Vivi Ornitier | 1% | 19% | damage and drain to lethal 13%, combo: Hullbreaker Horror + Mox Amber 4% |
| Storm | 24,102 | Vivi Ornitier | 8% | 28% | combo: Hullbreaker Horror + Sol Ring 10%, combo: Hullbreaker Horror + Mana Vault 5% |
| Cascade | 13,030 | Zhulodok, Void Gorger | 2% | 74% | commander damage to lethal 53%, damage and drain to lethal 21% |
| Spell Copy | 8,684 | Fire Lord Azula | 0% | 44% | damage and drain to lethal 34%, commander damage to lethal 9% |
| Affinity | 8,380 | Witherbloom, the Balancer | 0% | 48% | damage and drain to lethal 47%, commander damage to lethal 1% |
| Topdeck | 6,242 | Aminatou, Veil Piercer | 0% | 27% | damage and drain to lethal 27% |
| Cycling | 6,035 | Gavi, Nest Warden | 2% | 30% | damage and drain to lethal 30% |
| Cantrips | 5,571 | Lord of the Nazgûl | 0% | 38% | damage and drain to lethal 37%, commander damage to lethal 1% |
| Discover | 4,808 | Pantlaza, Sun-Favored | 9% | 85% | damage and drain to lethal 84%, commander damage to lethal 1% |
| Flash | 3,991 | Alela, Cunning Conqueror | 1% | 76% | damage and drain to lethal 76% |
| Prowess | 3,069 | Narset, Enlightened Exile | 0% | 73% | damage and drain to lethal 73% |
| Impulse Draw | 2,690 | Prosper, Tome-Bound | 0% | 10% | damage and drain to lethal 10% |
| Suspend | 1,216 | The Tenth Doctor // Rose Tyler | 0% | 12% | damage and drain to lethal 12% |
| Foretell | 1,160 | Kellan, the Kid | 0% | 43% | damage and drain to lethal 43% |
| Adventures | 1,076 | Beluna Grandsquall | 0% | 88% | damage and drain to lethal 84%, commander damage to lethal 4% |
| Delver | 1,037 | Teval, Arbiter of Virtue | 2% | 67% | commander damage to lethal 47%, mill to lethal 11% |
| Convoke | 1,019 | Kasla, the Broken Halo | 0% | 70% | damage and drain to lethal 57%, commander damage to lethal 13% |
| Lessons | 1,012 | Iroh, Grand Lotus | 0% | 42% | damage and drain to lethal 38%, commander damage to lethal 5% |
| Airbending | 894 | Avatar Aang | 6% | 80% | damage and drain to lethal 74%, commander damage to lethal 6% |
| Evoke | 689 | Ashling, the Limitless | 1% | 66% | damage and drain to lethal 64%, commander damage to lethal 2% |
| Waterbending | 667 | Avatar Aang | 6% | 80% | damage and drain to lethal 72%, commander damage to lethal 8% |
| Warp | 380 | Tannuk, Steadfast Second | 6% | 70% | damage and drain to lethal 68%, poison to lethal 1% |
| Plot | 323 | Kellan, the Kid | 0% | 45% | damage and drain to lethal 45% |
| Arcane | 275 | Kalamax, the Stormsire | 0% | 14% | damage and drain to lethal 8%, commander damage to lethal 6% |
| Prepared | 266 | Codie, Ravenous Codex | 0% | 36% | damage and drain to lethal 36% |
| Miracles | 262 | Lorehold, the Historian | 0% | 37% | commander damage to lethal 26%, damage and drain to lethal 12% |
| All Spells | 250 | Codie, Vociferous Codex | 0% | 0% | – |
| Kicker | 228 | Hallar, the Firefletcher | 7% | 56% | commander damage to lethal 38%, damage and drain to lethal 18% |
| Improvise | 202 | Ironheart, Clever Champion | 0% | 9% | damage and drain to lethal 6%, commander damage to lethal 4% |
| Summons | 161 | Terra, Magical Adept | 0% | 89% | damage and drain to lethal 70%, commander damage to lethal 19% |
| Modal Spells | 147 | Riku of Many Paths | 2% | 64% | damage and drain to lethal 47%, commander damage to lethal 18% |
| Repartee | 43 | Abigale, Poet Laureate | 0% | 55% | damage and drain to lethal 54%, commander damage to lethal 1% |
| Paradigm | 42 | Codie, Vociferous Codex | 7% | 25% | combo: Bloodthirsty Conqueror + Enduring Tenacity 14%, damage and drain to lethal 11% |
| Opus | 13 | Rootha, Mastering the Moment | 16% | 92% | damage and drain to lethal 92% |

## Value: card advantage, then whatever the deck's threats are

**What the simulator plays:** Draw engines and cantrips (extra cards each turn), blink re-triggering enter effects (Brago, Ephemerate), clones, cascade, monarch; the deck's creatures, tokens and drains finish.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Artifacts | 110,726 | Breya, Etherium Shaper | 10% | 60% | damage and drain to lethal 28%, commander damage to lethal 13% |
| Midrange | 56,834 | Kefka, Court Mage | 48% | 70% | combo: Demonic Consultation + Thassa's Oracle 56%, combo: Tainted Pact + Thassa's Oracle 8% |
| Enchantress | 52,164 | Go-Shintai of Life's Origin | 0% | 26% | damage and drain to lethal 26% |
| Blink | 39,281 | Brago, King Eternal | 0% | 26% | damage and drain to lethal 26% |
| Legends | 32,527 | Jodah, the Unifier | 37% | 97% | damage and drain to lethal 68%, commander damage to lethal 30% |
| Clones | 31,667 | Miirym, Sentinel Wyrm | 2% | 74% | damage and drain to lethal 40%, commander damage to lethal 35% |
| Card Draw | 30,652 | Nekusar, the Mindrazer | 26% | 90% | damage and drain to lethal 82%, combo: Peer into the Abyss + Underworld Dreams 5% |
| Historic | 25,496 | Jodah, the Unifier | 43% | 97% | damage and drain to lethal 70%, commander damage to lethal 27% |
| Good Stuff | 20,934 | Kenrith, the Returned King | 0% | 31% | commander damage to lethal 22%, damage and drain to lethal 10% |
| Toolbox | 14,980 | Sisay, Weatherlight Captain | 6% | 78% | commander damage to lethal 69%, damage and drain to lethal 8% |
| Chaos | 14,558 | Okaun, Eye of Chaos // Zndrsplt, Eye of Wisdom | 5% | 13% | combo: Frenetic Efreet + Chance Encounter 8%, damage and drain to lethal 5% |
| Planeswalkers | 13,738 | Atraxa, Praetors' Voice | 6% | 52% | damage and drain to lethal 24%, commander damage to lethal 17% |
| Zombies | 12,232 | Wilhelt, the Rotcleaver | 8% | 81% | damage and drain to lethal 78%, commander damage to lethal 2% |
| ETB | 11,438 | Ashling, the Limitless | 1% | 68% | damage and drain to lethal 66%, commander damage to lethal 2% |
| Exile | 10,113 | Ketramose, the New Dawn | 2% | 68% | damage and drain to lethal 49%, commander damage to lethal 18% |
| Activated Abilities | 6,085 | Agatha of the Vile Cauldron | 7% | 72% | damage and drain to lethal 51%, commander damage to lethal 20% |
| Monarch | 5,807 | Queen Marchesa | 1% | 78% | damage and drain to lethal 78% |
| Sagas | 5,777 | Tom Bombadil | 0% | 35% | damage and drain to lethal 27%, commander damage to lethal 8% |
| Morph | 4,974 | Kadena, Slinking Sorcerer | 2% | 49% | damage and drain to lethal 48% |
| Triggered Abilities | 4,918 | Katara, the Fearless | 2% | 66% | damage and drain to lethal 64%, commander damage to lethal 2% |
| Dungeon (The Undercity is played (taking the initiative: ventures on entering and every upkeep, best path for damage); the other dungeons aren't yet.) | 4,734 | Sefris of the Hidden Ways | 2% | 69% | damage and drain to lethal 69% |
| Ad Nauseam | 4,394 | Kraum, Ludevic's Opus // Tymna the Weaver | 55% | 74% | combo: Demonic Consultation + Thassa's Oracle 63%, combo: Tainted Pact + Thassa's Oracle 10% |
| Fight | 2,985 | Wolverine, Best There Is | 3% | 33% | commander damage to lethal 30%, damage and drain to lethal 3% |
| Bounce | 2,830 | Clement, the Worrywort | 0% | 52% | damage and drain to lethal 52% |
| Multicolor Matters | 2,704 | Aragorn, the Uniter | 52% | 98% | damage and drain to lethal 84%, commander damage to lethal 14% |
| Scry | 2,698 | Denzilore Fatehold | 0% | 34% | damage and drain to lethal 34% |
| Coin Flip (Coin flips aren't rolled; Chance Encounter counts through Spellbook combos only.) | 2,555 | Okaun, Eye of Chaos // Zndrsplt, Eye of Wisdom | 5% | 13% | combo: Frenetic Efreet + Chance Encounter 8%, damage and drain to lethal 4% |
| Sea Creatures | 2,345 | Kiora, Sovereign of the Deep | 4% | 71% | damage and drain to lethal 70%, commander damage to lethal 1% |
| Die Roll (Die rolls aren't rolled.) | 1,891 | Mr. House, President and CEO | 8% | 32% | damage and drain to lethal 32% |
| Surveil | 1,713 | Mirko, Obsessive Theorist | 1% | 54% | damage and drain to lethal 46%, commander damage to lethal 7% |
| The Ring (Ring tempts aren't played out; the ring-bearer attacks like any creature.) | 1,660 | Sauron, the Dark Lord | 0% | 51% | commander damage to lethal 40%, damage and drain to lethal 11% |
| Connive | 1,571 | Doctor Doom, King of Latveria | 1% | 48% | damage and drain to lethal 48% |
| Attractions (Attractions aren't played out.) | 1,490 | Myra the Magnificent | 0% | 33% | damage and drain to lethal 33% |
| Crime | 1,248 | Marchesa, Dealer of Death | 0% | 19% | damage and drain to lethal 19% |
| Outlaws | 1,165 | Laughing Jasper Flint | 0% | 85% | damage and drain to lethal 70%, commander damage to lethal 15% |
| Time Counters | 1,068 | The Tenth Doctor // Rose Tyler | 0% | 11% | damage and drain to lethal 11% |
| Hand Size | 1,029 | Winter, Misanthropic Guide | 10% | 62% | damage and drain to lethal 51%, combo: Peer into the Abyss + Underworld Dreams 8% |
| Federation | 849 | Giada, Font of Hope | 14% | 72% | damage and drain to lethal 69%, commander damage to lethal 2% |
| Rooms | 668 | Marina Vendrell | 0% | 13% | damage and drain to lethal 12%, commander damage to lethal 1% |
| Transform | 660 | Tovolar, Dire Overlord | 4% | 85% | damage and drain to lethal 74%, commander damage to lethal 11% |
| Voting (Votes need opponents; not played out.) | 541 | Tivit, Seller of Secrets | 2% | 45% | commander damage to lethal 32%, damage and drain to lethal 9% |
| Villainous Choice | 532 | Dr. Eggman | 1% | 51% | damage and drain to lethal 51% |
| Empower Jace | 477 | Jace, Multiverse Architect | 0% | 9% | damage and drain to lethal 9% |
| Saboteurs | 462 | Felix Five-Boots | 0% | 61% | damage and drain to lethal 36%, commander damage to lethal 26% |
| Color Hack | 414 | Aragorn, the Uniter | 0% | 54% | commander damage to lethal 34%, damage and drain to lethal 20% |
| Day / Night (Day and night aren't tracked.) | 377 | Tovolar, Dire Overlord | 1% | 79% | damage and drain to lethal 65%, commander damage to lethal 14% |
| Type Hack | 377 | Omo, Queen of Vesuva | 1% | 48% | damage and drain to lethal 48% |
| Paradox | 321 | The Thirteenth Doctor // Yasmin Khan | 2% | 58% | damage and drain to lethal 57% |
| Lure | 312 | General Marhault Elsdragon | 6% | 70% | damage and drain to lethal 44%, commander damage to lethal 26% |
| Phasing (Phasing isn't played out.) | 252 | King of the Oathbreakers | 10% | 59% | damage and drain to lethal 54%, commander damage to lethal 6% |
| Cybermen | 203 | Missy | 10% | 50% | damage and drain to lethal 43%, combo: Goblin Bombardment + Ruthless Ripper 3% |
| Bobbleheads | 188 | Mr. House, President and CEO | 1% | 36% | damage and drain to lethal 30%, commander damage to lethal 6% |
| Tempest Hawk | 175 | Momo, Friendly Flier | 0% | 29% | damage and drain to lethal 29% |
| Strange New Worlds | 170 | The Wandering Minstrel | 7% | 98% | damage and drain to lethal 98% |
| Stickers | 144 | Ambassador Blorpityblorpboop | 0% | 25% | damage and drain to lethal 25% |
| Clash | 137 | Marvo, Deep Operative | 0% | 18% | damage and drain to lethal 18% |
| Blight | 118 | Auntie Ool, Cursewretch | 9% | 64% | damage and drain to lethal 58%, commander damage to lethal 6% |
| Sunburst | 109 | Ramos, Dragon Engine | 11% | 45% | damage and drain to lethal 42%, commander damage to lethal 3% |
| Templar Knights | 106 | Sidar Jabari of Zhalfir | 3% | 94% | damage and drain to lethal 89%, commander damage to lethal 5% |
| Cephalids | 49 | Aboshan, Cephalid Emperor | 0% | 9% | damage and drain to lethal 9% |
| Job Select | 37 | The Wandering Minstrel | 13% | 91% | damage and drain to lethal 85%, commander damage to lethal 6% |
| Cid | 34 | Cid, Timeless Artificer | 0% | 54% | damage and drain to lethal 41%, commander damage to lethal 12% |
| Storied | 26 | Thorin, King of Durin's Folk | 3% | 83% | damage and drain to lethal 66%, commander damage to lethal 17% |
| Books | 25 | Whtz, the Bibliophile | 0% | 9% | damage and drain to lethal 9% |
| Dandan | 8 | Sliver Overlord | 1% | 66% | damage and drain to lethal 33%, commander damage to lethal 32% |
| Flying Men | 3 | Jodah, the Unifier | 16% | 82% | commander damage to lethal 46%, damage and drain to lethal 36% |
| Loci | 2 | The Wandering Minstrel | 0% | 89% | damage and drain to lethal 89% |

## Combos and alternate wins

**What the simulator plays:** Commander Spellbook's combos for the deck, alternate-win cards fed by infinite engines, and alternate wins the race checks itself (Felidar Sovereign, Test of Endurance, Epic Struggle, Mayael's Aria, Biovisionary).

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Combo | 127,513 | K'rrik, Son of Yawgmoth | 0% | 17% | damage and drain to lethal 17% |
| Turbo | 404 | Rograkh, Son of Rohgahh // Silas Renn, Seeker Adept | 58% | 77% | combo: Demonic Consultation + Thassa's Oracle 70%, combo: Tainted Pact + Thassa's Oracle 7% |
| Doomsday | 156 | Doctor Doom, King of Latveria | 0% | 34% | damage and drain to lethal 34% |

## Control, stax and denial: survive, then win with a finisher

**What the simulator plays:** A goldfish has no opponents to stop, so these decks are measured by their finishers (combos, threats, drains); the denial cards themselves don't add damage.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Control | 76,059 | Y'shtola, Night's Blessed | 0% | 41% | damage and drain to lethal 41% |
| Discard (Making opponents discard doesn't damage them unless a payoff does (Waste Not isn't read).) | 33,084 | Kefka, Court Mage | 0% | 36% | damage and drain to lethal 36% |
| Stax | 22,887 | Grand Arbiter Augustin IV | 0% | 1% | – |
| Theft (Stealing needs opponents' cards; a goldfish has none, so only the deck's own threats count.) | 22,820 | Maralen, Fae Ascendant | 4% | 87% | damage and drain to lethal 83%, commander damage to lethal 4% |
| Group Hug | 21,907 | Ms. Bumbleflower | 0% | 10% | damage and drain to lethal 10% |
| Forced Combat (Goad makes opponents attack each other; a goldfish has no opposing creatures, so only the deck's own damage counts.) | 16,797 | Killian, Decisive Mentor | 1% | 53% | commander damage to lethal 29%, damage and drain to lethal 24% |
| Pillow Fort | 13,673 | Queen Marchesa | 3% | 80% | damage and drain to lethal 68%, commander damage to lethal 12% |
| Tempo | 12,596 | Yuriko, the Tiger's Shadow | 36% | 88% | damage and drain to lethal 58%, combo: Demonic Consultation + Thassa's Oracle 30% |
| Hatebears | 11,379 | Winota, Joiner of Forces | 22% | 85% | damage and drain to lethal 58%, combo: Breath of Fury + Loyal Apprentice 11% |
| Land Destruction | 7,617 | Hearthhull, the Worldseed | 1% | 39% | damage and drain to lethal 39% |
| Counterspells | 5,462 | Baral, Chief of Compliance | 0% | 25% | damage and drain to lethal 25% |
| Politics | 4,659 | Queen Marchesa | 1% | 82% | damage and drain to lethal 74%, commander damage to lethal 8% |
| Donate (Giving opponents bad permanents (Hellkite Tyrant, Demonic Pact) doesn't happen in a goldfish.) | 4,086 | Jon Irenicus, Shattered One | 6% | 76% | damage and drain to lethal 67%, poison to lethal 6% |
| Aikido | 3,442 | Queen Marchesa | 1% | 55% | damage and drain to lethal 31%, commander damage to lethal 24% |
| Prison | 2,927 | Grand Arbiter Augustin IV | 0% | 0% | – |
| Turbo Fog | 472 | Angus Mackenzie | 0% | 0% | – |
| Blue Moon | 462 | Eluge, the Shoreless Sea | 3% | 55% | commander damage to lethal 32%, damage and drain to lethal 23% |
| Stun | 400 | Hylda of the Icy Crown | 0% | 22% | commander damage to lethal 12%, damage and drain to lethal 10% |

## Creature type: a tribe with lords and payoffs

**What the simulator plays:** Combat with the tribe's creatures, lords and anthems for that type, "+1/+1 for each other X", tribal token makers and cost reducers, plus whatever route the tribe uses (Elves' drains, Ninjas' combat damage).

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Dragons | 17,331 | The Ur-Dragon | 1% | 56% | damage and drain to lethal 47%, commander damage to lethal 8% |
| Elves | 12,946 | Lathril, Blade of the Elves | 22% | 95% | damage and drain to lethal 95% |
| Humans | 11,160 | Éowyn, Shieldmaiden | 61% | 96% | damage and drain to lethal 95%, commander damage to lethal 1% |
| Vampires | 9,826 | Edgar Markov | 16% | 69% | damage and drain to lethal 36%, combo: Exquisite Blood + Sanguine Bond 17% |
| Angels | 9,041 | Giada, Font of Hope | 16% | 75% | damage and drain to lethal 75% |
| Goblins | 8,026 | Krenko, Mob Boss | 55% | 97% | damage and drain to lethal 88%, combo: Thornbite Staff + Skirk Prospector 6% |
| Dinosaurs | 7,063 | Pantlaza, Sun-Favored | 7% | 88% | damage and drain to lethal 87% |
| Wizards | 5,685 | Inalla, Archmage Ritualist | 1% | 12% | damage and drain to lethal 9%, commander damage to lethal 2% |
| Demons | 4,841 | Kaalia of the Vast | 45% | 84% | combo: Master of Cruelties 56%, damage and drain to lethal 27% |
| Faeries | 4,221 | Alela, Cunning Conqueror | 1% | 75% | damage and drain to lethal 75% |
| Pirates | 4,021 | Edward Kenway | 2% | 82% | damage and drain to lethal 69%, commander damage to lethal 12% |
| Cats | 4,002 | Rin and Seri, Inseparable | 48% | 98% | damage and drain to lethal 98% |
| Merfolk | 3,841 | Hakbal of the Surging Soul | 1% | 73% | damage and drain to lethal 62%, commander damage to lethal 10% |
| Elementals | 3,800 | Ashling, the Limitless | 0% | 66% | damage and drain to lethal 65%, commander damage to lethal 2% |
| Knights | 3,404 | Sidar Jabari of Zhalfir | 19% | 93% | damage and drain to lethal 81%, commander damage to lethal 12% |
| Birds | 3,291 | Choco, Seeker of Paradise | 1% | 75% | damage and drain to lethal 63%, commander damage to lethal 12% |
| Rats | 3,230 | Wick, the Whorled Mind | 13% | 79% | damage and drain to lethal 79% |
| Ninjas | 3,172 | Yuriko, the Tiger's Shadow | 23% | 92% | damage and drain to lethal 92% |
| Slivers | 3,122 | The First Sliver | 19% | 90% | damage and drain to lethal 53%, commander damage to lethal 37% |
| Soldiers | 2,978 | Myrel, Shield of Argive | 78% | 97% | damage and drain to lethal 96% |
| Spirits | 2,947 | Millicent, Restless Revenant | 3% | 56% | damage and drain to lethal 56% |
| Allies | 2,880 | Avatar Aang | 5% | 78% | damage and drain to lethal 73%, commander damage to lethal 4% |
| Assassins | 2,747 | Ezio Auditore da Firenze | 7% | 78% | damage and drain to lethal 57%, commander damage to lethal 20% |
| Warriors | 2,411 | Najeela, the Blade-Blossom | 65% | 99% | damage and drain to lethal 64%, commander damage to lethal 32% |
| Shapeshifters | 2,361 | Morophon, the Boundless | 0% | 30% | damage and drain to lethal 20%, commander damage to lethal 10% |
| Dwarves | 2,217 | Magda, Brazen Outlaw | 1% | 67% | damage and drain to lethal 66% |
| Horrors | 2,205 | Captain N'ghathrod | 2% | 51% | damage and drain to lethal 46%, combo: Bruvac the Grandiloquent + Maddening Cacophony 2% |
| Insects | 2,082 | Grist, the Hunger Tide | 7% | 46% | damage and drain to lethal 46% |
| Spiders | 1,991 | Shelob, Child of Ungoliant | 4% | 86% | commander damage to lethal 41%, damage and drain to lethal 40% |
| Mutants | 1,882 | The Wise Mothman | 3% | 63% | damage and drain to lethal 36%, mill to lethal 14% |
| Rogues | 1,788 | Anowon, the Ruin Thief | 1% | 68% | damage and drain to lethal 68% |
| Wolves | 1,752 | Tovolar, Dire Overlord | 5% | 79% | damage and drain to lethal 67%, commander damage to lethal 12% |
| Clerics | 1,742 | Orah, Skyclave Hierophant | 5% | 66% | damage and drain to lethal 57%, combo: Exquisite Blood + Vito, Thorn of the Dusk Rose 4% |
| Dogs | 1,735 | Rin and Seri, Inseparable | 44% | 98% | damage and drain to lethal 98% |
| Heroes | 1,720 | Captain America, Team Leader | 5% | 70% | damage and drain to lethal 68%, commander damage to lethal 2% |
| Wraiths | 1,706 | Sauron, the Dark Lord | 0% | 53% | commander damage to lethal 35%, damage and drain to lethal 18% |
| Frogs | 1,702 | Clement, the Worrywort | 1% | 52% | damage and drain to lethal 51% |
| Rabbits | 1,698 | Finneas, Ace Archer | 81% | 99% | damage and drain to lethal 85%, commander damage to lethal 14% |
| Bears | 1,673 | Ayula, Queen Among Bears | 8% | 79% | damage and drain to lethal 78%, commander damage to lethal 2% |
| Villains | 1,539 | Doctor Doom, King of Latveria | 1% | 52% | damage and drain to lethal 52% |
| Werewolves | 1,419 | Tovolar, Dire Overlord | 5% | 83% | damage and drain to lethal 75%, commander damage to lethal 8% |
| Myr | 1,384 | Urtet, Remnant of Memnarch | 93% | 99% | damage and drain to lethal 92%, poison to lethal 7% |
| Artificers | 1,331 | Saheeli, Radiant Creator | 4% | 72% | damage and drain to lethal 52%, commander damage to lethal 20% |
| Snakes | 1,315 | Aphelia, Viper Whisperer | 23% | 89% | damage and drain to lethal 57%, combo: Wound Reflection 30% |
| Gods | 1,310 | Atreus, Impulsive Son // Kratos, Stoic Father | 3% | 76% | damage and drain to lethal 75% |
| Orcs | 1,212 | Sauron, the Dark Lord | 0% | 48% | commander damage to lethal 35%, damage and drain to lethal 14% |
| Treefolk | 1,154 | Doran, Besieged by Time | 2% | 39% | damage and drain to lethal 38%, commander damage to lethal 1% |
| Beasts | 1,144 | Slinza, the Spiked Stampede | 16% | 87% | damage and drain to lethal 66%, commander damage to lethal 12% |
| Halflings | 1,144 | Frodo, Adventurous Hobbit // Sam, Loyal Attendant | 4% | 25% | damage and drain to lethal 24% |
| Sphinxes | 1,025 | The Ur-Sphinx | 0% | 42% | damage and drain to lethal 35%, commander damage to lethal 8% |
| Otters | 1,019 | Alania, Divergent Storm | 0% | 22% | damage and drain to lethal 22% |
| Constructs | 1,002 | Dr. Eggman | 1% | 54% | damage and drain to lethal 53% |
| Oozes | 990 | Aeve, Progenitor Ooze | 8% | 76% | damage and drain to lethal 74%, commander damage to lethal 2% |
| Fungi | 918 | The Mycotyrant | 93% | 98% | commander damage to lethal 98% |
| Robots | 897 | Dr. Eggman | 1% | 52% | damage and drain to lethal 52% |
| Golems | 863 | Brenard, Ginger Sculptor | 14% | 77% | damage and drain to lethal 76% |
| Samurai | 766 | Isshin, Two Heavens as One | 22% | 90% | damage and drain to lethal 57%, commander damage to lethal 32% |
| Giants | 738 | Aegar, the Freezing Flame | 4% | 63% | damage and drain to lethal 58%, commander damage to lethal 6% |
| Bats | 691 | Zoraline, Cosmos Caller | 2% | 63% | damage and drain to lethal 63% |
| Tyranids | 631 | Magus Lucea Kane | 0% | 86% | commander damage to lethal 68%, damage and drain to lethal 18% |
| Wurms | 628 | Baru, Wurmspeaker | 29% | 94% | damage and drain to lethal 94% |
| Apes | 627 | Kibo, Uktabi Prince | 0% | 40% | damage and drain to lethal 28%, commander damage to lethal 12% |
| Lizards | 616 | Gev, Scaled Scorch | 4% | 78% | damage and drain to lethal 74%, commander damage to lethal 4% |
| Turtles | 596 | Leonardo, the Balance // Michelangelo, the Heart | 8% | 70% | damage and drain to lethal 48%, commander damage to lethal 21% |
| Mice | 579 | Mabel, Heir to Cragflame | 14% | 89% | commander damage to lethal 51%, damage and drain to lethal 38% |
| Devils | 513 | Raphael, Fiendish Savior | 13% | 93% | damage and drain to lethal 92% |
| Raccoons | 505 | Muerra, Trash Tactician | 3% | 56% | damage and drain to lethal 56% |
| Skeletons | 504 | Xu-Ifit, Osteoharmonist | 31% | 72% | damage and drain to lethal 72% |
| Time Lords | 500 | The Tenth Doctor // Rose Tyler | 0% | 13% | damage and drain to lethal 13% |
| Monkeys | 482 | Kibo, Uktabi Prince | 0% | 41% | damage and drain to lethal 30%, commander damage to lethal 11% |
| Monks | 451 | The Archimandrite | 0% | 16% | damage and drain to lethal 16% |
| Scarecrows | 438 | Reaper King | 0% | 14% | damage and drain to lethal 14% |
| Necrons | 420 | Imotekh the Stormlord | 0% | 47% | damage and drain to lethal 44%, commander damage to lethal 3% |
| Plants | 411 | Kirri, Talented Sprout | 10% | 58% | damage and drain to lethal 55%, commander damage to lethal 3% |
| Druids | 394 | Seton, Krosan Protector | 2% | 58% | damage and drain to lethal 56%, Helix Pinnacle + Marwyn, the Nurturer + Staff of Domination (wins next upkeep) 2% |
| Crabs | 390 | Homer, the Hermit | 0% | 16% | damage and drain to lethal 16% |
| Borg | 386 | Urza, Chief Artificer | 8% | 84% | damage and drain to lethal 79%, commander damage to lethal 4% |
| Minotaurs | 375 | Sethron, Hurloon General | 5% | 72% | damage and drain to lethal 67%, commander damage to lethal 5% |
| Illusions | 373 | Minn, Wily Illusionist | 8% | 38% | damage and drain to lethal 20%, commander damage to lethal 17% |
| Advisors | 361 | Bruvac the Grandiloquent | 53% | 93% | mill to lethal 50%, combo: Fraying Sanity + Traumatize (milled the library with combo: Traumatize) 16% |
| Horses | 355 | Thurid, Mare of Destiny | 1% | 42% | damage and drain to lethal 41%, commander damage to lethal 1% |
| Nightmares | 343 | Umbris, Fear Manifest | 0% | 16% | damage and drain to lethal 16% |
| Unicorns | 301 | Thurid, Mare of Destiny | 2% | 48% | damage and drain to lethal 48% |
| Kithkin | 280 | Brigid, Clachan's Heart | 11% | 84% | damage and drain to lethal 82%, commander damage to lethal 2% |
| Phoenixes | 272 | Syrix, Carrier of the Flame | 0% | 58% | damage and drain to lethal 58% |
| Daleks | 256 | Davros, Dalek Creator | 25% | 96% | damage and drain to lethal 96% |
| Archers | 248 | Ohabi Caleria | 0% | 10% | damage and drain to lethal 8%, commander damage to lethal 3% |
| Praetors | 244 | Omnath, Locus of All | 10% | 78% | damage and drain to lethal 51%, combo: Vraska, Betrayal's Sting + Vorinclex, Monstrous Raider 20% |
| Avatars | 237 | Avatar Aang | 5% | 77% | damage and drain to lethal 74%, commander damage to lethal 3% |
| Detectives | 227 | Morska, Undersea Sleuth | 12% | 42% | damage and drain to lethal 34%, combo: Officious Interrogation + Mechanized Production 7% |
| Rebels | 195 | Lin Sivvi, Defiant Hero | 1% | 20% | damage and drain to lethal 17%, commander damage to lethal 3% |
| Gorgons | 184 | Aphelia, Viper Whisperer | 20% | 88% | damage and drain to lethal 58%, combo: Wound Reflection 25% |
| Drakes | 174 | Alandra, Sky Dreamer | 2% | 22% | commander damage to lethal 14%, damage and drain to lethal 8% |
| Gnomes | 167 | Anim Pakal, Thousandth Moon | 65% | 97% | damage and drain to lethal 95%, commander damage to lethal 2% |
| Astartes | 156 | Marneus Calgar | 13% | 87% | damage and drain to lethal 59%, commander damage to lethal 28% |
| Whales | 148 | Cazur, Ruthless Stalker // Ukkima, Stalking Shadow | 8% | 65% | damage and drain to lethal 46%, commander damage to lethal 19% |
| Moonfolk | 129 | Patron of the Moon | 0% | 6% | damage and drain to lethal 4%, commander damage to lethal 2% |
| Shamans | 129 | Sachi, Daughter of Seshiro | 10% | 31% | damage and drain to lethal 28%, poison to lethal 3% |
| Pegasi | 126 | Thurid, Mare of Destiny | 1% | 39% | damage and drain to lethal 39% |
| Satyrs | 120 | Gallia of the Endless Dance | 3% | 82% | damage and drain to lethal 70%, commander damage to lethal 11% |
| Foxes | 119 | Mr. Foxglove | 0% | 44% | damage and drain to lethal 35%, commander damage to lethal 10% |
| Goats | 111 | Killian, Decisive Mentor | 2% | 48% | commander damage to lethal 29%, damage and drain to lethal 19% |
| Mercenaries | 111 | Laughing Jasper Flint | 0% | 82% | damage and drain to lethal 67%, commander damage to lethal 15% |
| Griffins | 106 | Zeriam, Golden Wind | 13% | 93% | damage and drain to lethal 91%, commander damage to lethal 2% |
| Sharks | 94 | Captain Howler, Sea Scourge | 17% | 84% | damage and drain to lethal 45%, commander damage to lethal 40% |
| Atogs | 92 | Atogatog | 4% | 36% | commander damage to lethal 15%, damage and drain to lethal 13% |
| Elders | 82 | Morophon, the Boundless | 5% | 86% | damage and drain to lethal 82%, commander damage to lethal 5% |
| Berserkers | 80 | Lovisa Coldeyes | 8% | 76% | damage and drain to lethal 72%, commander damage to lethal 4% |
| Klingons | 76 | Zurgo Stormrender | 24% | 88% | damage and drain to lethal 80%, commander damage to lethal 7% |
| Elephants | 73 | Hamza, Guardian of Arashin | 9% | 81% | damage and drain to lethal 64%, commander damage to lethal 16% |
| Barbarians | 66 | Lovisa Coldeyes | 8% | 75% | damage and drain to lethal 69%, commander damage to lethal 6% |
| Officers | 54 | Inspirit, Flagship Vessel | 9% | 47% | damage and drain to lethal 47% |
| Specters | 51 | Crosis, the Purger | 0% | 33% | commander damage to lethal 21%, damage and drain to lethal 12% |
| Kor | 47 | Akiri, Line-Slinger // Ardenn, Intrepid Archaeologist | 2% | 73% | commander damage to lethal 56%, damage and drain to lethal 17% |
| Fractals | 46 | Primo, the Unbounded | 0% | 20% | damage and drain to lethal 14%, commander damage to lethal 7% |
| Bards | 44 | The Wandering Minstrel | 2% | 95% | damage and drain to lethal 95% |
| Nobles | 44 | Baylen, the Haymaker | 15% | 95% | damage and drain to lethal 90%, commander damage to lethal 4% |
| Symbiotes | 42 | Eddie Brock | 6% | 83% | damage and drain to lethal 46%, commander damage to lethal 28% |
| Ogres | 34 | Kazuul, Tyrant of the Cliffs | 1% | 72% | commander damage to lethal 36%, damage and drain to lethal 36% |
| Hippos | 32 | Phelddagrif | 0% | 35% | damage and drain to lethal 25%, commander damage to lethal 10% |
| Toys | 29 | Arabella, Abandoned Doll | 27% | 98% | damage and drain to lethal 98% |
| Minions | 25 | Balthor the Defiled | 0% | 42% | damage and drain to lethal 42% |
| Kavu | 23 | Jared Carthalion | 0% | 66% | damage and drain to lethal 66% |
| Shades | 15 | Ihsan's Shade | 0% | 12% | damage and drain to lethal 7%, commander damage to lethal 5% |
| Crocodiles | 9 | Cazur, Ruthless Stalker // Ukkima, Stalking Shadow | 0% | 65% | damage and drain to lethal 58%, commander damage to lethal 7% |
| Incarnations | 3 | Morophon, the Boundless | 0% | 70% | damage and drain to lethal 65%, commander damage to lethal 6% |

## Deckbuilding or format restriction

**What the simulator plays:** Not a way to win: the deck is played like any other and wins by its cards.

| Strategy | Decks | Benchmark commander | By turn 8 | By turn 12 | Main wins |
|---|---:|---|---:|---:|---|
| Kaheera Companion | 5,294 | Arahbo, Roar of the World | 24% | 96% | damage and drain to lethal 69%, commander damage to lethal 18% |
| Lurrus Companion | 4,726 | Amalia Benavides Aguirre | 2% | 45% | damage and drain to lethal 45% |
| Keruga Companion | 3,654 | Imoti, Celebrant of Bounty | 0% | 59% | damage and drain to lethal 59% |
| Umori Companion | 3,321 | Henzie "Toolbox" Torre | 4% | 90% | damage and drain to lethal 90% |
| Obosh Companion | 2,426 | Thanos, the Mad Titan | 7% | 68% | damage and drain to lethal 34%, commander damage to lethal 33% |
| Jegantha Companion | 2,125 | Jenson Carthalion, Druid Exile | 5% | 66% | damage and drain to lethal 66% |
| Rock | 1,993 | Roxanne, Starfall Savant | 10% | 57% | damage and drain to lethal 47%, commander damage to lethal 11% |
| Gyruda Companion | 1,728 | Be'lakor, the Dark Master | 1% | 77% | damage and drain to lethal 59%, commander damage to lethal 18% |
| Yorion Companion | 1,127 | Whtz, the Bibliophile | 2% | 15% | damage and drain to lethal 9%, commander damage to lethal 6% |
| Zirda Companion | 660 | Tazri, Stalwart Survivor | 4% | 74% | damage and drain to lethal 70%, combo: Hateflayer + Agatha of the Vile Cauldron 2% |
| Creatureless | 637 | Codie, Vociferous Codex | 1% | 23% | damage and drain to lethal 23% |
| Old School | 507 | Garth One-Eye | 0% | 20% | commander damage to lethal 13%, damage and drain to lethal 7% |
| Custom Cards | 48 | Glarb, Calamity's Augur | 2% | 66% | damage and drain to lethal 63%, commander damage to lethal 3% |
| Premodern | 25 | Márton Stromgald | 0% | 14% | damage and drain to lethal 12%, commander damage to lethal 1% |
| Planechase | 16 | Muldrotha, the Gravetide | 18% | 72% | damage and drain to lethal 30%, combo: Hermit Druid + Thassa's Oracle 24% |
| Value Vintage | 12 | Hokori, Dust Drinker | 0% | 0% | – |
| European Highlander | 6 | Sun Quan, Lord of Wu | 0% | 13% | damage and drain to lethal 12% |
