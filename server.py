from __future__ import annotations

import os
import re
import time
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

import httpx
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

APP_TITLE = "AutoShine Import Lot Scanner API"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

VIN_RE = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b")

CA_PROVINCES = {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}
US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
    "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
    "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
    "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC",
}
ALL_REGIONS = US_STATES | CA_PROVINCES

STATE_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
    "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
    "AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "NT": "Northwest Territories",
    "NU": "Nunavut", "ON": "Ontario", "PE": "Prince Edward Island", "QC": "Quebec",
    "SK": "Saskatchewan", "YT": "Yukon",
}

ALLOWED_ORIGINS_ENV = os.getenv("ALLOWED_ORIGINS", "*")
IAAI_COOKIE = os.getenv("IAAI_COOKIE", "").strip()
IAAI_USER = os.getenv("IAAI_USER", "").strip()
IAAI_PASSWORD = os.getenv("IAAI_PASSWORD", "").strip()
IAAI_LOGIN_URL = os.getenv("IAAI_LOGIN_URL", "https://iaai24.com/Account/Login").strip()
SCRAPER_API_KEY = os.getenv("SCRAPER_API_KEY", "").strip()
SCRAPER_API_RENDER = os.getenv("SCRAPER_API_RENDER", "false").strip().lower() in ("1", "true", "yes")
SCRAPER_API_PREMIUM = os.getenv("SCRAPER_API_PREMIUM", "false").strip().lower() in ("1", "true", "yes")
HISTORY_API_URL = os.getenv("AUCTION_HISTORY_API_URL", "").strip()
HISTORY_API_KEY = os.getenv("AUCTION_HISTORY_API_KEY", "").strip()

_SESSION_COOKIE_CACHE: dict[str, Any] = {"cookie": "", "expires_at": 0.0, "last_attempt": 0.0}

app = FastAPI(title=APP_TITLE)

