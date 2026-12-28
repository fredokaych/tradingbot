"""Read-only public data and forward paper trading. No account or credentials."""
from __future__ import annotations
import json
import time
from email.utils import parsedate_to_datetime
from urllib.request import Request, build_opener, HTTPRedirectHandler

from paper_engine import Bar, validate

ROOT = "https://api.kraken.com/0/public/"
RESOURCE = "OHLC?pair=XBTUSD&interval=60"
MAX_GAP = 180  # If observations stop, never backfill at old prices.

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def public(resource: str):
    if resource != RESOURCE:
        raise ValueError("Only the public BTC/USD price feeds are supported.")
    req = Request(ROOT + resource, headers={"User-Agent": "CryptoPracticeBot/2.0",
                                          "Accept": "application/json", "Cache-Control": "no-cache"})
    with build_opener(NoRedirect).open(req, timeout=12) as response:
        raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            raise ValueError("Oversize response.")
        dt = response.headers.get("Date")
        if (not dt or abs(parsedate_to_datetime(dt).timestamp() - time.time()) > 90 or
                int(response.headers.get("Age","0")) > 90):
            raise ValueError("Missing or old response date. Check network and clock.")
    return json.loads(raw)

def payload(data):
    if not isinstance(data, dict) or data.get("error") != []:
        raise ValueError("The public feed returned an error.")
    result = data.get("result")
    if not isinstance(result, dict) or "XXBTZUSD" not in result:
        raise ValueError("Unexpected market or missing data.")
    return result["XXBTZUSD"]

def completed(data, step, now, minimum):
    rows = payload(data)
    if not isinstance(rows, list) or not rows or int(rows[-1][0]) != now // step * step:
        raise ValueError("Unexpected active candle time. Check clock and try later.")
    # Kraken includes the open candle as its last row. Discard it entirely.
    bars = [Bar(int(v[0]), float(v[1]), float(v[2]), float(v[3]), float(v[4])) for v in rows[:-1]]
    validate(bars, step, minimum)
    if bars[-1].t + step != now // step * step or int(rows[-2][7]) <= 0:
        raise ValueError("Missing or inactive last completed candle.")
    return bars

def fetch():
    response = public(RESOURCE)
    return completed(response,3600,int(time.time()),124)
