# Server privato Order & Chaos Online 4.2.5

Server locale per il client Android 4.2.5a che gira sul launcher PC (`..`).
Basato sul server della 1.3 (copia di riferimento in `legacy13/`, l'originale non è stato toccato).

## Avvio

Lo avvia il launcher da solo (se non c'è `gamedata/hosts.txt`) e lo chiude con il gioco.
A mano: `python3 server.py` (serve solo la libreria standard di Python 3).

Ascolta su 127.0.0.1: HTTPS 8443, HTTP 8080 e 20001, lobby 9002, game server 9001. Non serve essere root.
Al primo avvio crea il certificato TLS in `certs/` (`certgen.py`); account, token e log stanno in
`data/` e `logs/` (fuori da git).

Per farci entrare altri PC: `server/listen.txt` con l'indirizzo da cui accettare (es. quello della VPN; `0.0.0.0` = tutti);
il server resta raggiungibile anche da 127.0.0.1. Il game server accetta solo il token avuto con la password.

Per un server su un altro PC: nel launcher copia `hosts.txt.example` in `gamedata/hosts.txt`
e metti l'indirizzo del server (manda tutti i `*.gameloft.com` lì e rimappa 80/443 su 8080/8443).

## Cosa c'è (dicembre 2026)

| File | Contenuto |
|---|---|
| `web.py` | server HTTP/HTTPS, log di ogni richiesta in `logs/` |
| `services.py` | servizi Gaia: eve (config/datacenters), pandora (locate), janus (authorize), config, storage |
| `gllive.py` | vecchio XPlayer (ServerConfig.php, GenericXPlayer_v1.php, iphone_subscription_player.php), come nella 1.3 |
| `glblob.py` | codifica dei parametri `b=` di XPlayer |
| `accounts.py` | account locali (dalla 1.3), creati al primo login |
| `certgen.py` | certificato TLS autofirmato generato al primo avvio |
| `lobby.py` | lobby GLXFaceBookLobby (TCP 9002, uguale alla 1.3): login, lista stanze, ingresso nella stanza |
| `world.py` | creature e NPC del mondo dalle tabelle del client (creature_spawns, creature_proto, creature_appearance) |
| `gs.py` | game server (TCP 9001 in chiaro): login, lista, controllo nome, creazione dei personaggi e ingresso nel mondo |
| `characters.py` | personaggi salvati in `data/characters.json` (per account) |
| `combat.py` | combattimento: attacco automatico, abilità, mostri che contrattaccano, morte, rinascita, rigenerazione |
| `castfx.py` | ciò che si vede di un lancio: gesto, effetti, proiettili e barra (id visivo e velocità dalle tabelle), per eroe, boss e mestieri |
| `auras.py` | effetti nel tempo delle abilità con le icone: danno e cura nel tempo, stordimento, scudo |
| `items.py`, `loot.py` | borsa (oggetti, pile, riordino), bottino dei mostri e denaro |
| `creaturedb.py`, `creature_loot.txt` | i 1634 mostri del database oac-global.com: monete (min-max), danno di un colpo, oggetti che lasciano (la probabilità è nostra, per qualità: grigio 12%, bianco 8%, verde 3%, blu 1%, viola 0,3%, costumi 0,2%) e oggetti dati all'uccisione (nello zaino); i mostri che non ci sono usano le regole di prima |
| `equipment.py` | equipaggiamento: Equip dal suggerimento, trascinamento, aspetto dell'eroe |
| `usable.py` | oggetti usabili: pozioni di vita e mana, cibo e bevande (cura nel tempo, si interrompe muovendosi o combattendo), pergamene e benedizioni (buff agli attributi, salvati tra un login e l'altro), sacchetti regalo ed Energy Packet, libri di sintesi (materiali → oggetto), pergamene di teletrasporto (barra di lancio, muoversi la annulla), valute; gli oggetti di classe 12 (es. Teleport: Greenmont (Permanent)) non si consumano |
| `merchants.py` | mercanti: lista merci, compra, vendi. Negozio delle rune (pulsante SHOP e Ubiquitous Nick): era una pagina web spenta; ora usa la finestra dei mercanti con il listino del vecchio negozio rimasto nelle tabelle (PNG 2612: schede New, Cons., Mount, Other), prezzi in rune da `items` colonna 103. Il launcher risponde a `openWebShop` con C->S 0x32d vuoto, il server manda la lista 0x32a con valuta 5 |
| `lottery.py` | le tre lotterie (pulsante LOTTO): forzieri di bronzo/argento/oro (livelli 5/35/55), ruota della fortuna (livello 55), gemme (livello 70). Gemme e pesi da `gemlotto_common`/`gemlotto_rare`; regole, premi e prezzi della ruota dal wiki. Stimati: premi completi, probabilità e prezzi dei forzieri (5/15/30 rune), prezzo di una gemma (10), probabilità della ruota. A zaino pieno i premi arrivano per posta |
| `revive.py` | prezzi e pagamento di "Revive here" nella finestra di morte: nei dungeon 10 rune o 30 Hero Emblems (wiki), fuori 5 o 15 (stimati) |
| `teleport.py` | teletrasporto, rinascita al cimitero più vicino, mappa dei viaggi e dialoghi dei teletrasportatori |
| `chat.py` | chat tra i giocatori collegati, squadra compresa (freccia in basso al centro) |
| `players.py` | i giocatori si vedono (entro 40 m, stessa mappa): aspetto, movimenti, colpi, abilità, vita, buff, cavalcature, pet; i pacchetti di un giocatore vengono copiati a chi lo vede, senza i campi privati (denaro, esperienza). I mostri sono gli stessi per tutti: un mostro combatte con un giocatore alla volta e, se quello muore o scappa, passa a un altro che l'ha colpito; il bottino va a chi dà l'ultimo colpo o al suo gruppo |
| `group.py` | squadre fino a 4 giocatori: invito (dal menu del giocatore o per nome), capogruppo, espulsione, uscita, vita e posizione dei compagni ogni 2 s. Chi è entro 60 m dal mostro ucciso ha esperienza (60% a testa in due, 45% in tre, 37,5% in quattro: numeri nostri, la regola originale non è nota), obiettivi di missione, emblemi. Chi si scollega ritrova la squadra; se il server si riavvia le squadre si sciolgono |
| `friends.py` | amici e giocatori ignorati (salvati nel personaggio), chi è collegato e dove; un ignorato non può scrivere né invitare |
| `trade.py` | scambi tra giocatori vicini: richiesta, oggetti (6) e monete, conferma di entrambi; gli oggetti legati al personaggio non si scambiano |
| `guild.py` | gilde (`data/guilds.json`): creazione con la Guild Stone, inviti, gradi e titoli, espulsione, passaggio del comando, messaggio, note, annunci, chat, donazioni, vitalità e livello. Costi dei livelli, livello massimo (10) e vitalità guadagnata sono numeri nostri: gli originali non sono noti. Mancano magie di gilda, posta, classifica e diplomazia |
| `auction.py` | casa d'aste (`data/auctions.json`) dai banditori: vendita per 12, 24 o 48 ore con offerta minima e prezzo fisso, ricerca con filtri e ordinamento, offerte, acquisto immediato, ritiro; oggetti e monete arrivano per posta. Le eventuali tasse originali non sono note: non se ne paga nessuna |
| `power.py` | rabbia, mana, energia: costo delle abilità e rigenerazione |
| `objects.py` | oggetti a terra (banca, cassette della posta, minerali, decorazioni delle feste nel loro periodo) |
| `dungeon.py` | modalità dei dungeon (Team > Dungeon): Normal/Legend, mostri leggendari nei dungeon, Swamp Eye leggendario, progresso settimanale dei boss leggendari |
| `mail.py` | posta: cassette delle lettere (oggetti di tipo 8), lettura, invio e risposta, allegati e soldi, eliminazione; lettere in data/mail.json per 30 giorni |
| `mounts.py` | cavalcature: permesso della razza, oggetti "Bond" che le insegnano, Use nella scheda Mount per salire/scendere (+velocità); si sale dopo il lancio originale (2-3 s, muoversi lo annulla) |
| `pets.py` | pet: l'oggetto li insegna (valgono per tutto l'account), scheda Pets → Use li evoca o li congeda, uno alla volta, seguono l'eroe; i bonus vengono dagli incantesimi "(trigger)" delle tabelle. Drop rarissimi dalle creature della stessa specie (lupi, orsi, lucertole, tartarughe, cinghiali, uomini pesce, demoni) e dai boss in modalità Legend; pet selvatici catturabili con le trappole. Stimate da noi: probabilità di drop (1 su 1000 / 1 su 2000, boss 1 su 50, crescono fino a 3 volte con le uccisioni) e velocità dei selvatici. Non fanno ancora effetto: colpire/velocità magie, resilienza e resistenza allo stordimento |
| `wildmounts.py` | cavalcature selvatiche ("Trappable Mount"): una per mappa, varianti rare annunciate in chat, camminano nel loro giro; la "Capture Trap" le cattura e mette il Bond nello zaino |
| `bosses.py` | boss: fasi a soglie di vita (rinforzi, rabbia), abilità con barra di lancio da schivare, veleni, stordimento dell'eroe (niente attacchi né abilità per qualche secondo), grida in chat |
| `crafting.py` | mestieri (Garment, Leather, Foundry): manuali che insegnano mestiere e ricette, "Produce" con materiali e barra di lancio, punti e grado nella pagina del mestiere |
| `currency.py` | Rune (il diamante, saldo dell'account in `data/accounts.json`, campo `runes`): nello zaino da `getconsumedinfo`, nel negozio C->S 0x26 -> S->C 0x23; Hero Emblems (campo 80): 2 per quest, 5% per mostro; pagano gli ultimi gradini dello zaino |
| `store.py` | negozio, scheda "Rune Stones": i 7 pacchetti originali (5, 10, 40, 95, 180, 400, 950 rune) sono già nel client, il server ne descrive il tipo (`asset`, `game_object`) e risponde alle richieste d'acquisto (`crm_iap`) accreditando le rune; il portale (`game_portal`) conferma la ricevuta al client. Nessun pagamento: il launcher fa la parte di Google Play e ogni acquisto riesce gratis, anche se i pulsanti mostrano i prezzi originali |
| `stats.py` | attributi del personaggio (wiki Order & Chaos): valori di partenza per classe e razza e crescita per livello, vita = base + 10 x Stamina, mana = base + 15 x Wisdom, potenza d'attacco (2 per Strength; ranger 1 per Strength + 1 per Agility), critico e schivata dall'Agility (+1% critico per Orchi e Non morti, +1% schivata per i Mendel), critico al 200%; magie: la Wisdom non aumenta lo spell power (solo mana, rigenerazione e 0,0162% di critico magico, al 150%), 2 punti di cura per Wisdom ai monaci; scheda Attributi |
| esperienza e morte (`combat.py`) | tabella dell'esperienza della wiki (livello massimo 75; 70..74 stimati: nessuna fonte li riporta), un mostro dà 50 + 5 x livello dell'eroe, il doppio se elite (valori della wiki), quelli 6 o più livelli sotto (grigi) niente, a ogni livello la vita si riempie; morendo dal livello 11 si perdono 5/15/30/50/80 argento come sulla wiki |
| `storage.py` | acquisto di caselle dello zaino (casella "+6 slots" nello zaino) |
| `talents.py` | talenti 4.2.5: Maestria (es. Bloodseeker / Guard) e un talento per fila dal livello 15; effetti: le abilità attive dei talenti si imparano e si lanciano, le passive cambiano vita, attacco, armatura, critico, cure ricevute; i buff a tempo (es. Battle Cry +5% attacco) contano finché dura l'aura; i talenti che modificano altre abilità cambiano durata, costo, danno e assorbimento (es. Invincible: Blood Rain dura il doppio); i talenti con probabilità (`procs.py`) scattano su attacco normale, colpo subito o abilità lanciata (es. Tempest's Fury, Bolstering Charge), con le condizioni sulla vita e la ricarica interna (es. Indomitability sotto il 31% di vita, una volta ogni 2 minuti) e quelle su un effetto già attivo (es. Entrancing Void con Bottomless Void) o sull'eroe stordito (Rock Mass); le abilità che chiedono un oggetto indossato (es. Bottomless Void: uno scudo) e le passive che lo chiedono contano solo con quell'oggetto |
| `quests.py`, `skills.py` | missioni; abilità e barra degli incantesimi (salvata) |
| `tables.py` | tabelle del gioco lette dall'OBB del giocatore (`gamedata/*.obb`, o `$OAC_OBB`) |
| `legacy13/` | il server della 1.3 (riferimento per lobby e protocollo di gioco) |
| `tools/prova.sh` | prova automatica server + client (MEM=1800M per mettere un tetto alla RAM) |

Il client oggi arriva a: Termini d'uso → login → selezione del personaggio → **mondo di gioco**: si
combatte, si raccoglie il bottino, si equipaggia, si usano le pozioni, si compra e vende dai mercanti
(Barbara al villaggio), si muore e si rinasce sul posto o al cimitero.

Non ancora: banca (il client 4.2.5 non ha la finestra); fuochi d'artificio, bacchette di trasformazione,
aquiloni (gli oggetti restano nello zaino); l'animazione seduta mentre si mangia;
le ricariche e i tempi di lancio sono del client (il server non li controlla).
I teletrasportatori dei villaggi funzionano: fumetto giallo accanto al ritratto dell'NPC → "Yes".

### Login
Nella schermata di login scrivi nome e password (la tastiera del PC funziona nei campi) e premi **Login**.
Il gioco manda a Janus `POST /authorize` con `username=gllive:<nome>`, `password`, `grant_type=password`:
se il nome non esiste l'account viene **creato al primo accesso** (`data/accounts.json`, stesso formato
e stesso `accounts.py` della 1.3; gli account della 1.3 sono stati copiati, quindi valgono le stesse password).
Password sbagliata = 401. Poi `iphone_subscription_player.php?action=verifytoken` restituisce
uuid/id/osptoken/lobbytoken, e il gioco chiede `getconsumedinfo` e `getusercharacter`.

XPlayer `f=81` (GetUserInfo, chiesta dopo il login) riceve 14 coppie chiave|valore.

### Creazione del personaggio
Slot "+" → scelta del server ("Local") → la lobby manda il client al game server → razza (5),
sesso, classe (5), aspetto, nome → il server controlla il nome e salva il personaggio, che compare
nella lista con classe, livello e server. La quinta classe (Flame Knight) nel gioco originale richiede
un personaggio di livello 70: qui è sempre disponibile (`UNLOCK_ALL_CLASSES` in `gllive.py`).

Protocollo del game server (in `gs.py` i dettagli): frame `u16 lunghezza | u16 opcode | u16 contatore | dati`;
login 0x04→0x05, controllo nome 0x5c→0x5d, creazione 0x47→0x48, lista 0x4b→0x4c,
PLAY 0x43→0x44 (login personaggio) + 0x4d (carica mappa), mappa caricata 0x4e→0x94 (dati dell'eroe).
Menu Options: Character List 0x45→0x46 (torna alla selezione personaggi, poi di nuovo 0x4b), Main Menu 0x06→0x07
(torna alla schermata dell'account, il client chiude la connessione).

L'eroe entra nel mondo (mappa 1), si muove (0x223 movimento, 0x224 fermo: la posizione viene salvata) e vede
creature e NPC entro 40 m (0x94 con id di tipo 0x40a).
Per le prove: `OAC_TAPS` accetta anche `frame:x,y>x2,y2@durata` (trascina e tiene premuto, es. il joystick
`5950:200,560>200,440@200`).
Prossimi passi: richieste del client in gioco (0x443, 0x50e, ...), combattimento, NPC, zaino.

## Prova automatica

```
OAC_TAPS="2300:250,597;2360:940,595;2700:1050,93" SHOT=300 tools/prova.sh 125 /tmp/oac-prova
```
Login automatico: aggiungere ai tocchi `2900:625,218;3050:625,303;3200:660,432` e
`OAC_KEYS="2950:nome;3100:password"` (testo scritto nel campo aperto, poi Invio).
`OAC_TEST_FIGHT=1`: 12 s dopo l'ingresso nel mondo l'eroe va dal mostro più vicino e lo combatte (danno, bottino, esperienza nel log).
`OAC_TAPS` = tocchi `fotogramma:x,y` (qui: spunta e Accetta dei termini, chiusura delle notizie).
Creazione (account nuovo, lista vuota): `4300:155,163` slot, `4600:646,224` server Local,
`5000:1063,675;5300:1063,675;5600:1063,675` Next ×3, `5850:640,117` campo del nome con
`OAC_KEYS=...;5950:Nome`, `6250:1048,670` Next finale.
`SHOT=N` salva un fotogramma ogni N in `gamedata/shot_*.rgba` (convertire con `../port/tools/rgba2png.py`).
