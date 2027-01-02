# Hosting a server

One world for everybody: the server runs on a Linux machine that is always on, and the players' games connect to it.
Players do not need this page: see [PLAYING.md](PLAYING.md).

In the commands below, `ADDRESS` is the address or name of your machine and `ubuntu` its user (it may be another one).

## What you need

- A Linux machine with systemd and Python 3.10 or later (Ubuntu and Mint since 2022, Debian 12, Fedora, Arch...), x86 or
  ARM, with 1 GB of RAM (the server uses about 200 MB). It needs a public address, or a router you can configure.
- A Linux PC with a copy of this repository and your own OBB, to make the package.

## 1. Make the package

The server needs the game's tables, which are taken from your own OBB. On the PC, in the repository:

```sh
OAC_OBB=/path/to/main.42321.com.gameloft.android.ANMP.GloftMMHM.obb ./package-server.sh
```

It makes `dist/OaC-server.tar.gz`. **Do not publish that file**: it holds a part of the game. To bring along the accounts
and characters you already have in `server/data`, close the game and add `--with-data`.

## 2. Install and start

```sh
scp dist/OaC-server.tar.gz ubuntu@ADDRESS:
ssh ubuntu@ADDRESS
```

Then, on the machine:

```sh
tar xzf OaC-server.tar.gz
sudo ./OaC-server/install.sh
```

The server goes in `/opt/oac-server` and starts at once. It also starts by itself with the machine, and again if it
falls. For another place, give the name of a new folder, also in a home:

```sh
sudo ./OaC-server/install.sh /home/me/oac-server
```

Then do not move or rename it, and read that folder where `/opt/oac-server` is written below.

## 3. Open the ports

TCP **8080, 8443, 9001, 9002 and 20001**. `install.sh` opens them on the machine itself. Then:

- **Rented machine:** most providers have a firewall of their own on their web site. Open the ports there too, from any
  address (`0.0.0.0/0`).
- **PC at home:**
  1. In the router give that PC a fixed address in the house (DHCP reservation), then forward the five ports to it, each
     to the same number ("Port forwarding", "Port mapping" or "Virtual server").
  2. The address of the line usually changes. Get a free name at <https://www.duckdns.org> (sign in, choose a name, "add
     domain"), then run this on the PC with your name in place of `NAME`. It asks for the token of your Duck DNS page:
     keep it to yourself.
     ```sh
     sudo ./OaC-server/ddns.sh NAME
     ```
  3. The PC must not go to sleep (the same with `unmask` to undo it). In its BIOS, "Restore on AC power loss: On" turns
     it on after a blackout.
     ```sh
     sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
     ```

  PCs in the same house may not reach the server by its public name: add its address at home as a second line in their
  `gamedata/server.txt`. The first address that answers is used. Players can find out the address of your line; with a
  rented machine they would find only the machine's.

## 4. Give the game to the players

Make installers that already have your server's address, from the repository on the PC:

```sh
SERVER=ADDRESS ./package.sh
```

The Windows and Linux ones are in `dist/`. For the Mac, take `OaC-mac.zip` from a run of the *Mac* workflow and add the
address to it:

```sh
mac/package.py OaC-mac.zip ADDRESS dist/OaC-Mac.zip
```

Before giving them out, check that they hold nothing but the launcher (no game files, accounts or names of your PC), with
the version they were built as:

```sh
tools/check_release.py 0.x.y dist/OaC-Setup-* dist/OaC-Mac.zip
```

Write the new version and what it brings in `server/news.py` (the pages over the title screen); the server shows them from
its next update.

Whoever has an installer can read the address in it. Players configure nothing and need no VPN. On an installed Windows
or Linux game the address can also be changed by hand, in `gamedata/server.txt`. A name is better than an address: the
machine can change without touching the players' PCs.

## Every day

| What | Command |
|---|---|
| Is it running? | `sudo systemctl status oac-server` |
| Follow the log | `sudo journalctl -u oac-server -f` |
| Log of the last hour | `sudo journalctl -u oac-server --since "1 hour ago"` |
| Restart | `sudo systemctl restart oac-server` |
| Stop / start | `sudo systemctl stop oac-server` / `sudo systemctl start oac-server` |
| What the players wrote in "Report to GM" | `sudo cat /opt/oac-server/data/reports.txt` |
| Accounts and characters | `sudo /opt/oac-server/admin.sh list` |
| No daily limit for Legend dungeons (`on`: again) | `sudo /opt/oac-server/admin.sh exhaustion off` |
| Fewest players that start a Battlefield (2, 4, 6 or 8; 2 if never set) | `sudo /opt/oac-server/admin.sh battlefield 4` |
| Nick's Arcade always open (`closed`: never, `weekly`: on Saturdays, as at the start) | `sudo /opt/oac-server/admin.sh arcade open` |

These need the server **stopped** first, and started again after:

| What | Command |
|---|---|
| New password for an account | `sudo /opt/oac-server/admin.sh password NAME` |
| Keep an account out / let it in | `sudo /opt/oac-server/admin.sh ban NAME` / `unban NAME` |

## Who is playing

`https://ADDRESS:8443/players` shows who is playing and who came. The first time, take from the log the link to choose
its password (it works once, and changes at every start until then):

```sh
sudo journalctl -u oac-server | grep "players page" | tail -n 1
```

The browser warns about the certificate, because the server makes its own: go on all the same. For another password,
stop the server, delete `/opt/oac-server/data/players_page.json` and start it: there is a new link in the log. Entries
and exits are counted from the first start with this page on.

## Update

With a copy of the repository on the machine:

```sh
git pull
sudo server/deploy/update.sh
```

It tries the new server on a copy of the saves first, then keeps saves and old program in
`backups/before-update-*.tar.gz` (never deleted by themselves). If the new one does not start, it puts the old one back.
Whoever is playing is disconnected for a moment.

Without the repository there, make a new package and repeat step 2: accounts and characters stay.

## Copies of the saves

Every day the server puts accounts and characters in `/opt/oac-server/backups` (the last 14 days). They are on the same
machine: now and then copy them to your PC, in case the machine is lost.

```sh
ssh ubuntu@ADDRESS "sudo tar cz -C /opt/oac-server backups" > oac-backups.tar.gz
```

To put one back: stop the server, unpack it over `/opt/oac-server/data`, run
`sudo chown -R oac:oac /opt/oac-server/data`, start it.

## Good to know

- Anybody with the address can create an account: the first login with a new name makes it. An address can create 10 a
  day, and after 15 wrong passwords it waits 10 minutes.
- The client does not check who the server is, and the game's own connection is not encrypted, as in the original:
  players should use a password they use nowhere else.
- The client decides where its hero is and how long its spells take: a modified client could cheat.
