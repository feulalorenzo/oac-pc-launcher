# Order & Chaos server – what is missing (updated 10 December 2026)

## Done and tested
Login, world, movement, combat, loot, bag, equipment, merchants, bank (buying space too), quests (rewards to choose from too), a single profession chosen with its quest, crafting, mounts and riding skill, potions, Drink, Reset Scroll, talents, chat with channels, mail.

## PRIORITY: solo play first (decided on 9 December 2026)
0. DONE and tested – missing class abilities (skills.py): books, ranks, bar.
0. DONE and tested – quest icons on the map: the quest ticked in the log shows a red X (talk to / single action) or a red circle (zone), the others a scroll; light blue arrow on the ground towards the objective. Also fixed the log, which showed a single quest after the login.
0. DONE and tested – the Drop button of the quest log (0x504 -> 0x511).
1. Tour of the maps DONE (10 December): all the zones (High Forest, Middle Land, Under World, West Land, the city, Caligula Skygarden) and all the dungeons (Knahswahs Jail, normal and legendary Swamp Eye, Eristar Temple, Sailen Lower City and Palace, Eidolon's Horizon) load with monsters, NPCs and objects. Under Realm and Eternal Frostlund do not exist in this client. The tour is repeated with tools/map_tour.sh.
   Still missing:
   a. DONE and tested (10 December) – boss mechanics (bosses.py): shouts from the client, real abilities by name and animation (heavy hit, explosion around the boss to dodge by moving away, hit on the ground to dodge by moving, bolt, poison), helpers at life thresholds, final rage; life and damage of the bosses reduced for solo play (world.py SOLO_BOSS_HP / SOLO_BOSS_DMG). Tested with the Executioner of Knahswahs. The other bosses use the same system but have not been tested one by one yet; normal monsters still fight as before. Also fixed the attack button (packet 0x200 ignored by the server).
   b. Groups of monsters: creature_spawns col. 34 = leader; the monsters of a group should attack together.
   c. DONE and tested (10 December) – legendary mode (dungeon.py): Team menu > Dungeon tab, Normal/Legend arrows and "Save settings" (it can be changed only outside dungeons, it stays saved). In Legend the dungeons use the legendary monsters (level 60-62, creature_spawns col. 35) and Swamp Eye leads to its legendary map. "Weekly progress" = legendary bosses killed this week (limit 20, reset on Monday); at the limit the legendary bosses give no loot. To do: "Reset All Dungeons" (server answer not known yet), the "Exhaustion" bar (stays 0/0), the "Challenge" modes (2-5) and the Dungeon Finder.
   d. To test: the passages on foot to Knahswahs, Eristar, Sailen and Eidolon (only Swamp Eye tested so far), the high level quests.
1e. DONE and tested (10 December) – wild mounts (wildmounts.py): only one per map (High Forest and Middle Land), chosen with the chances of the variants in the table (e.g. 35/35/30, 45/45/10); the special points (Glimmermoor Rangers' Stag, Buskin Howler Lion, ...) come up 5% of the time. They always walk, even without players near, on a round about their spawn point (the original paths are not in the client: the round is made up but always the same). The rare ones (10% variants and special ones) are announced in chat. Caught or killed: the next one after 5 minutes; if nobody takes it, it leaves after 30 minutes. Test command "wild [creature]".
1f. DONE and tested (10 December) – sorting button (small squares) of bag and Storage Box: merges the stacks and sorts (weapons, armour, consumables, the rest).
1g. DONE and tested (10 December) – Attributes tab of the Character window (stats.py): base strength, agility, stamina, wisdom by class and level (life and damage stay as before), life recovery, damage, critical, armour. The other pages of the tab (dots at the bottom) have not been checked yet.
1h. DONE and tested (11 December) – caught mount: it no longer goes to the bag. It slumps (0x106 life 0, then 0x204, then 0x305 glitter), stays there and only whoever caught it can collect it (click: the first one selects it, the second opens the loot if within 3 units, hero field +0x8858). Collected = it disappears and the next wild one arrives after 300 s; not collected within 5 minutes = it disappears. If the hero moves away or teleports, on reappearing it is still slumped and glittering (server.send_creature). The test command `catch` without a target uses the wild one of the map.
2. Items that cannot be used yet: teleport scrolls, synthesis books, Energy Packet, fireworks.
3. The glow of Energy Field.
4. Swapping items in the bag (packet 0x321).
5. The "Send Back" button of the mail.
6. Anything noticed while playing: write it down with a short description.

## LATER: multiplayer (to play with friends)
1. Seeing the other players in the world (movement, equipment, mounts, combat).
2. Server reachable from outside (a VPN like Tailscale or ZeroTier, a port opened on the router or a VPS), with accounts for the friends.
3. Groups (Team), guilds, whispers (to be tested), trades, duels/PvP, auction house.
