#!/usr/bin/env python3
"""Tries visits.py (the players page) through the real web server, without the game's tables:
python3 tools/check_visits.py [--stay]     --stay leaves it on, to look at the page"""
import asyncio
import http.client
import os
import re
import shutil
import ssl
import sys
import tempfile
import types
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common  # noqa: E402

TMP = tempfile.mkdtemp()
common.DATA_DIR = TMP
common.CERT, common.KEY = os.path.join(TMP, "web.crt"), os.path.join(TMP, "web.key")
sys.modules["wildmounts"] = types.SimpleNamespace(place_name=lambda m, x, z: "Greenmont")
import accounts  # noqa: E402
import chat  # noqa: E402
import savefile  # noqa: E402
import visits  # noqa: E402
import web  # noqa: E402


def ask(method="GET", query="", cookie="", https=True, **fields):
    c = (http.client.HTTPSConnection("127.0.0.1", web.HTTPS_PORT, context=ssl._create_unverified_context()) if https
         else http.client.HTTPConnection("127.0.0.1", web.HTTP_PORT))
    c.request(method, "/players" + query, urllib.parse.urlencode(fields) or None,
              {"Cookie": cookie, "Content-Type": "application/x-www-form-urlencoded"})
    r = c.getresponse()
    return r.status, r.read().decode(), (r.getheader("Set-Cookie") or "").split(";")[0]


def session(uid, cid, name):
    return types.SimpleNamespace(uid=uid, hero={"id": cid, "name": name, "level": 7, "pos": (1, 2, 3)})


async def main():
    servers = await web.start_web()

    async def a(*args, **kw):
        return await asyncio.to_thread(lambda: ask(*args, **kw))

    acc = await accounts.login("Anna", "a password")
    first, second = session(acc["uid"], 1, "<b>Elf</b>"), session(acc["uid"], 2, "Orc")
    for s in (first, second):
        chat.join(s)
        visits.enter(s)
    second.hero["level"] = 8
    chat.leave(second)
    visits.leave(second)
    visits.leave(second)                                        # twice does nothing
    visits.VISITS.data.insert(0, {"hero": "Old", "account": "Anna", "level": 3, "in": 1, "out": None})

    assert (await a(https=False))[0] == 404                     # never in clear
    assert (await a())[0] == 403                                # no password yet, no link
    assert (await a("POST", setup="wrong", password="long enough"))[0] == 403
    assert (await a(query="?setup=" + visits.SETUP))[0] == 200
    assert (await a("POST", setup=visits.SETUP, password="short"))[0] == 400
    status, _, cookie = await a("POST", setup=visits.SETUP, password="città lunga")
    assert status == 302 and cookie
    for cook, query in (("", ""), ("__Host-players=x", ""), ("", "?setup=" + visits.SETUP)):
        text = (await a(cookie=cook, query=query))[1]
        assert "Elf" not in text and "Sign in" in text
    assert (await a("POST", setup=visits.SETUP, password="another one"))[0] == 403      # the link is used up
    assert (await a("POST", password="città lunga"))[0] == 302

    text = (await a(cookie=cookie))[1]
    assert "<b>Elf" not in text and "&lt;b&gt;Elf" in text
    assert "Playing now: 1" in text and "Greenmont" in text
    rows = re.findall(r"<tr><td>.*?</tr>", text)
    assert len(rows) == 4 and "playing now" in rows[2] and "<td>8</td>" in rows[1] and "unknown" in rows[3], rows
    savefile.flush()
    with open(os.path.join(TMP, "players_page.json"), encoding="utf-8") as f:
        assert "lunga" not in f.read()
    visits.VISITS.data.extend({} for _ in range(visits.KEEP))
    visits.enter(second)
    assert len(visits.VISITS.data) == visits.KEEP
    web.guard.local = lambda ip: False
    for _ in range(web.guard.FAILED):
        await a("POST", password="wrong")
    assert "Too many" in (await a("POST", password="città lunga"))[1]
    print("visits: all right")
    if "--stay" in sys.argv:
        web.guard._events.clear()
        visits.VISITS.data[:] = [v for v in visits.VISITS.data if v][:3]
        await asyncio.Event().wait()
    for s in servers:
        s.close()


try:
    asyncio.run(main())
finally:
    shutil.rmtree(TMP, ignore_errors=True)
