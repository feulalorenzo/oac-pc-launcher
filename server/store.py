"""The in-game store's "Rune Stones" tab: closed. Runes are not sold for money, not even for pretend money.

The client has the packs in its own default configuration ("WORLD_IAP_Default"), but lists them only if the server
describes their item type (asset service, ".../game_object": a JSON list): here the list is empty. A client that
asks to buy all the same (crm_iap, "transaction") is refused, and the game portal (/1094/index.php), that has the last
word on a purchase, answers "Transaction failed!" (libGame 0x5ab774: the text is split at the commas, 100 = done).
Nothing here gives runes; those a hero already has are spent as before (merchants.py, lottery.py, revive.py...).
"""
from common import log
from services import generic_service, service
from web import response

SIGNED = {"X-InApp-Hash": "b2Fj"}       # the launcher skips the signature check, the header must exist


@service("asset")
def asset_service(req, name, rest):
    if rest.endswith("/game_object"):
        return response(200, [])
    return generic_service(req, name, rest)


@service("crm_iap", "ecomm_api_root")
def shop_service(req, name, rest):
    action = req.arg("action")
    if action == "end_transaction":         # the client closes what was refused
        return response(200, {"status": "1"}, extra=SIGNED)
    if action == "check_limit":
        return response(200, {}, extra=SIGNED)
    log(f"STORE purchase refused: {action!r}, pack {req.arg('cid')!r}")
    return response(200, {"status": "invalid"}, extra=SIGNED)


@service("game_portal")
def portal_service(req, name, rest):
    if not rest.endswith("/index.php"):     # checkrefund.php, bundledisplay.php
        return generic_service(req, name, rest)
    if not req.arg("extra"):                # at login: purchases left to finish? JSON, {} = none
        return response(200, {})
    return response(200, "0,0,0,0")
