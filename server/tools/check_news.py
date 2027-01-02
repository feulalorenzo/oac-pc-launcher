#!/usr/bin/env python3
"""Tries news.py the way the client asks for it, and its text for what the client cannot show:
python3 tools/check_news.py"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gllive  # noqa: E402
import news  # noqa: E402
import web  # noqa: E402


def ask(kind):
    req = web.Request("GET", "/ope/iphone_subscription_player.php?action=getmessages&igg=26110&language=EN&format=json"
                      f"&type={kind}", "HTTP/1.1", {"host": "gllive-asa.gameloft.com"}, b"", "https", 8443)
    req.xp = None
    return json.loads(gllive.gllive(req).split(b"\r\n\r\n", 1)[1])


for kind, text in news.PAGES.items():
    answer = ask(kind)
    assert answer["status"] == "0" and answer["messages"] == [{"description": text.strip()}], answer
    bad = {c for c in text if c != "\n" and (not 32 <= ord(c) < 127 or c in "<>[]^~\\")}
    assert not bad, f"page {kind}: the client cannot show {bad}"
    assert len(text) < 15000, f"page {kind} is too long: take the oldest updates out"      # the client's buffer: 20000
for kind in ("3", "4", "5", "7", "8", "9", ""):
    assert ask(kind)["messages"] == [], kind
print(news.SERVER_NEWS, news.UPDATE_NOTES, "ok", sep="\n")
