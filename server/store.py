"""The in-game store's "Rune Stones" tab.

The packs are in the client's own default configuration ("WORLD_IAP_Default"): the names, icons, rune
amounts and Google Play ids below are the original ones. The client only lists them if the server describes
their item type (asset service, ".../game_object": a JSON list) and answers the shop requests (crm_iap):
  check_limit       -> {}                     no limits
  pre_transaction   -> {"status": "1"}        before the billing window
  transaction       -> {"status": "delivered"} the receipt is checked, the runes are credited
  end_transaction   -> {"status": "1"}
Last, the game portal (/1094/index.php) gets the receipt again and answers the text the client splits at the
commas (libGame 0x5ab774): "100,..." is "purchase done", anything else "Transaction failed!". The fourth
number is a bonus (0 = none).
There are no payments: the launcher stands in for Google Play and every purchase succeeds for free.
"""
import base64
import json

import accounts
import chat
import currency
from common import log
from services import tokens, generic_service, service
from web import response

ITEM_TYPES = [{"id": "Rune_Stone", "name": "Rune_Stone", "consumable": True, "subscription": False,
               "managed": False, "delivery": "client", "category": "currency"}]
PACKS = {"com.gameloft.mmorpguk.android_runepack7": 5,      # Pinch of Runes
         "com.gameloft.mmorpguk.android_runepack1": 10,     # Handful
         "com.gameloft.mmorpguk.android_runepack2": 40,     # Pile
         "com.gameloft.mmorpguk.android_runepack3": 95,     # Sack
         "com.gameloft.mmorpguk.android_runepack4": 180,    # Chest
         "com.gameloft.mmorpguk.android_runepack5": 400,    # Stash
         "com.gameloft.mmorpguk.android_runepack6": 950}    # Chamber Full of Runes
SIGNED = {"X-InApp-Hash": "b2Fj"}       # the launcher skips the signature check, the header must exist
KEPT_ORDERS = 50


@service("asset")
def asset_service(req, name, rest):
    if rest.endswith("/game_object"):
        return response(200, ITEM_TYPES)
    return generic_service(req, name, rest)


def buyer(req):
    """Account of the request's token; without a uid in the token, the only hero in the world."""
    info = tokens().get(req.arg("token")) or tokens().get(req.arg("access_token")) or {}
    if info.get("uid"):
        return info["uid"]
    uids = {s.hero["account"] for s in chat.ONLINE.values()}
    return uids.pop() if len(uids) == 1 else None


def credit(uid, order, runes):
    acc = accounts.by_uid(uid)
    orders = acc.get("rune_orders", [])
    if order in orders:                 # the client repeats a request it got no answer to
        return
    accounts.update(uid, rune_orders=(orders + [order])[-KEPT_ORDERS:])
    s = next((x for x in chat.ONLINE.values() if x.hero["account"] == uid), None)
    if s:
        currency.give(s, currency.RUNES, runes, "store")
    else:
        accounts.update(uid, runes=acc.get("runes", 0) + runes)
        log(f"STORE account {uid}: +{runes} runes")


@service("crm_iap", "ecomm_api_root")
def shop_service(req, name, rest):
    action = req.arg("action")
    if action != "transaction":
        return response(200, {} if action == "check_limit" else {"status": "1"}, extra=SIGNED)
    pack, order, uid = req.arg("cid"), req.arg("rdata"), buyer(req)     # rdata: the launcher's order id
    runes = PACKS.get(pack)
    if not runes or not order or not accounts.by_uid(uid):
        log(f"STORE purchase refused: account {uid}, pack {pack!r}, order {order!r}")
        return response(200, {"status": "invalid"}, extra=SIGNED)
    credit(uid, order, runes)
    return response(200, {"status": "delivered", "transaction_id": order}, extra=SIGNED)


@service("game_portal")
def portal_service(req, name, rest):
    if not rest.endswith("/index.php"):     # checkrefund.php, bundledisplay.php
        return generic_service(req, name, rest)
    if not req.arg("extra"):                # at login: purchases left to finish? JSON, {} = none
        return response(200, {})
    try:
        extra = json.loads(base64.b64decode(req.arg("extra")))
        order, runes = extra["transactionID"], PACKS[extra["itemID"]]
    except (ValueError, KeyError, TypeError):
        return response(200, "0,0,0,0")
    done = order in (accounts.by_uid(req.arg("uid")) or {}).get("rune_orders", [])
    return response(200, f"{100 if done else 0},{runes},0,0")
