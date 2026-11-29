"""Offline provider responses copied into the two disposable CI bundles."""

from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from time import sleep
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit


def telegram(request, timeout):
    url = urlsplit(request.full_url)
    assert url.netloc == "api.telegram.org"
    assert url.path.startswith("/bot111111:OwnerOpsFixture/")
    method = url.path.rsplit("/", 1)[-1]
    if method == "getMe":
        result = {"username": "owner_ops_fixture"}
    elif method == "setChatMenuButton":
        params = parse_qs(request.data.decode())
        assert json.loads(params["menu_button"][0])["web_app"]["url"] == "https://fixture.invalid/bot-admin/"
        result = True
    elif method == "getUpdates":
        sleep(0.2)
        result = []
    elif method == "sendMessage":
        params = parse_qs(request.data.decode())
        assert params["chat_id"] == ["123456"]
        result = {"message_id": 1}
    else:
        raise AssertionError(f"unexpected Telegram fixture request: {method}")
    return BytesIO(json.dumps({"ok": True, "result": result}).encode())


def observer(url, token, *, price):
    address = urlsplit(url)
    assert address.scheme == "https"
    if token is not None:
        assert token == "TicketFixture"
        assert address.netloc == "api.travelpayouts.com"
        assert address.path == "/aviasales/v3/prices_for_dates"
        query = parse_qs(address.query)
        origin, = query["origin"]
        destination, = query["destination"]
        if (origin, destination) == ("JFK", "OPP"):
            body = b'{"success":false,"error":"bad request: unknown location code `OPP`"}'
            raise HTTPError(url, 400, "Fixture provider rejection", None, BytesIO(body))
        assert (origin, destination) in {("JFK", "LHR"), ("CDG", "FCO"), ("MAD", "LIS")}
        departure = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        body = {
            "success": True,
            "data": [{
                "origin_airport": origin,
                "destination_airport": destination,
                "departure_at": departure,
                "airline": "ZZ",
                "flight_number": "111",
                "transfers": 0,
                "price": price,
            }],
        }
        return json.dumps(body).encode(), url, "application/json"
    if address.netloc == "www.gov.uk":
        return b'{"results":[]}', url, "application/json"
    if address.netloc == "www.bing.com":
        return b"<rss><channel/></rss>", url, "application/rss+xml"
    assert address.netloc in {
        "fixture.gov", "www.transportation.gov", "data.transportation.gov",
        "www.anac.gov.br", "www.gov.br", "www150.statcan.gc.ca", "www.bitre.gov.au",
    }, f"unexpected observer fixture request: {address.netloc}"
    paragraph = b"Published airport charges and city-pair fare statistics for scheduled commercial flights. "
    body = b"<html><head><title>Transport statistics</title></head><body><p>" + 8 * paragraph + b"</p></body></html>"
    return body, url, "text/html"