origins = (
    ["*"]
    if ALLOWED_ORIGINS_ENV.strip() == "*"
    else [o.strip() for o in ALLOWED_ORIGINS_ENV.split(",") if o.strip()]
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ScanRequest(BaseModel):
    url: str


def _normalize_url(raw_url: str) -> str:
    u = raw_url.strip()
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    parsed = urlparse(u)
    path = re.sub(r"/VehilceDetail/", "/VehicleDetail/", parsed.path, flags=re.I)
    return parsed._replace(path=path).geturl()


def _detect_auction_and_lot(url: str) -> dict[str, str]:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    path = parsed.path

    auction = "Unknown"
    if "copart" in host:
        auction = "Copart"
    elif "iaai" in host:
        auction = "IAAI"

    lot_number = ""
    for pat in (
        r"/lot/(\d+)",
        r"/VehicleDetail/(\d+)",
        r"/(\d{6,10})(?:[-_/~]|$)",
        r"(\d{7,10})",
    ):
        m = re.search(pat, path, re.I)
        if m:
            lot_number = m.group(1)
            break

    slug = path.rstrip("/").split("/")[-1]
    slug = re.sub(r"\.html?$", "", slug, flags=re.I)
    slug = re.sub(r"~\w+$", "", slug)
    tokens = [t for t in re.split(r"[-_]+", slug) if t and not t.isdigit()]

    year = None
    year_idx = -1
    for i, tok in enumerate(tokens):
        if re.fullmatch(r"(19|20)\d{2}", tok):
            year = int(tok)
            year_idx = i
            break

    state = ""
    for tok in reversed(tokens):
        up = tok.upper()
        if len(up) == 2 and up in ALL_REGIONS:
            state = up
            break

    title_tokens = tokens[year_idx:] if year_idx >= 0 else tokens
    drop = {"clean", "salvage", "title", "certificate", "of", "destruction", "vehicledetail", "lot"}
    title_tokens = [t for t in title_tokens if t.lower() not in drop and t.upper() != state]
    make = title_tokens[1].upper() if len(title_tokens) > 1 else ""
    model = " ".join(t.upper() for t in title_tokens[2:4]) if len(title_tokens) > 2 else ""
    title = " ".join([str(year) if year else "", *[t.upper() for t in title_tokens[1:4]]]).strip()

    return {
        "auction": auction,
        "lot_number": lot_number,
        "title": title,
        "year": str(year) if year else "",
        "make": make,
        "model": model,
        "state": state,
        "region": "CA" if state in CA_PROVINCES else "US",
    }


def _parse_price(val: Any) -> float:
    if isinstance(val, (int, float)):
        return float(val) if val > 0 else 0.0
    if not val:
        return 0.0
    s = re.sub(r"[^0-9.,]", "", str(val)).replace(",", ".")
    try:
        n = float(s)
        return n if n > 0 else 0.0
    except ValueError:
        return 0.0


def _parse_volume(raw: str) -> float:
    if not raw:
        return 0.0
    m_cc = re.search(r"(\d{3,4})\s*(?:cc|cm3|см)", raw, re.I)
    if m_cc:
        return round(int(m_cc.group(1)) / 1000.0, 1)
    m_l = re.search(r"\b([0-9]\.[0-9])\s*l?\b", raw, re.I)
    if m_l:
        return float(m_l.group(1))
    return 0.0


def _fuel_to_engine(raw: str) -> str:
    s = (raw or "").lower()
    if "diesel" in s or "дизел" in s:
        return "diesel"
    if ("electric" in s or "elect" in s or "ev" in s or "електр" in s) and "gas" not in s and "hybrid" not in s:
        return "electric"
    return "gasoline"


def _extract_state_from_text(text: str) -> str:
    if not text:
        return ""
    m = re.search(r"\(([A-Z]{2})\)", text)
    if m and m.group(1) in ALL_REGIONS:
        return m.group(1)
    m2 = re.search(r"\b([A-Z]{2})\b", text)
    if m2 and m2.group(1) in ALL_REGIONS:
        return m2.group(1)
    low = text.lower()
    for code, name in STATE_NAMES.items():
        if name.lower() in low:
            return code
    return ""


def _is_junk_image_url(url: str) -> bool:
    return bool(
        re.search(
            r"(bbb|accredited|business|logo|icon|sprite|badge|banner|avatar|favicon|watermark|placeholder|chromedata)",
            url,
            re.I,
        )
    )


def _normalize_photo_candidate(raw: Any, base_url: str) -> str:
    if not isinstance(raw, str):
        return ""
    u = raw.strip().replace("\\/", "/")
    if not u or u.startswith("data:"):
        return ""
    if u.startswith("//"):
        u = "https:" + u
    elif u.startswith("/"):
        u = urljoin(base_url, u)
    if not re.match(r"^https?://", u, re.I):
        return ""
    if _is_junk_image_url(u):
        return ""
    return u


def _best_image_url(url: str) -> str:
    return url


def _extract_images_from_html(html: str, base_url: str) -> list[str]:
    found: list[str] = []
    for m in re.finditer(r"""https?://[^\s"'<>\\]+?\.(?:jpe?g|png|webp)(?:\?[^\s"'<>\\]*)?""", html, re.I):
        norm = _normalize_photo_candidate(m.group(0), base_url)
        if norm and norm not in found:
            found.append(norm)
        if len(found) >= 14:
            break
    return found


def _is_auth_or_block_html(html: str, final_url: str = "") -> bool:
    low_url = (final_url or "").lower()
    if any(k in low_url for k in ("login", "signin", "sign-in", "auth", "challenge")):
        return True
    title_m = re.search(r"<title[^>]*>([^<]+)</title>", html, re.I)
    title = (title_m.group(1) if title_m else "").lower()
    if any(k in title for k in ("sign in", "log in", "login", "just a moment", "access denied", "captcha")):
        return True
    return False


def _extract_hidden_inputs(html: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for m in re.finditer(r"<input\b[^>]*>", html, re.I):
        tag = m.group(0)
        type_m = re.search(r'type=["\']?([^"\'\s>]+)', tag, re.I)
        name_m = re.search(r'name=["\']?([^"\'\s>]+)', tag, re.I)
        if not name_m:
            continue
        input_type = (type_m.group(1) if type_m else "text").lower()
        if input_type != "hidden":
            continue
        val_m = re.search(r'value=["\']([^"\']*)["\']', tag, re.I)
        fields[name_m.group(1)] = val_m.group(1) if val_m else ""
    return fields


async def _get_iaai_cookie(client: httpx.AsyncClient, force_login: bool = False) -> str:
    now = time.time()
    if not force_login and _SESSION_COOKIE_CACHE["cookie"] and now < _SESSION_COOKIE_CACHE["expires_at"]:
        return str(_SESSION_COOKIE_CACHE["cookie"])

    if IAAI_USER and IAAI_PASSWORD and (force_login or now - float(_SESSION_COOKIE_CACHE["last_attempt"]) > 120):
        _SESSION_COOKIE_CACHE["last_attempt"] = now
        login_headers = {
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if IAAI_COOKIE:
            login_headers["Cookie"] = IAAI_COOKIE
        try:
            get_resp = await client.get(IAAI_LOGIN_URL, headers=login_headers, follow_redirects=True, timeout=12.0)
            payload = _extract_hidden_inputs(get_resp.text)
            payload.setdefault("Email", IAAI_USER)
            payload.setdefault("UserName", IAAI_USER)
            payload.setdefault("Password", IAAI_PASSWORD)
            action_m = re.search(r'<form[^>]*action=["\']([^"\']+)["\']', get_resp.text, re.I)
            post_url = urljoin(str(get_resp.url), action_m.group(1)) if action_m else IAAI_LOGIN_URL

            jar_cookies = dict(client.cookies)
            post_resp = await client.post(
                post_url,
                data=payload,
                headers={**login_headers, "Referer": str(get_resp.url)},
                follow_redirects=True,
                timeout=12.0,
            )
            merged: dict[str, str] = {}
            for part in (IAAI_COOKIE or "").split(";"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    merged[k.strip()] = v.strip()
            merged.update(jar_cookies)
            merged.update(dict(client.cookies))
            for hdr_val in post_resp.headers.get_list("set-cookie"):
                cookie_kv = hdr_val.split(";", 1)[0]
                if "=" in cookie_kv:
                    k, v = cookie_kv.split("=", 1)
                    merged[k.strip()] = v.strip()
            cookie_str = "; ".join(f"{k}={v}" for k, v in merged.items() if k and v)
            if cookie_str and not _is_auth_or_block_html(post_resp.text, str(post_resp.url)):
                _SESSION_COOKIE_CACHE["cookie"] = cookie_str
                _SESSION_COOKIE_CACHE["expires_at"] = now + 900.0
                return cookie_str
        except httpx.HTTPError:
            pass

    return IAAI_COOKIE


async def _fetch_auction_history(
    client: httpx.AsyncClient,
    auction: str,
    lot_number: str,
    vin: str = "",
    url: str = "",
) -> dict[str, Any] | None:
    if not HISTORY_API_URL or (not lot_number and not vin and not url):
        return None
    params: dict[str, str] = {}
    if auction in ("Copart", "IAAI"):
        params["auction"] = auction.lower()
    if lot_number:
        params["lot"] = lot_number
    if vin:
        params["vin"] = vin
    if url:
        params["url"] = url

    headers = {"User-Agent": UA, "Accept": "application/json"}
    if HISTORY_API_KEY:
        headers["Authorization"] = f"Bearer {HISTORY_API_KEY}"
        headers["X-API-Key"] = HISTORY_API_KEY

    payload: Any = None
    try:
        resp = await client.get(HISTORY_API_URL, params=params, headers=headers, timeout=6.0)
        if resp.status_code == 200:
            payload = resp.json()
    except (httpx.HTTPError, ValueError):
        payload = None

    if not isinstance(payload, dict) and url:
        try:
            resp = await client.post(
                HISTORY_API_URL,
                json={"url": url, "lot": lot_number, "vin": vin},
                headers=headers,
                timeout=6.0,
            )
            if resp.status_code == 200:
                payload = resp.json()
        except (httpx.HTTPError, ValueError):
            return None

    if not isinstance(payload, dict):
        return None

    info = payload.get("info") if isinstance(payload.get("info"), dict) else None
    shipping = payload.get("shipping") if isinstance(payload.get("shipping"), dict) else None
    data = info or (payload.get("data") if isinstance(payload.get("data"), dict) else payload)
    if not isinstance(data, dict):
        return None

    found_vin = str(data.get("vin") or vin or "").strip().upper()
    if not VIN_RE.fullmatch(found_vin):
        found_vin = ""

    year_val = data.get("year")
    year = int(year_val) if str(year_val or "").isdigit() else None
    make = str(data.get("make") or "").strip()
    model = str(data.get("model") or "").strip()
    fuel_raw = str(data.get("fuelType") or data.get("fuel") or data.get("fuel_type") or "").strip()
    vol_raw = (
        data.get("engineVolume")
        if data.get("engineVolume") is not None
        else (data.get("engine") or data.get("displacement") or "")
    )
    volume = _parse_volume(f"{vol_raw}cc" if str(vol_raw).isdigit() and int(vol_raw) > 20 else str(vol_raw))
    state = _extract_state_from_text(str(data.get("locationState") or data.get("state") or data.get("location") or ""))
    bid = _parse_price(
        data.get("finalBid") or data.get("price") or data.get("sold_price") or data.get("final_bid") or data.get("bid")
    )
    acv = _parse_price(data.get("acv") or data.get("actual_cash_value"))
    doc_type = str(data.get("title") or data.get("titleType") or data.get("title_doc") or data.get("doc_type") or "").strip()
    seller = str(data.get("seller") or "").strip()
    sale_status = str(data.get("saleStatusLabel") or data.get("saleStatus") or data.get("status") or "").strip()
    shipping_cost = _parse_price((shipping or {}).get("cost")) if shipping else 0.0
    port = str((shipping or {}).get("port") or "").strip()

    raw_imgs = data.get("images") if isinstance(data.get("images"), list) else []
    images: list[str] = []
    for item in raw_imgs:
        norm = _normalize_photo_candidate(item, "https://www.iaai.com/")
        if norm:
            hd = _best_image_url(norm)
            if hd not in images:
                images.append(hd)
        if len(images) >= 14:
            break

    if not any([found_vin, year, make, model, bid, acv, doc_type, images]):
        return None

    details = [
        {"label": "Лот / Stock", "value": str(data.get("lotNumber") or lot_number)},
        {"label": "Статус продажу", "value": sale_status},
        {"label": "Порт доставки", "value": port},
        {"label": "Сублот", "value": "YES" if data.get("sublot") is True else ("NO" if data.get("sublot") is False else "")},
        {"label": "Документи / Title", "value": doc_type},
        {"label": "Пошкодження", "value": str(data.get("damagePrimary") or "")},
        {"label": "Пробіг", "value": str(data.get("odometer") or "")},
        {"label": "КПП", "value": str(data.get("transmission") or "")},
        {"label": "Привід", "value": str(data.get("driveType") or "")},
        {"label": "Колір", "value": str(data.get("color") or "")},
    ]
    return {
        "auction": str(payload.get("auc") or auction).upper(),
        "lot_number": str(data.get("lotNumber") or lot_number),
        "title": " ".join(x for x in (str(year or ""), make, model) if x).upper() or f"{auction} #{lot_number}",
        "year": year,
        "make": make,
        "model": model,
        "vin": found_vin,
        "engine": _fuel_to_engine(fuel_raw) if fuel_raw else "",
        "fuel_raw": fuel_raw,
        "volume": volume,
        "state": state,
        "region": "CA" if state in CA_PROVINCES else "US",
        "bid": bid,
        "acv": acv,
        "delivery_cost": shipping_cost,
        "sale_status": sale_status,
        "doc_type": doc_type,
        "seller": seller,
        "image_url": images[0] if images else "",
        "images": images,
        "details": [d for d in details if d["value"]],
        "found_in_archive": False,
    }


def _parse_html_lot(html: str, base: dict[str, str], source_url: str) -> dict[str, Any]:
    title_m = re.search(r"<title[^>]*>([^<]+)</title>", html, re.I)
    raw_title = re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else ""
    vin_m = VIN_RE.search(html)
    vin = vin_m.group(0) if vin_m else ""
    images = _extract_images_from_html(html, source_url)

    year = int(base["year"]) if base.get("year") else None
    if not year:
        ym = re.search(r"\b(19|20)\d{2}\b", raw_title)
        if ym:
            year = int(ym.group(0))

    state = base.get("state") or _extract_state_from_text(raw_title)
    volume = _parse_volume(html)
    fuel_raw = ""
    for fm in (r"Fuel\s*Type[:\s<>/a-z-]+([A-Za-z /]+)", r"Вид\s*палива[:\s<>/a-z-]+([А-Яа-яA-Za-z /]+)"):
        m = re.search(fm, html, re.I)
        if m:
            fuel_raw = re.sub(r"<[^>]+>", "", m.group(1)).strip()
            break

    bid = 0.0
    for pm in (r"(?:Current\s*Bid|Buy\s*It\s*Now|Sold\s*Price)[:\s$]*([0-9,]+)", r"\$([1-9][0-9,]{2,5})"):
        m = re.search(pm, html, re.I)
        if m:
            bid = _parse_price(m.group(1))
            if bid > 0:
                break

    details = []
    if base.get("lot_number"):
        details.append({"label": "Лот / Stock", "value": base["lot_number"]})
    if state:
        details.append({"label": "Майданчик / Локація", "value": f"{state} ({STATE_NAMES.get(state, state)})"})
    if fuel_raw:
        details.append({"label": "Паливо (аукціон)", "value": fuel_raw})

    return {
        "auction": base.get("auction") or "Unknown",
        "lot_number": base.get("lot_number") or "",
        "title": base.get("title") or raw_title.upper(),
        "year": year,
        "make": base.get("make") or "",
        "model": base.get("model") or "",
        "vin": vin,
        "engine": _fuel_to_engine(fuel_raw) if fuel_raw else "gasoline",
        "fuel_raw": fuel_raw,
        "volume": volume,
        "state": state,
        "region": "CA" if state in CA_PROVINCES else "US",
        "bid": bid,
        "acv": bid,
        "delivery_cost": 0.0,
        "sale_status": "",
        "doc_type": "",
        "seller": "",
        "image_url": images[0] if images else "",
        "images": images,
        "details": details,
        "found_in_archive": False,
    }


async def _fetch_html(client: httpx.AsyncClient, url: str) -> tuple[str, str, dict[str, Any]]:
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    cookie = await _get_iaai_cookie(client, force_login=False) if "iaai" in url.lower() else ""
    if cookie:
        headers["Cookie"] = cookie

    diag: dict[str, Any] = {
        "direct_status": None,
        "scraper_status": None,
        "scraper_blocked": False,
    }
    reason = "no_data"
    try:
        resp = await client.get(url, headers=headers, follow_redirects=True, timeout=12.0)
        diag["direct_status"] = resp.status_code
        if resp.status_code == 200 and len(resp.text) > 500:
            if _is_auth_or_block_html(resp.text, str(resp.url)):
                if "iaai" in url.lower() and IAAI_USER and IAAI_PASSWORD:
                    fresh_cookie = await _get_iaai_cookie(client, force_login=True)
                    if fresh_cookie and fresh_cookie != cookie:
                        retry_resp = await client.get(
                            url,
                            headers={**headers, "Cookie": fresh_cookie},
                            follow_redirects=True,
                            timeout=12.0,
                        )
                        diag["direct_status"] = retry_resp.status_code
                        if retry_resp.status_code == 200 and not _is_auth_or_block_html(retry_resp.text, str(retry_resp.url)):
                            return retry_resp.text, "", diag
                reason = "blocked"
            else:
                return resp.text, "", diag
        else:
            reason = "blocked" if resp.status_code in (401, 403, 429, 503) else f"http_{resp.status_code}"
    except httpx.HTTPError:
        reason = "network_error"

    if SCRAPER_API_KEY:
        params: dict[str, str] = {
            "api_key": SCRAPER_API_KEY,
            "url": url,
            "country_code": "us",
        }
        if SCRAPER_API_RENDER:
            params["render"] = "true"
        if SCRAPER_API_PREMIUM:
            params["premium"] = "true"
        timeout = 35.0 if SCRAPER_API_RENDER else 20.0
        try:
            resp = await client.get("https://api.scraperapi.com/", params=params, timeout=timeout)
            diag["scraper_status"] = resp.status_code
            if resp.status_code == 200 and len(resp.text) > 500:
                if _is_auth_or_block_html(resp.text, url):
                    diag["scraper_blocked"] = True
                    reason = "blocked"
                else:
                    return resp.text, "", diag
            elif resp.status_code in (401, 403, 429, 503):
                diag["scraper_blocked"] = True
                reason = "blocked"
        except httpx.HTTPError:
            diag["scraper_status"] = "timeout_or_error"

    return "", reason, diag


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/scan-lot")
async def scan_lot(req: ScanRequest) -> dict[str, Any]:
    url = _normalize_url(req.url)
    base = _detect_auction_and_lot(url)

    async with httpx.AsyncClient() as client:
        hist = await _fetch_auction_history(client, base["auction"], base["lot_number"], url=url)
        if hist and (hist.get("images") or hist.get("vin")):
            hist["parsed_ok"] = True
            hist["reason"] = ""
            hist["message"] = "Дані та фото лоту підтягнуто." if hist.get("images") else "Дані лоту підтягнуто."
            return hist

        html, reason, diag = await _fetch_html(client, url)
        if html:
            parsed = _parse_html_lot(html, base, url)
        else:
            parsed = {
                "auction": base["auction"],
                "lot_number": base["lot_number"],
                "title": base["title"],
                "year": int(base["year"]) if base["year"] else None,
                "make": base["make"],
                "model": base["model"],
                "vin": "",
                "engine": "gasoline",
                "fuel_raw": "",
                "volume": 0.0,
                "state": base["state"],
                "region": base["region"],
                "bid": 0.0,
                "acv": 0.0,
                "delivery_cost": 0.0,
                "sale_status": "",
                "doc_type": "",
                "seller": "",
                "image_url": "",
                "images": [],
                "details": [],
                "found_in_archive": False,
            }

        if hist:
            for k, v in hist.items():
                if v:
                    parsed[k] = v

        has_useful = bool(parsed.get("vin") or parsed.get("images") or parsed.get("bid") or base.get("title"))
        parsed["parsed_ok"] = bool(parsed.get("vin") or parsed.get("images") or parsed.get("bid"))
        parsed["reason"] = "" if parsed["parsed_ok"] else (reason or "no_data")
        parsed["debug_reason"] = {
            "history_api_configured": bool(HISTORY_API_URL),
            "cookie_configured": bool(IAAI_COOKIE or _SESSION_COOKIE_CACHE.get("cookie")),
            "scraper_api_configured": bool(SCRAPER_API_KEY),
            "scraper_render": SCRAPER_API_RENDER,
            "scraper_premium": SCRAPER_API_PREMIUM,
            "html_reason": reason,
            **diag,
        }
        if parsed.get("images"):
            parsed["message"] = "Дані та фото лоту підтягнуто."
        elif reason == "blocked":
            parsed["message"] = "Аукціон вимагає вхід або заблокував запит — перевірте дані вручну."
        elif has_useful:
            parsed["message"] = "Дані лоту підтягнуто, але аукціон не повернув фото."
        else:
            parsed["message"] = "Не вдалося отримати дані лоту з аукціону."
        return parsed


@app.get("/api/lot-media")
async def lot_media(
    lot: str = Query(default=""),
    vin: str = Query(default=""),
    q: str = Query(default=""),
) -> dict[str, Any]:
    clean_vin = vin.strip().upper()
    if clean_vin and not VIN_RE.fullmatch(clean_vin):
        clean_vin = ""

    async with httpx.AsyncClient() as client:
        hist = await _fetch_auction_history(client, "Unknown", lot.strip(), vin=clean_vin)
        if hist and hist.get("images"):
            return {"images": hist["images"], "vin": hist.get("vin") or clean_vin}

        for candidate_url in (
            f"https://iaai24.com/VehicleDetail/{lot.strip()}~US" if lot.strip().isdigit() else "",
            f"https://www.iaai.com/VehicleDetail/{lot.strip()}" if lot.strip().isdigit() else "",
        ):
            if not candidate_url:
                continue
            html, reason, _ = await _fetch_html(client, candidate_url)
            if html and reason != "blocked":
                imgs = _extract_images_from_html(html, candidate_url)
                if imgs:
                    return {"images": imgs, "vin": clean_vin}

    return {"images": [], "vin": clean_vin}


@app.get("/api/proxy-image")
async def proxy_image(url: str = Query(...)) -> Response:
    target = unquote(url).strip()
    if not re.match(r"^https?://", target, re.I):
        raise HTTPException(status_code=400, detail="Invalid URL")

    parsed = urlparse(target)
    host = parsed.netloc.lower()
    allowed_hosts = ("r2.dev", "iaai.com", "iaai24.com", "copart.com", "vis.iaai.com", "cs.copart.com")
    if not any(host == h or host.endswith("." + h) for h in allowed_hosts):
        raise HTTPException(status_code=403, detail="Host not allowed")

    headers = {
        "User-Agent": UA,
        "Referer": f"{parsed.scheme}://{parsed.netloc}/",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    if "iaai" in host:
        async with httpx.AsyncClient() as cookie_client:
            cookie = await _get_iaai_cookie(cookie_client, force_login=False)
        if cookie:
            headers["Cookie"] = cookie

    async with httpx.AsyncClient() as client:
        try:
            resp = await client.get(target, headers=headers, follow_redirects=True, timeout=12.0)
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    if resp.status_code != 200 or not resp.content:
        raise HTTPException(status_code=resp.status_code or 502, detail="Failed to fetch image")

    content_type = resp.headers.get("content-type", "image/jpeg").split(";")[0].strip()
    if not content_type.startswith("image/"):
        content_type = "image/jpeg"

    return Response(
        content=resp.content,
        media_type=content_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )
