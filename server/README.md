# Private Order & Chaos Online 4.2.5 server

Local server for the Android client 4.2.5a running on the PC launcher (`..`).
Based on the 1.3 server (reference copy in `legacy13/`, the original has not been touched).

## Starting it

The launcher starts it by itself (if there is no `gamedata/hosts.txt`) and stops it with the game.
By hand: `python3 server.py` (only Python 3's standard library is needed).

It listens on 127.0.0.1: HTTPS 8443, HTTP 8080 and 20001, lobby 9002, game server 9001. Root is not needed.
At the first start it creates the TLS certificate in `certs/` (`certgen.py`); accounts, tokens and logs are in
`data/` and `logs/` (outside git).

To let other PCs in: `server/listen.txt` with the address to accept from (e.g. the VPN one; `0.0.0.0` = all);
the server can still be reached from 127.0.0.1 too. The game server only accepts the token obtained with the password.

For a server on another PC: in the launcher copy `hosts.txt.example` to `gamedata/hosts.txt`
and put the server's address in it (it sends every `*.gameloft.com` there and remaps 80/443 to 8080/8443).

The other way round, with the server always on somewhere: `../docs/HOSTING.md`.

`data/` is kept in memory and written once a second (`savefile.py`), with a copy a day in `backups/`. Do not edit
its files while the server runs. A server open to others writes a short log (`OAC_LOG=full` for every packet).

## What is there (December 2026)

| File | Contents |
|---|---|
| `web.py` | HTTP/HTTPS server, log of every request in `logs/` |
| `services.py` | Gaia services: eve (config/datacenters), pandora (locate), janus (authorize), config, storage |
| `gllive.py` | old XPlayer (ServerConfig.php, GenericXPlayer_v1.php, iphone_subscription_player.php), as in 1.3 |
| `glblob.py` | encoding of XPlayer's `b=` parameters |
| `accounts.py` | local accounts (from 1.3), created at the first login |
| `savefile.py` | the files in `data/`: in memory, written together a moment after a change, daily copies |
| `guard.py` | limits for a server open to everybody: connections and new accounts per address, wrong passwords, packets, chat |
| `news.py` | the Server News and Update Notes pages over the title screen: what changed, in the players' words. A commit that changes something they can notice adds its line here; `tools/check_news.py` tries them |
| `visits.py` | the players page, `https://ADDRESS:8443/players`, for who runs the server: who is playing, where and since when, and the last 200 visits (5000 in `data/visits.json`). Behind a password, chosen with a link that is in the log. `python3 tools/check_visits.py` tries it without the game's tables |
| `tools/admin.py` | accounts: list, new password, ban (with the server stopped) |
| `tools/export_tables.py` | takes the game tables out of the OBB, for a server without the game |
| `deploy/` | installer and systemd service for a machine that is always on (`../package-server.sh`) |
| `deploy/allow-updates.sh` | run once with sudo: from then on `deploy/remote-update.sh` updates the server without the password (`--remove` takes it back); only code run as the user `oac` can be changed that way |
| `certgen.py` | self-signed TLS certificate generated at the first start |
| `lobby.py` | GLXFaceBookLobby lobby (TCP 9002, same as 1.3): login, room list, joining a room |
| `world.py` | creatures and NPCs of the world from the client's tables (creature_spawns, creature_proto, creature_appearance) |
| `gs.py` | game server (plain TCP 9001): login, list, name check, character creation and entering the world |
| `characters.py` | characters saved in `data/characters.json` (per account); Delete on the character list removes one for good, and its number is never used again |
| `combat.py` | combat: automatic attack (with the weapon in the hands up to 4 m, with the ranged one from there to 25 m, for every class; only the Auto Attack ability or an attack ability starts it, selecting a target does not), abilities with their cast time (moving interrupts it) and cooldown, monsters that fight back (with the pack they belong to), death, revival, regeneration |
| `chase.py` | monsters notice a hero who comes near (about 8 m, more or less with the level), run after it and, beyond 40 m from their place (bosses 60), go back with full life: distances and speed are ours |
| `life.py` | what goes on around the heroes: monsters take a few steps within a metre of their place, the characters of the towns fight the monsters that come near or are after a hero (the hero that hit them keeps experience and loot) and are back 25 s after they fall; only for the creatures somebody has on screen |
| `falls.py` | damage from falling: from 7 m on, a quarter of the life at 14 m, death at 35 (our estimate); who dies from it can only revive at the cemetery |
| `instances.py`, `gates.py` | a dungeon of its own for each team, where who is killed stays dead until the run ends: 5 minutes after the last hero is out, or with another dungeon mode or a reset. Who leaves the team or the game inside is taken out, and who comes back finds the same run. `python3 tools/check_instances.py` tries it without the game's tables; the door before Cosmo in Knahswahs Prison, shut until the Executioner and Ariel are dead |
| `starter.py` | new heroes: start in front of the first quest of their race, clothes and weapon of their class (unused level 1 items of the client: our choice). A Flame Knight needs another hero of level 70 on the account and starts at level 65 in the Boot Camp of Flare Island (wiki), with the Squire armour and the Knight Halberd: the only gear of the tables for that class alone that nobody gives |
| `castfx.py` | what is seen of a cast: gesture, effects, projectiles and bar (visual id and speed from the tables), for hero, bosses and professions |
| `classfx.py` | the skills and talents of the five classes, played from the client's own tables (spell_new, spell_effect): damage from weapon, attributes and spell power, healing, control, areas and traps, shields, channels, stealth, conditions, stacks, effects that answer to a hit, what a talent changes or puts in the place of a skill. The hero has the ranks of its level and the skills of its mastery. `python3 tools/check_skills.py [talents] [warrior\|mage\|ranger\|monk\|knight] [ids]` casts them all in a simulated fight and shows what each does next to the game's text. Ours, because the client does not say it: chill slows by 30%, a monster that loses 1% of its armor takes 0.25% more physical damage, Charge stops 2 m from the target |
| `skilltext.py` | the numbers of the skills whose text promises something else than their row in spell_effect: there the text wins. `python3 tools/check_ranks.py` checks ranks by book of the skills given by talents (the other skills have the rank of their level), bar and cooldowns |
| `auras.py` | effects over time of the abilities, with their icons: damage and healing over time, stun, shield |
| `items.py`, `loot.py` | bag (items, stacks, sorting), monster loot and money |
| `creaturedb.py`, `creature_loot.txt` | the 1634 monsters of the oac-global.com database: coins (min-max; those of the game's own table come first), damage of a hit, items they drop (the chance is ours, by quality: grey 12%, white 8%, green 3%, blue 1%, purple 0.3%, costumes 0.2%) and items given on the kill (into the bag); monsters that are not in it use the earlier rules |
| `bossloot.py` | the loot of the bosses that the database lacks (Legend mode, the later dungeons, the World Bosses), by item name, from haradon-world.com / oac-head.com: always at least one piece to wear (our estimate). In Legend mode the crafting materials are one list for all the bosses of a level, and not what each page says |
| `worldboss.py` | Mangler, Abyssal Lord and Rammer on Polynia Island: they come back after the time in the game's table (from 10 minutes to 2, 4 and 6 hours), with a warning in chat 10 and 5 minutes before. Rare monsters and the other bosses of the open world take the table's time too (1 to 4 hours, some a day: `world.respawn_s`); the others 20 s, less than the table's 3 minutes |
| `gems.py` | gems and Manaprisms: opening the gem slots of the equipment, embedding, removing and combining gems at the Gem House (Greenmont, Polynia Island); embedding a Core and an Auxiliary Manaprism (level 10), combining five at Rita P. Stone in Greenmont after her quest "Manaprism Protector". They count in the attributes and stay with the item. Slots, colours, prices, chances and the runes that raise them are the game's own; our guess: gems that fail to combine leave 1 of the 3. Not done: the Manaprism Protectors |
| `equipment.py` | equipment: Equip from the tooltip, dragging, the hero's look; the bonuses of the item sets and the "Gear Mastery" effects of the worn items |
| `defence.py` | resistances to the six schools (gear, buffs, scrolls; the monsters' own too; shown on the Defense page of Attributes), damage given back to who hits in melee, attack and spell power against a kind of creature (beasts, demons, undead...), defence level. The points are the game's own; our estimates, because no source has the formula: resistance / (5 x the attacker's level) x 75% of the magic damage, at most 75%; 0.1% less chance to be hit per defence level |
| `gearfx.py` | the effects of sets and gear that are more than numbers: the abilities they give while worn (Spells window, third tab, with their own cooldown), those that need a stunned, slowed or silenced hero, freeing from controls, immunity, invisibility, ending a cooldown, healing when a shield falls, haste and damage that grow with the life lost, lower armor, resistance or healing of the target, footprints, and the Royal Crown's "Party Time!" (everybody within 12 m dances, waves or blows a kiss for 10 s). The bonuses of sets for a single skill go through `classfx.py` and `talents.aims`; those whose table still points at an older version of the skill work on the skill named in their text (`talents.NAMED`). Not to be had: the bonuses for skills that the game no longer has (Shock Wave, Fire Barrage, Frost Blast, Elemental Finishing, Ice Meteor, Deadly Haste, Energy Field, Cutthroat, Escape). Our estimates: which of the three parts of the party comes is chance; a monster without its armor takes 25% more physical damage; while the hero is invisible monsters stand still and rivals lose their target |
| `usable.py` | usable items: life and mana potions, food and drinks (healing over time, interrupted by moving or fighting), scrolls and blessings (attribute buffs, kept between logins), gift bags and Energy Packets, synthesis books (materials → item), teleport scrolls (cast bar, cancelled by moving), currencies; class 12 items (e.g. Teleport: Greenmont (Permanent)) are not used up |
| `itemfx.py` | every other usable item: riding skills of all the races, mounts and pets for some days, kites, gifts for a friend, fireworks and balls, change wands, damage and control items, bandages, War-Free Brand, profession points, level books, the services called by the hero (mailbox, chest, merchant, dummy), quest items. Items of closed places and past events say so and stay in the bag. What the original ran as a script of its own is rebuilt from the texts (the guesses are listed at the top of the file) |
| `packages.py` | packages and boxes whose contents are written in their description (arena, League, Honor packages, trap kits, Mystery Bag...); the contents of the others were only on the original server: they stay in the bag |
| `merchants.py` | merchants: goods list, buy, sell. Rune shop (SHOP button and Ubiquitous Nick): it was a web page that no longer exists; it now uses the merchant window with the old shop's price list left in the tables (NPC 2612: tabs New, Cons., Mount, Other), rune prices from `items` column 103. The launcher answers `openWebShop` with an empty C->S 0x32d, the server sends list 0x32a with currency 5. Buyback Merchant: the last 12 items sold, as they were, for what they were sold for (the price this client shows) |
| `lottery.py` | the three lotteries (LOTTO button): bronze/silver/gold chests (levels 5/35/55), wheel of fortune (level 55), gems (level 70). Gems and weights from `gemlotto_common`/`gemlotto_rare`; the wheel's rules, prizes and prices from the wiki. Estimated: the full prize lists, chances and prices of the chests (5/15/30 runes), price of a gem (10), chances of the wheel. With a full bag the prizes arrive by mail |
| `revive.py` | prices and payment of "Revive here" in the death window: 10 runes or 30 Hero Emblems in dungeons (wiki), 5 or 15 outside (estimated) |
| `teleport.py` | teleport, revival at the nearest graveyard, Options > Help > Break Away for who is stuck (to the nearest cemetery; not in combat and every 10 minutes: wiki), travel map and teleporter dialogs |
| `chat.py` | chat between connected players, team included (arrow at the bottom centre) |
| `report.py` | Options > Gameloft Connect > Report to GM: what the players write, a line each in `data/reports.txt` with name, level, map, position and time |
| `players.py` | players see each other (within 40 m, same map): look, movement, hits, abilities, life, buffs, mounts, pets; a player's packets are copied to whoever sees them, without the private fields (money, experience). Monsters are the same for everyone: a monster fights one player at a time and, if that one dies or runs away, moves on to another who has hit it; the loot goes to whoever lands the last hit or to their group |
| `group.py` | teams of up to 4 players: invitation (from the player's menu or by name), leader, kick, leaving, teammates' life and position every 2 s. Whoever is within 60 m of the killed monster gets experience (60% each for two, 45% for three, 37.5% for four: our numbers, the original rule is not known), quest objectives, emblems. A player who disconnects finds the team again; if the server restarts the teams are dissolved |
| `friends.py` | friends and ignored players (saved in the character), who is connected and where; an ignored player can neither write nor invite |
| `trade.py` | trades between nearby players: request, items (6) and coins, confirmation by both; items bound to the character cannot be traded |
| `guild.py` | guilds (`data/guilds.json`): creation with the Guild Stone, invitations, ranks and titles, kick, handing over the lead, message, notes, announcements, chat, donations, vitality and level. Level costs, maximum level (10) and vitality earned are our numbers: the originals are not known. |
| `guildspells.py` | the eight guild spells: unlocking, upgrade, activation for 3 hours for all the members, and what they do. Costs and upgrade times are our numbers |
| `guildrivals.py` | guild mailbox (10 letters a day) and diplomacy: allied guilds, and war for 7 days with a Rival Guild, whose members can be fought everywhere except in Greenmont; Battle Board |
| `auction.py` | auction house (`data/auctions.json`) at the auctioneers: sale for 12, 24 or 48 hours with a starting bid and a fixed price, search with filters and sorting, bids, immediate purchase, cancelling; items and coins arrive by mail. Whether the original charged fees is not known: none are charged |
| `pvp.py` | fights between players: armor, resilience, shields, stuns and slows that get shorter |
| `arena.py` | arena 2v2 and 4v4 (LEAGUE button): queue, invitation, gates, countdown, result, rating, Honor Points (`data/arena.json`); level 75. Tests: `OAC_ARENA_SIDE=1` starts one against one, `OAC_ARENA_LEVEL=n` changes the level needed |
| `league.py` | League window: tiers and divisions, seasons of 21 days with a reward by mail, leaderboards (arena 2v2, 4v4 and battlefield) |
| `battlefield.py` | Battlefield (League > Battlefield), capture the flag up to 4 against 4 in The Lost City, from 2 players on (`tools/admin.py battlefield 2\|4\|6\|8` changes the fewest): queue, invitation, flag, switches and bridges, three points or 15 minutes, revival, result, rating and Honor Points; level 75. What is original and what is our estimate is told at the top of the file. Tests: `OAC_BATTLEFIELD_SIDE=1` is one against one at once, `OAC_BATTLEFIELD_LEVEL=n` changes the level needed |
| `tournament.py` | Weekly Tournament on the boards in Greenmont (`data/tournament.json`): arena kills or Legend dungeons, a week each, rewards by mail; the guilds' leaderboard, by Honor Points |
| `daily.py` | DAILY button (`data/daily.json`, per account): the 30-day Daily Bonus with the game's own three sets of prizes, from level 3, and the Daily Activity with its points and rewards; a new day starts at 3:00 GMT, as in the original. Not here: the Royal bonuses and the activities whose feature is missing (Dungeon Finder, combining gems and Manaprisms, feeding a Protector), so at most 125 of the 150 points |
| `events.py` | EVENTS button, the Event Book (`data/events.json`): four events at a time (PvP, PvE, two Solo) that come at random and last 1 to 3 days, prizes for three scores and for the first 50 of the leaderboard, by mail. Events, texts and rules are the original ones; how many at a time, durations, scores and prizes are our numbers |
| `arcade.py` | ARCADE button, Nick's Arcade (`data/arcade.json`): bets of one Hero Emblem or one rune, prizes for the 1st, 10th, 50th, 100th and 200th bet that together give back all that was bet; open on Saturdays (3:00 to 3:00 GMT), `tools/admin.py arcade open\|closed\|weekly` changes it. What is original and what is our estimate is told at the top of the file |
| `power.py` | rage, mana, energy: ability cost and regeneration. Mana comes back as in the original, in a fight and out of it: every 8 s 0.9404 x Wisdom + 0.00221 x Wisdom² (Order & Chaos wiki) + 59 at level 70 (our estimate: in proportion at the other levels), plus gear and buffs ; the Flame Knight's second resource, Power (0 to 100), rises and falls with its skills; Morale rests at 20 out of a fight |
| `objects.py` | objects on the ground (bank, mailboxes, ores, holiday decorations in their season). What a tap does on those of the quests is a spell of theirs ("Gather Normal"...), which the hero must know (`skills.py`): the cast bar comes first |
| `exhaustion.py` | exhaustion: every boss of a Legend dungeon adds some, at 100 the Legend dungeons are closed until 3:00 GMT; Energy Tablets take it away. Rules and the points of three dungeons are the original ones (wiki); the other dungeons are worth 40 in all, our estimate. `tools/admin.py exhaustion off` (or `on`) switches it off, also while people play |
| `achievements.py` | achievements (Character > Achievements) and the titles they give: objectives, points, prizes and titles are the original ones (table `achievement`); gold at once, items by mail. A hero made before this gets at the first login what its save shows. Not to be had: those of what the server lacks (Royal levels, some festivals...) |
| `dungeon.py` | dungeon modes (Team > Dungeon): Normal/Legend, legendary monsters in dungeons, legendary Swamp Eye; a dungeon is finished when all its bosses fell |
| `mail.py` | mail: mailboxes (type 8 objects), reading, sending and replying, attachments and money, deleting; letters in data/mail.json for 30 days |
| `mounts.py` | mounts: every hero is born with the riding permit of its race, the permits of the other races open their riding skills (I-IV) and mounts; "Bond" items that teach them, Use in the Mount tab to get on/off (+speed); you get on after the original cast (2-3 s, moving cancels it); any cast bar and any teleport get you off, for the others too |
| `pets.py` | pets: the item teaches them (valid for the whole account), Pets tab → Use summons or dismisses them, one at a time, they follow the hero; the bonuses come from the "(trigger)" spells of the tables. Very rare drops from creatures of the same species (wolves, bears, lizards, turtles, boars, fishmen, demons) and from bosses in Legend mode; wild pets that can be caught with traps. Our estimates: drop chances (1 in 1000 / 1 in 2000, bosses 1 in 50, growing up to 3 times with kills) and speed of the wild ones. Every bonus of the tables works, also for the group members within its radius (15 to 300 m); the values are the ones of the spell texts. For the hit bonuses the hero's hits and attack spells now miss 5% of the time (wiki, Attributes), 0.1% less for each hit level of gear, buffs and pets; spell haste shortens the casting times |
| `wildmounts.py` | wild mounts ("Trappable Mount"): one per map, rare variants announced in chat with the names of the place and of its region on the map, they walk along their round; the "Capture Trap" catches them and puts the Bond in the bag; if it fails the mount runs away |
| `bosses.py`, `bossskills.py` | bosses: phases at life thresholds (helpers, rage), abilities with a cast bar to dodge, poisons, stunning the hero (no attacks or abilities for a few seconds), silence, slowing, shields and healing (to interrupt), shouts in chat; about 50 bosses use the abilities that the wiki gives them, with the spells of the game (cooldowns and damage are ours) |
| `lostbosses.py` | bosses that a script of the original server called in and that are not in the client's spawn table (Cosmo, the three of Relic's Key, Crethiyum and Zargis, Wethvive, Ilystin and Mechanical Origin, the last four of Rebirth of Faith, Skale, Golden Goliath, Yilhdaan, Paullus Stone, the seven of the Seven Pagoda, Wu Kong): who they are and their loot are original, where they stand comes from the maps, teleports and marks of the client and is partly an estimate (told there one by one). In Rebirth of Faith they come one at a time. All of them can be reached on foot from the entrance: the passages between the rooms of the Treasure Cave and the way from Healique to the second part of Eidolon's Horizon (there the place is our estimate) are in `teleport.py` |
| `crafting.py` | professions (Garment, Leather, Foundry): handbooks that teach profession and recipes, "Produce" with materials and cast bar, points and rank on the profession's page |
| `currency.py` | Runes (the diamond, account balance in `data/accounts.json`, field `runes`): in the bag from `getconsumedinfo`, in the shop C->S 0x26 -> S->C 0x23; Hero Emblems (field 80): 2 per quest, 5% per monster; they pay for the last steps of the bag |
| `store.py` | shop, "Rune Stones" tab: closed. The server describes no pack (`asset`, `game_object`: the client shows none), refuses every purchase request (`crm_iap`) and the portal (`game_portal`) confirms none, so no client can get runes this way. Runes are still spent as before |
| `racial.py` | race masteries, all from level 1: the active skill of each race (Traveler's Campfire, Nocturne of the Forest, Edification of the Clan, Sight of Pretender, Harvest of the Mendel Tree: 10 minutes of cooldown, not in a fight) and its passive ones. Our estimate: under Sight of Pretender monsters notice the hero at half the distance |
| `stats.py` | character attributes (Order & Chaos wiki): starting values by class and race and growth per level, life = base + 10 x Stamina, mana = base + 15 x Wisdom, attack power (2 per Strength; ranger 1 per Strength + 1 per Agility), critical and dodge from Agility, criticals at 200%; magic: Wisdom does not raise spell power (only mana, regeneration and 0.0162% magic critical, at 150%), 2 healing points per Wisdom for monks; Attributes tab. The gear's block level (0.1% each, only with a shield), block value and mana and health regeneration (every 8 s) count; a block takes the shield's own value, the gear's and 0.5 x Strength off an automatic attack. Our estimate: 5% base chance to block. Defence level, resistances, reflected damage and power against kinds of creatures: `defence.py` |
| experience and death (`combat.py`) | the wiki's experience table (maximum level 75; 70..74 estimated: no source reports them), a monster gives 50 + 5 x the hero's level, double if elite (wiki values), those 6 or more levels below (grey) nothing, life fills up at every level; dying from level 11 on costs 5/15/30/50/80 silver as on the wiki |
| `storage.py` | the storage boxes of the villages (24 cells) and buying cells for them and for the bag ("+6 slots" cell), also for the bags and boxes of gems and Manaprisms |
| `talents.py` | 4.2.5 talents: Mastery (e.g. Bloodseeker / Guard) and one talent per tier from level 15; effects: the talents' active abilities are learnt and cast, the passive ones change life, attack, armour, critical, healing received; timed buffs (e.g. Battle Cry +5% attack) count while the aura lasts; talents that modify other abilities change duration, cost, damage and absorption (e.g. Invincible: Blood Rain lasts twice as long); talents with a chance (`procs.py`) trigger on a normal attack, a hit taken or an ability cast (e.g. Tempest's Fury, Bolstering Charge), with their conditions on life and internal cooldown (e.g. Indomitability below 31% life, once every 2 minutes) and those on an effect already active (e.g. Entrancing Void with Bottomless Void) or on the hero being stunned (Rock Mass); abilities that need a worn item (e.g. Bottomless Void: a shield) and passives that need one count only with that item |
| `quests.py`, `skills.py` | quests (the daily ones can be done again every day from 3:00 GMT, the repeatable ones at any time); abilities and spell bar (saved). Besides killing and collecting: talking to somebody, reaching a place, using what came with the quest (it stays in the bag), working on ground objects, letters and notices that start a quest, friendly characters that accept a fight, enemies that come only for the quest. The original scripts are lost: what each of these objectives wants is read from its text. In a team, what one gathers from the ground or takes from a monster for a quest counts for the others near it who need it too (60 m, like the kills). Simplified: escorts (who is taken along cannot be hurt), the rituals of the living weapons, blessings and gifts (done by being there) |
| `questdata.py` | what the tables of the quests leave out, filled in by hand from their texts: who gives or closes some, a few characters and objects, who leaves some items, the quests that cannot be done and why |
| `tools/give_mount.py` | with `deploy/mount.sh`: gives a mount to one hero of the installed server, after a try on a copy and with a backup |
| `tools/check_quests.py` | goes through all the 1707 quests without a client and lists the ones that cannot be done, with the reason; `--how` says what the server asks for in each objective that is not a kill or an item |
| `tables.py` | game tables read from the player's OBB (`gamedata/*.obb`, or `$OAC_OBB`) |
| `legacy13/` | the 1.3 server (reference for the lobby and the game protocol) |
| `tools/run_test.sh` | automatic test of server + client (MEM=1800M to put a cap on RAM) |

Today the client gets through: Terms of use → login → character selection → **game world**: you
fight, collect loot, wear equipment, use potions, buy from and sell to merchants
(Barbara in the village), die and come back to life on the spot or at the graveyard.

Not yet: Dungeon Finder (second page of the Event Book), fireworks, transformation wands,
kites (the items stay in the bag); the sitting animation while eating.
The village teleporters work: yellow balloon next to the NPC's portrait → "Yes".

### Login
On the login screen type a name and a password (the PC keyboard works in the fields) and press **Login**.
The game sends Janus `POST /authorize` with `username=gllive:<name>`, `password`, `grant_type=password`:
if the name does not exist the account is **created at the first login** (`data/accounts.json`, same format
and same `accounts.py` as 1.3; the 1.3 accounts were copied, so the same passwords are valid).
Wrong password = 401. Then `iphone_subscription_player.php?action=verifytoken` returns
uuid/id/osptoken/lobbytoken, and the game asks for `getconsumedinfo` and `getusercharacter`.

XPlayer `f=81` (GetUserInfo, requested after the login) gets 14 key|value pairs.

### Character creation
"+" slot → server choice ("Local") → the lobby sends the client to the game server → race (5),
sex, class (5), look, name → the server checks the name and saves the character, which appears
in the list with class, level and server. In the original game the fifth class (Flame Knight) needs
a level 70 character: here it is always available (`UNLOCK_ALL_CLASSES` in `gllive.py`).

Game server protocol (details in `gs.py`): frame `u16 length | u16 opcode | u16 counter | data`;
login 0x04→0x05, name check 0x5c→0x5d, creation 0x47→0x48, list 0x4b→0x4c,
PLAY 0x43→0x44 (character login) + 0x4d (load map), map loaded 0x4e→0x94 (hero data).
Options menu: Character List 0x45→0x46 (back to the character selection, then 0x4b again), Main Menu 0x06→0x07
(back to the account screen, the client closes the connection).

The hero enters the world (map 1), moves (0x223 movement, 0x224 stopped: the position is saved) and sees
creatures and NPCs within 40 m (0x94 with an id of type 0x40a).
For tests: `OAC_TAPS` also accepts `frame:x,y>x2,y2@duration` (drags and holds, e.g. the joystick
`5950:200,560>200,440@200`).

## Automatic test

```
OAC_TAPS="2300:250,597;2360:940,595;2700:1050,93" SHOT=300 tools/run_test.sh 125 /tmp/oac-test
```
Automatic login: add the taps `2900:625,218;3050:625,303;3200:660,432` and
`OAC_KEYS="2950:name;3100:password"` (text typed into the open field, then Enter).
`OAC_TEST_FIGHT=1`: 12 s after entering the world the hero goes to the nearest monster and fights it (damage, loot, experience in the log).
`OAC_TAPS` = taps `frame:x,y` (here: tick and Accept of the terms, closing the news).
Creation (new account, empty list): `4300:155,163` slot, `4600:646,224` server Local,
`5000:1063,675;5300:1063,675;5600:1063,675` Next ×3, `5850:640,117` name field with
`OAC_KEYS=...;5950:Name`, `6250:1048,670` final Next.
`SHOT=N` saves a frame every N in `gamedata/shot_*.rgba` (convert with `../tools/rgba2png.py`).
