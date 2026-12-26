import json
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "static" if (BASE_DIR / "static").is_dir() else BASE_DIR
WEB_FILES = {"index.html", "app.js", "calc.js", "styles.css", "logo.png"}


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    return [x.strip() for x in raw.split(",") if x.strip()]


ALLOWED_ORIGINS = _env_list("ALLOWED_ORIGINS", ["*"])
SCRAPER_API_KEY = os.getenv("SCRAPER_API_KEY", "").strip()
SCRAPER_PARAMS = os.getenv("SCRAPER_PARAMS", "country_code=us").strip()
PROXY_URL = os.getenv("PROXY_URL", "").strip() or None
ENABLE_DEBUG = os.getenv("ENABLE_DEBUG") == "1"

HISTORY_API_URL = os.getenv("AUCTION_HISTORY_API_URL", "").strip()
HISTORY_API_KEY = os.getenv("AUCTION_HISTORY_API_KEY", "").strip()


def _sanitize_cookie(raw: str) -> str:
    cleaned = re.sub(r"[\r\n]+", " ", (raw or "").strip())
    return "".join(ch for ch in cleaned if 32 <= ord(ch) < 127).strip()


IAAI_COOKIE = _sanitize_cookie(os.getenv("IAAI_COOKIE", ""))

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

US_STATES = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
)
CA_PROVINCES = set("ON QC BC AB MB NS SK NB NL PE".split())
KNOWN_STATES = US_STATES | CA_PROVINCES

STATE_NAME_TO_CODE = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "florida": "FL", "georgia": "GA",
    "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA",
    "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS", "missouri": "MO",
    "montana": "MT", "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH",
    "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT",
    "virginia": "VA", "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    "district of columbia": "DC", "ontario": "ON", "quebec": "QC", "british columbia": "BC",
    "alberta": "AB", "manitoba": "MB", "nova scotia": "NS", "saskatchewan": "SK",
    "new brunswick": "NB", "newfoundland": "NL", "prince edward island": "PE",
}

BAD_URL_PATTERNS = re.compile(
    r"(^|/|_|-)(logo|icon|sprite|avatar|banner|badge|watermark|placeholder|blank|spacer|favicon|thumb_blank|no-image|nophoto|alien|emoji|clipart|cartoon|disney|anime|movie|wallpaper|meme|accredited|business|bbb|chromedata)(/|_|-|\.|\?|$)",
    re.I,
)
BLOCKED_IMAGE_HOSTS = (
    "bing.com", "microsoft.com", "duckduckgo.com", "gstatic.com", "doubleclick", "w3.org",
    "vecteezy.com", "pinterest.com", "pinimg.com", "pixabay.com", "clipart-library.com",
    "nicepng.com", "stickpng.com", "simpsonswiki.com", "emojiterra.com", "yaytext.com",
    "pngimg.com", "vectorkhazana.com", "tiktok.com", "instagram.com", "facebook.com",
    "fandom.com", "wikia.com", "bbb.org", "imdb.com", "gettyimages.com", "shutterstock.com",
)
AUCTION_IMAGE_HINTS = re.compile(
    r"(iaai|copart|vis\.|cs\.|bid\.cars|stat\.vin|poctra|autoastat|auction|vehicle|lot|car|img|photo|image)",
    re.I,
)
VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$", re.I)
VIN_IN_TEXT_RE = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b")
MASKED_VIN_RE = re.compile(r"\b[A-HJ-NPR-Z0-9]{4,14}\*{2,10}[A-HJ-NPR-Z0-9*]*\b")
DOC_PATTERNS = re.compile(
    r"\b(clean\s+title|salvage\s+title|salvage|non-?repairable|certificate\s+of\s+destruction|destruction|bill\s+of\s+sale|parts\s+only|junk|rebuilt|flood|lien)\b",
    re.I,
)

app = FastAPI(title="AutoShine Import API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=ALLOWED_ORIGINS != ["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


class ScanRequest(BaseModel):
    url: str


_CACHE: dict[str, tuple[float, Any]] = {}
CACHE_TTL = 900
NOT_FOUND_TTL = 60
VIN_DECODE_TTL = 86400
CACHE_MAX = 256
SCAN_BUDGET_SEC = 20.0


def _cache_get(key: str) -> Any:
    hit = _CACHE.get(key)
    if hit and time.time() < hit[0]:
        return hit[1]
    _CACHE.pop(key, None)
    return None


def _cache_put_ttl(key: str, value: Any, ttl: int) -> None:
    if len(_CACHE) >= CACHE_MAX:
        _CACHE.pop(min(_CACHE, key=lambda k: _CACHE[k][0]), None)
    _CACHE[key] = (time.time() + ttl, value)


def _cache_put(key: str, value: Any) -> None:
    _cache_put_ttl(key, value, CACHE_TTL)


def _normalize_incoming_url(raw_url: str) -> str:
    s = (raw_url or "").strip()
    if not s:
        return ""
    return re.sub(r"/VehilceDetail/", "/VehicleDetail/", s, flags=re.I)


def _extract_state_from_text(text: str) -> str:
    if not text:
        return ""
    m_paren = re.search(r"\(([A-Za-z\s]{2,25})\)", text)
    if m_paren:
        inner = m_paren.group(1).strip().lower()
        if inner.upper() in KNOWN_STATES:
            return inner.upper()
        if inner in STATE_NAME_TO_CODE:
            return STATE_NAME_TO_CODE[inner]
    m_code = re.search(r"(?:,\s*|\b)([A-Z]{2})\b", text)
    if m_code and m_code.group(1).upper() in KNOWN_STATES:
        return m_code.group(1).upper()
    low = text.lower()
    for name, code in STATE_NAME_TO_CODE.items():
        if re.search(rf"\b{re.escape(name)}\b", low):
            return code
    return ""


def _extract_doc_from_text(text: str) -> str:
    if not text:
        return ""
    m = DOC_PATTERNS.search(text)
    return m.group(0).strip() if m else ""


def _parse_price(val: Any) -> int:
    if isinstance(val, (int, float)):
        return int(val) if 0 < val < 5_000_000 else 0
    if isinstance(val, str):
        nums = re.findall(r"\d[\d,]*(?:\.\d+)?", val)
        if nums:
            try:
                n = float(nums[0].replace(",", ""))
                return int(n) if 0 < n < 5_000_000 else 0
            except ValueError:
                return 0
    return 0


def _extract_lot_info_from_url(url: str) -> dict[str, Any]:
    clean_url = _normalize_incoming_url(url)
    parsed = urlparse(clean_url.strip())
    host = parsed.netloc.lower()
    path = parsed.path

    if "copart" in host:
        auction = "Copart"
    elif "iaai" in host:
        auction = "IAAI"
    else:
        auction = "Auction"
    domain = "copart.ca" if host.endswith("copart.ca") else "copart.com"

    m = (
        re.search(r"/lot/(\d+)", path)
        or re.search(r"/VehicleDetail/(\d+)", path, re.I)
        or re.search(r"~(\d{6,10})~", path)
        or re.search(r"/(\d{6,10})(?:[-_/]|$)", path)
        or re.search(r"(\d{7,10})", path)
    )
    lot_number = m.group(1) if m else ""

    ignored = {"lot", "vehicledetail", "catalog", "cars", "auto", "ps", "us", "ca"}
    slugs = [
        p
        for p in path.split("/")
        if p and not re.fullmatch(r"\d+(?:[-_][A-Za-z0-9]+|~\w+)?", p) and p.lower() not in ignored
    ]
    words = (
        re.sub(r"\.html?$", "", slugs[-1], flags=re.I).replace("_", "-").split("-")
        if slugs
        else []
    )
    words = [w for w in words if w and "~" not in w and not re.fullmatch(r"\d{5,8}", w)]

    year = None
    yi = next((i for i, w in enumerate(words) if re.fullmatch(r"(199\d|20[0-2]\d)", w)), -1)
    if yi >= 0:
        year = int(words[yi])

    state = ""
    for i in range(len(words) - 2, max(yi, 0), -1):
        if len(words[i]) == 2 and words[i].upper() in KNOWN_STATES:
            state = words[i].upper()
            break

    title_words = words[yi:] if yi >= 0 else words
    if state:
        cut = next((i for i, w in enumerate(title_words) if w.upper() == state), -1)
        if cut > 0:
            title_words = title_words[:cut]
    return {
        "auction": auction,
        "domain": domain,
        "lot_number": lot_number,
        "title": " ".join(title_words).upper(),
        "year": year,
        "state": state,
        "clean_url": clean_url,
    }


def _client(total_timeout: float = 12.0) -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(total_timeout, connect=4.0),
        "follow_redirects": True,
        "max_redirects": 5,
    }
    if PROXY_URL:
        kwargs["proxy"] = PROXY_URL
    return httpx.AsyncClient(**kwargs)


async def _get(
    client: httpx.AsyncClient,
    url: str,
    referer: str,
    timeout: float = 6.0,
    render: bool = False,
    use_iaai_auth: bool = False,
) -> httpx.Response:
    cookie_header = IAAI_COOKIE if use_iaai_auth else ""
    is_iaai24 = "iaai24.com" in urlparse(url).netloc.lower()

    if SCRAPER_API_KEY:
        extra = SCRAPER_PARAMS
        if render and "render=" not in extra:
            extra = f"{extra}&render=true" if extra else "render=true"
        if cookie_header and is_iaai24 and "keep_headers=" not in extra:
            extra = f"{extra}&keep_headers=true" if extra else "keep_headers=true"
        wrapped = (
            f"https://api.scraperapi.com/?api_key={SCRAPER_API_KEY}"
            f"&url={quote(url, safe='')}"
            f"{'&' + extra if extra else ''}"
        )
        headers = {"Cookie": cookie_header} if (cookie_header and is_iaai24) else {}
        return await client.get(wrapped, headers=headers, timeout=max(timeout, 12.0))

    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": referer,
    }
    if cookie_header:
        headers["Cookie"] = cookie_header
    return await client.get(url, headers=headers, timeout=timeout)


def _pick(d: dict[str, Any], *keys: str) -> str:
    for k in keys:
        v = d.get(k)
        if v not in (None, "", [], {}):
            return str(v).strip()
    return ""


def _yes_no(v: Any) -> str:
    if isinstance(v, bool):
        return "YES" if v else "NO"
    s = str(v or "").strip().upper()
    return {"TRUE": "YES", "FALSE": "NO", "Y": "YES", "N": "NO", "1": "YES", "0": "NO"}.get(s, s)


def _parse_volume(text: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*L\b", text, re.I)
    if m:
        val = float(m.group(1))
        return val if 0.5 <= val <= 10.0 else 0.0
    m = re.search(r"\b(\d{3,4})\s*(?:cc|cm3)\b", text, re.I)
    if m:
        val = round(int(m.group(1)) / 1000, 1)
        return val if 0.5 <= val <= 10.0 else 0.0
    return 0.0


def _fuel_to_engine(ft: str) -> str:
    u = (ft or "").upper().strip()
    if not u:
        return ""
    if "DIESEL" in u:
        return "diesel"
    if "ELECTRIC" in u or re.search(r"\bEV\b", u):
        return "electric"
    if "HYBRID" in u or "PHEV" in u:
        return "hybrid"
    if "GAS" in u or "PETROL" in u or "FLEX" in u:
        return "gasoline"
    return "gasoline"


def _is_valid_image_url(raw: str) -> bool:
    if not raw or any(tok in raw for tok in ('"', "'", "&quot;", "murl", " ", "\n", "\r")):
        return False
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    host_l = parsed.netloc.lower()
    if host_l in ("localhost", "127.0.0.1", "0.0.0.0") or host_l.endswith(".local"):
        return False
    if any(skip in host_l for skip in BLOCKED_IMAGE_HOSTS):
        return False
    path_lower = f"{host_l}{parsed.path}".lower()
    if BAD_URL_PATTERNS.search(path_lower):
        return False
    if re.search(r"\.(svg|gif|ico|mp4|webm|m3u8|php|html|htm)(\?|$)", path_lower):
        return False
    return True


def _normalize_photo_candidate(raw: Any, base_url: str) -> str:
    if not isinstance(raw, str):
        return ""
    s = unquote(raw).strip()
    if not s or s.startswith("data:image/"):
        return ""
    if s.startswith("//"):
        s = f"https:{s}"
    elif s.startswith("/") and not s.startswith("//"):
        s = urljoin(base_url, s)
    return s if _is_valid_image_url(s) else ""


def _best_image_url(u: str) -> str:
    return re.sub(
        r"(_ful|_thb|_mid|_sm|_xs)\.(jpg|jpeg|png|webp)(\?.*)?$",
        r"_hd.\2\3",
        u,
        flags=re.I,
    )


def _extract_vin_from_text(text: str) -> tuple[str, str]:
    if not text:
        return "", ""
    cleaned = re.sub(r"[^A-Za-z0-9*]", " ", text.upper())
    m_full = VIN_IN_TEXT_RE.search(cleaned)
    if m_full:
        return m_full.group(0), ""
    m_mask = MASKED_VIN_RE.search(cleaned)
    if m_mask:
        return "", m_mask.group(0)
    return "", ""


def _collect_from_images_list(lists: dict[str, Any], base_url: str) -> list[str]:
    out: list[str] = []
    priority_keys = [k for k in lists.keys() if re.search(r"high|full|lot|image|thumb", k, re.I)]
    other_keys = [k for k in lists.keys() if k not in priority_keys]

    for key in priority_keys + other_keys:
        val = lists.get(key)
        items = val if isinstance(val, list) else [val]
        for item in items:
            raw = ""
            if isinstance(item, dict):
                for fk in ("url", "link", "fullUrl", "imageUrl", "hdUrl", "src", "path", "thumbUrl"):
                    if isinstance(item.get(fk), str) and item.get(fk).strip():
                        raw = item[fk].strip()
                        break
            elif isinstance(item, str):
                raw = item.strip()
            norm = _normalize_photo_candidate(raw, base_url)
            if not norm:
                continue
            hd = _best_image_url(norm)
            if hd not in out:
                out.append(hd)
            if norm not in out and len(out) < 24:
                out.append(norm)
    return out


def _collect_from_lot_fields(lot: dict[str, Any], base_url: str) -> list[str]:
    out: list[str] = []
    stack: list[Any] = [lot]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            norm = _normalize_photo_candidate(cur, base_url)
            if norm and re.search(r"\.(jpg|jpeg|png|webp)(\?|$)|copart|iaai|vis\.|cs\.|images\.", norm, re.I):
                hd = _best_image_url(norm)
                if hd not in out:
                    out.append(hd)
                if norm not in out and len(out) < 24:
                    out.append(norm)
        elif isinstance(cur, list):
            stack.extend(cur)
        elif isinstance(cur, dict):
            stack.extend(cur.values())
    return out


async def _fetch_copart(client: httpx.AsyncClient, lot_id: str, domain: str) -> tuple[dict[str, Any] | None, str]:
    base_url = f"https://{domain}" if domain.startswith("www.") else f"https://www.{domain}"
    referer = f"{base_url}/lot/{lot_id}"
    try:
        resp = await _get(client, f"{base_url}/public/data/lotdetails/solr/{lot_id}", referer, timeout=6.5)
    except httpx.HTTPError:
        return None, "error"
    if resp.status_code in (401, 403, 429):
        return None, "blocked"
    if resp.status_code != 200:
        return None, "error"
    try:
        lot = ((resp.json().get("data") or {}).get("lotDetails")) or None
    except ValueError:
        return None, "blocked"
    if not lot:
        return None, "not_found"

    images: list[str] = []
    for region_code in (("CAN", "USA") if domain.endswith(".ca") else ("USA", "CAN")):
        try:
            img_resp = await _get(
                client,
                f"{base_url}/public/data/lotdetails/solr/lotImages/{lot_id}/{region_code}",
                referer,
                timeout=5.0,
            )
            if img_resp.status_code == 200:
                payload_data = img_resp.json().get("data") or {}
                lists = payload_data.get("imagesList") or {}
                if isinstance(lists, dict):
                    images = _collect_from_images_list(lists, base_url)
                if not images:
                    images = _collect_from_lot_fields(payload_data, base_url)
                if images:
                    break
        except (httpx.HTTPError, ValueError):
            continue

    if not images and isinstance(lot, dict):
        images = _collect_from_lot_fields(lot, base_url)

    return {"lot": lot, "images": images[:14]}, ""


def _normalize_copart(raw: dict[str, Any], lot_id: str, domain: str) -> dict[str, Any]:
    d = raw["lot"]
    yard = _pick(d, "yn", "syn")
    state = yard.split("-")[0].strip().upper() if yard else ""
    if state not in KNOWN_STATES:
        state = ""

    engine_text = _pick(d, "egn", "engn")
    fuel_text = _pick(d, "ft")
    year_s = _pick(d, "lcy", "y")
    seller = _pick(d, "scn", "sn")
    seller_type = _pick(d, "sellerType", "slt") or ("Дилер" if re.search(r"dealer", seller, re.I) else "")
    sale_status = _pick(d, "ess", "lotStatus", "ts")
    doc_type = _pick(d, "tgd", "td")
    bid = _parse_price(_pick(d, "hb", "bnp"))

    details = [
        {"label": "Документи / Title", "value": doc_type},
        {"label": "Статус продажу", "value": sale_status},
        {"label": "Сублот", "value": _yes_no(d.get("sublot", d.get("sbl")))},
        {"label": "Продавець", "value": seller_type or seller},
        {"label": "Пробіг", "value": " ".join(x for x in (_pick(d, "orr"), _pick(d, "ord")) if x)},
        {"label": "Основне пошкодження", "value": _pick(d, "dd")},
        {"label": "Додаткове пошкодження", "value": _pick(d, "sdd")},
        {"label": "Ключі", "value": _yes_no(d.get("hk"))},
        {"label": "Привід", "value": _pick(d, "drv")},
        {"label": "КПП", "value": _pick(d, "tmtp")},
        {"label": "Колір", "value": _pick(d, "clr")},
        {"label": "Майданчик", "value": yard},
    ]
    return {
        "auction": "Copart",
        "lot_number": _pick(d, "ln") or lot_id,
        "title": _pick(d, "ld"),
        "year": int(year_s) if year_s.isdigit() else None,
        "make": _pick(d, "mkn"),
        "model": _pick(d, "lm"),
        "vin": _pick(d, "fv", "vin"),
        "engine": _fuel_to_engine(fuel_text) if fuel_text else "",
        "fuel_raw": fuel_text,
        "volume": _parse_volume(engine_text),
        "state": state,
        "region": "CA" if domain.endswith(".ca") or state in CA_PROVINCES else "US",
        "bid": bid,
        "acv": 0,
        "sale_status": sale_status,
        "doc_type": doc_type,
        "seller": seller,
        "seller_type": seller_type,
        "primary_damage": _pick(d, "dd"),
        "secondary_damage": _pick(d, "sdd"),
        "image_url": raw["images"][0] if raw["images"] else "",
        "images": raw["images"][:14],
        "details": [x for x in details if x["value"]],
    }


def _deep_find(node: Any, *names: str) -> Any:
    wanted = {n.lower() for n in names}
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k.lower() in wanted and v not in (None, "", [], {}):
                    return v
                stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return None


def _extract_json_blobs(soup: BeautifulSoup) -> list[Any]:
    blobs: list[Any] = []
    for sc in soup.find_all("script"):
        raw = sc.string if sc.string else sc.get_text()
        if not raw or len(raw) < 4:
            continue
        txt = raw.strip()
        if sc.get("id") in ("ProductDetailsVM", "__NEXT_DATA__") or (sc.get("type") or "").lower() == "application/json":
            try:
                blobs.append(json.loads(txt))
                continue
            except ValueError:
                pass
        for m in re.finditer(r"\{[^{}]{20,}\}", txt):
            snippet = m.group(0)
            if any(k in snippet.lower() for k in ("vin", "year", "make", "model", "odometer", "bid", "state", "stock", "title", "fuel")):
                try:
                    blobs.append(json.loads(snippet))
                except ValueError:
                    continue
    return blobs


def _extract_label_value_pairs(soup: BeautifulSoup) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for row in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in row.find_all(["th", "td"])]
        if len(cells) >= 2 and cells[0] and cells[1]:
            pairs[cells[0].lower()] = cells[1]
    for container in soup.find_all(["dl", "div", "li"]):
        labels = container.find_all(["dt", "label"], recursive=False)
        for lbl in labels:
            nxt = lbl.find_next_sibling()
            if nxt:
                k = lbl.get_text(" ", strip=True).rstrip(":").lower()
                v = nxt.get_text(" ", strip=True)
                if k and v and len(k) < 50:
                    pairs.setdefault(k, v)
    return pairs


def _parse_iaai_html(html_text: str, base_url: str, lot_number: str = "", is_archive: bool = False) -> dict[str, Any] | None:
    if not html_text or len(html_text) < 300:
        return None
    upper_html = html_text.upper()
    is_not_found_view = "DETAILSNOTFOUNDVIEW" in upper_html or "VEHICLE NOT FOUND" in upper_html

    soup = BeautifulSoup(html_text, "html.parser")
    blobs = _extract_json_blobs(soup)
    kv = _extract_label_value_pairs(soup)

    vin = ""
    masked_vin = ""
    year = None
    make = ""
    model = ""
    odometer = ""
    bid = 0
    acv = 0
    state = ""
    location_text = ""
    fuel_raw = ""
    volume = 0.0
    primary_damage = ""
    secondary_damage = ""
    doc_type = ""
    seller = ""

    for attr_name in ("data-vin", "data-vehicle-vin"):
        node = soup.find(attrs={attr_name: True})
        if node and not vin:
            f_vin, m_vin = _extract_vin_from_text(str(node.get(attr_name) or ""))
            if f_vin:
                vin = f_vin
            elif m_vin and not masked_vin:
                masked_vin = m_vin

    for blob in blobs:
        if not vin:
            v_cand = _deep_find(blob, "VIN", "vin", "vinCode", "vin_code")
            if isinstance(v_cand, str):
                f_vin, m_vin = _extract_vin_from_text(v_cand)
                if f_vin:
                    vin = f_vin
                elif m_vin and not masked_vin:
                    masked_vin = m_vin
        if year is None:
            y_cand = _deep_find(blob, "Year", "year", "modelYear", "model_year")
            if y_cand is not None and re.fullmatch(r"(199\d|20[0-2]\d)", str(y_cand).strip()):
                year = int(str(y_cand).strip())
        if not make:
            m_cand = _deep_find(blob, "Make", "make")
            if isinstance(m_cand, str) and m_cand.strip():
                make = m_cand.strip()
        if not model:
            md_cand = _deep_find(blob, "Model", "model")
            if isinstance(md_cand, str) and md_cand.strip():
                model = md_cand.strip()
        if not odometer:
            od_cand = _deep_find(blob, "Odometer", "OdometerReading", "odometer")
            if isinstance(od_cand, (str, int, float)) and str(od_cand).strip():
                odometer = str(od_cand).strip()
        if not bid:
            b_cand = _deep_find(blob, "SoldPrice", "FinalBid", "CurrentBid", "HighBid", "BidAmount", "BuyNowPrice", "bid", "price")
            p = _parse_price(b_cand)
            if p > 0:
                bid = p
        if not acv:
            acv_cand = _deep_find(blob, "ActualCashValue", "ACV", "acv")
            p_acv = _parse_price(acv_cand)
            if p_acv > 0:
                acv = p_acv
        if not location_text:
            loc_cand = _deep_find(blob, "Location", "location", "BranchName", "SaleLocation", "YardName")
            if isinstance(loc_cand, str) and loc_cand.strip():
                location_text = loc_cand.strip()
        if not state:
            st_cand = _deep_find(blob, "State", "state", "StateCode", "LocationState", "YardState")
            if isinstance(st_cand, str):
                extracted = _extract_state_from_text(st_cand)
                if extracted:
                    state = extracted
        if not fuel_raw:
            f_cand = _deep_find(blob, "FuelType", "Fuel", "fuel_type", "fuel")
            if isinstance(f_cand, str) and f_cand.strip():
                fuel_raw = f_cand.strip()
        if volume <= 0:
            eng_cand = _deep_find(blob, "Engine", "EngineDescription", "engine", "Displacement")
            if isinstance(eng_cand, str) and eng_cand.strip():
                volume = _parse_volume(eng_cand)
        if not primary_damage:
            pd_cand = _deep_find(blob, "PrimaryDamage", "primary_damage", "Damage")
            if isinstance(pd_cand, str) and pd_cand.strip():
                primary_damage = pd_cand.strip()
        if not secondary_damage:
            sd_cand = _deep_find(blob, "SecondaryDamage", "secondary_damage")
            if isinstance(sd_cand, str) and sd_cand.strip():
                secondary_damage = sd_cand.strip()
        if not doc_type:
            dt_cand = _deep_find(blob, "Title", "TitleDoc", "TitleType", "LossType", "doc_type")
            if isinstance(dt_cand, str) and dt_cand.strip():
                doc_type = dt_cand.strip()
        if not seller:
            s_cand = _deep_find(blob, "Seller", "SellerName", "Consignor", "seller")
            if isinstance(s_cand, str) and s_cand.strip():
                seller = s_cand.strip()

    for k, v in kv.items():
        if not vin and "vin" in k:
            f_vin, m_vin = _extract_vin_from_text(v)
            if f_vin:
                vin = f_vin
            elif m_vin and not masked_vin:
                masked_vin = m_vin
        if not fuel_raw and ("fuel type" in k or k == "fuel"):
            fuel_raw = v
        if not doc_type and ("title/sale doc" in k or "title" in k):
            doc_type = v
        if not seller and "seller" in k:
            seller = v
        if not odometer and "odometer" in k:
            odometer = v
        if not primary_damage and ("primary damage" in k or "loss" in k):
            primary_damage = v
        if not location_text and ("selling branch" in k or "location" in k):
            location_text = v
        if not acv and "actual cash value" in k:
            acv = _parse_price(v)
        if volume <= 0 and "engine" in k:
            volume = _parse_volume(v)

    h1 = soup.find(["h1", "h2"])
    h1_text = h1.get_text(" ", strip=True) if h1 else ""
    if year is None and h1_text:
        ym = re.search(r"\b(199\d|20[0-2]\d)\b", h1_text)
        if ym:
            year = int(ym.group(1))

    page_text = soup.get_text(" ", strip=True)
    if not vin:
        vin_lbl_match = re.search(r"VIN\s*(?:\([^)]*\))?\s*[:#]?\s*([A-HJ-NPR-Z0-9*]{11,17})", page_text, re.I)
        if vin_lbl_match:
            f_vin, m_vin = _extract_vin_from_text(vin_lbl_match.group(1))
            if f_vin:
                vin = f_vin
            elif m_vin and not masked_vin:
                masked_vin = m_vin
    if not vin:
        f_vin, m_vin = _extract_vin_from_text(page_text)
        if f_vin:
            vin = f_vin
        elif m_vin and not masked_vin:
            masked_vin = m_vin

    if not fuel_raw:
        fm = re.search(r"Fuel\s*Type[:\s]+([A-Za-z0-9\s/-]{2,25})", page_text, re.I)
        if fm:
            fuel_raw = fm.group(1).strip()
    if not doc_type:
        doc_type = _extract_doc_from_text(page_text)
    if not state and location_text:
        state = _extract_state_from_text(location_text)
    if not volume and page_text:
        volume = _parse_volume(page_text)

    if not acv:
        am = re.search(r"Actual\s*Cash\s*Value[:\s]*\$?\s*([\d,]+(?:\.\d+)?)", page_text, re.I)
        if am:
            acv = _parse_price(am.group(1))
    if not bid:
        pm = re.search(r"(?:Sold\s*(?:For|Price)|Final\s*Bid|Current\s*Bid|High\s*Bid|Buy\s*Now)[:\s]*\$?\s*([\d,]+(?:\.\d+)?)", page_text, re.I)
        if pm:
            bid = _parse_price(pm.group(1))

    images: list[str] = []
    for meta_prop in ("og:image", "twitter:image"):
        m_img = soup.find("meta", property=meta_prop) or soup.find("meta", attrs={"name": meta_prop})
        if m_img and m_img.get("content"):
            norm_m = _normalize_photo_candidate(str(m_img["content"]).strip(), base_url)
            if norm_m:
                hd = _best_image_url(norm_m)
                if hd not in images:
                    images.append(hd)

    for img in soup.find_all("img"):
        candidates_attr: list[str] = []
        for attr in ("data-src", "data-lazy-src", "data-original", "data-full", "src"):
            val = img.get(attr)
            if val:
                candidates_attr.append(str(val).strip())
        for srcset_attr in ("data-srcset", "srcset"):
            sval = img.get(srcset_attr)
            if sval:
                for part in str(sval).split(","):
                    cand_u = part.strip().split(" ")[0].strip()
                    if cand_u:
                        candidates_attr.append(cand_u)
        for val in candidates_attr:
            norm = _normalize_photo_candidate(val, base_url)
            if not norm:
                continue
            hd = _best_image_url(norm)
            if hd not in images:
                images.append(hd)
            if len(images) >= 14:
                break
        if len(images) >= 14:
            break

    title = " ".join(x for x in (str(year or ""), make, model) if x).upper().strip() or h1_text.upper().strip()
    if is_not_found_view and not any([vin, masked_vin, make, model, bid, acv]):
        return None
    if not any([vin, masked_vin, make, model, images, bid, acv, odometer]):
        return None

    sale_status = "Архів / Продано" if (is_archive or is_not_found_view) else ""
    details = []
    if lot_number:
        details.append({"label": "Лот / Stock", "value": lot_number})
    if sale_status:
        details.append({"label": "Статус продажу", "value": sale_status})
    if doc_type:
        details.append({"label": "Документи / Title", "value": doc_type})
    if seller:
        details.append({"label": "Продавець", "value": seller})
    if acv:
        details.append({"label": "Actual Cash Value", "value": f"${acv:,}"})
    if fuel_raw:
        details.append({"label": "Паливо (аукціон)", "value": fuel_raw})
    if masked_vin and not vin:
        details.append({"label": "VIN (частковий на аукціоні)", "value": masked_vin})
    if location_text:
        details.append({"label": "Майданчик / Локація", "value": location_text})
    if odometer:
        details.append({"label": "Пробіг", "value": odometer})
    if primary_damage:
        details.append({"label": "Основне пошкодження", "value": primary_damage})
    if secondary_damage:
        details.append({"label": "Додаткове пошкодження", "value": secondary_damage})

    return {
        "auction": "IAAI",
        "title": title,
        "year": year,
        "make": make,
        "model": model,
        "vin": vin,
        "engine": _fuel_to_engine(fuel_raw) if fuel_raw else "",
        "fuel_raw": fuel_raw,
        "volume": volume,
        "state": state,
        "region": "CA" if state in CA_PROVINCES else "US",
        "bid": bid or acv,
        "acv": acv,
        "sale_status": sale_status,
        "seller": seller,
        "primary_damage": primary_damage,
        "secondary_damage": secondary_damage,
        "doc_type": doc_type,
        "image_url": images[0] if images else "",
        "images": images[:14],
        "details": details,
        "found_in_archive": bool(is_archive or is_not_found_view),
    }


async def _fetch_iaai_archive_snippets(client: httpx.AsyncClient, lot_number: str, deadline: float) -> dict[str, Any] | None:
    if not lot_number or time.monotonic() >= deadline:
        return None
    q = f'"iaai" "{lot_number}" vin'
    urls = (
        f"https://html.duckduckgo.com/html/?q={quote(q)}",
        f"https://www.bing.com/search?q={quote(q)}",
    )
    combined_text = ""
    for search_url in urls:
        rem = deadline - time.monotonic()
        if rem < 1.5:
            break
        try:
            r = await client.get(
                search_url,
                headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
                timeout=min(4.0, rem),
            )
            if r.status_code == 200 and r.text:
                soup = BeautifulSoup(r.text, "html.parser")
                snippets = [
                    el.get_text(" ", strip=True)
                    for el in soup.select(".result__snippet, .b_caption p, li.b_algo")
                ]
                txt = " ".join(snippets) if snippets else ""
                if lot_number in txt:
                    combined_text += " " + txt
                    if VIN_IN_TEXT_RE.search(combined_text.upper()):
                        break
        except httpx.HTTPError:
            continue
    if not combined_text.strip():
        return None

    vin_m = VIN_IN_TEXT_RE.search(combined_text.upper())
    vin = vin_m.group(0) if vin_m else ""
    state = _extract_state_from_text(combined_text)
    doc_type = _extract_doc_from_text(combined_text)
    if not any([vin, doc_type]):
        return None

    details = [
        {"label": "Лот / Stock", "value": lot_number},
        {"label": "Статус продажу", "value": "Архів / Продано"},
    ]
    if doc_type:
        details.append({"label": "Документи / Title", "value": doc_type})
    return {
        "auction": "IAAI",
        "title": f"IAAI #{lot_number} (АРХІВ)",
        "vin": vin,
        "state": state,
        "region": "CA" if state in CA_PROVINCES else "US",
        "sale_status": "Архів / Продано",
        "doc_type": doc_type,
        "details": details,
        "found_in_archive": True,
    }


async def _fetch_iaai(
    client: httpx.AsyncClient,
    url: str,
    lot_number: str = "",
    deadline: float = 0.0,
) -> tuple[dict[str, Any] | None, str]:
    if deadline <= 0:
        deadline = time.monotonic() + SCAN_BUDGET_SEC
    clean_url = _normalize_incoming_url(url)
    candidate_urls: list[tuple[str, bool]] = []
    if "iaai24.com" in clean_url.lower():
        candidate_urls.append((clean_url, False))
    if lot_number:
        candidate_urls.append((f"https://www.iaai.com/VehicleDetail/{lot_number}~US", False))
        candidate_urls.append((f"https://www.iaai.com/VehicleDetail/{lot_number}~PS", True))
    elif "iaai24.com" not in clean_url.lower():
        candidate_urls.append((clean_url, False))

    last_status = 0
    for target_url, is_arch in candidate_urls[:3]:
        rem = deadline - time.monotonic()
        if rem < 1.5:
            break
        is_iaai24 = "iaai24.com" in urlparse(target_url).netloc.lower()
        use_auth = bool(IAAI_COOKIE) and (is_iaai24 or not SCRAPER_API_KEY)

        if SCRAPER_API_KEY and is_iaai24 and not is_arch:
            try:
                r_render = await _get(
                    client,
                    target_url,
                    "https://www.iaai.com/",
                    timeout=min(14.0, rem),
                    render=True,
                    use_iaai_auth=use_auth,
                )
                last_status = r_render.status_code
                if r_render.status_code == 200:
                    parsed_data = _parse_iaai_html(r_render.text, target_url, lot_number, is_archive=is_arch)
                    if parsed_data:
                        return parsed_data, ""
            except httpx.HTTPError:
                pass
            continue

        resp = None
        try:
            resp = await _get(
                client,
                target_url,
                "https://www.iaai.com/",
                timeout=min(6.0, rem),
                render=False,
                use_iaai_auth=use_auth,
            )
            last_status = resp.status_code
        except httpx.HTTPError:
            pass

        if resp is not None and resp.status_code == 200:
            parsed_data = _parse_iaai_html(resp.text, target_url, lot_number, is_archive=is_arch)
            if parsed_data:
                return parsed_data, ""

        rem = deadline - time.monotonic()
        if SCRAPER_API_KEY and not is_arch and rem >= 4.0:
            try:
                r_render = await _get(
                    client,
                    target_url,
                    "https://www.iaai.com/",
                    timeout=min(12.0, rem),
                    render=True,
                    use_iaai_auth=use_auth,
                )
                last_status = r_render.status_code
                if r_render.status_code == 200:
                    parsed_data = _parse_iaai_html(r_render.text, target_url, lot_number, is_archive=is_arch)
                    if parsed_data:
                        return parsed_data, ""
            except httpx.HTTPError:
                pass

    archive_data = await _fetch_iaai_archive_snippets(client, lot_number, deadline)
    if archive_data:
        return archive_data, ""

    if last_status in (401, 403, 429):
        return None, "blocked"
    return None, "not_found"


async def _fetch_auction_history(
    client: httpx.AsyncClient,
    auction: str,
    lot_number: str,
    vin: str = "",
) -> dict[str, Any] | None:
    if not HISTORY_API_URL or (not lot_number and not vin):
        return None
    params: dict[str, str] = {}
    if auction in ("Copart", "IAAI"):
        params["auction"] = auction.lower()
    if lot_number:
        params["lot"] = lot_number
    if vin:
        params["vin"] = vin

    headers = {"User-Agent": UA, "Accept": "application/json"}
    if HISTORY_API_KEY:
        headers["Authorization"] = f"Bearer {HISTORY_API_KEY}"
        headers["X-API-Key"] = HISTORY_API_KEY

    try:
        resp = await client.get(HISTORY_API_URL, params=params, headers=headers, timeout=6.0)
        if resp.status_code != 200:
            return None
        payload = resp.json()
    except (httpx.HTTPError, ValueError):
        return None

    data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        return None

    found_vin = str(data.get("vin") or vin or "").strip().upper()
    if not VIN_RE.fullmatch(found_vin):
        found_vin = ""

    year_val = data.get("year")
    year = int(year_val) if str(year_val or "").isdigit() else None
    make = str(data.get("make") or "").strip()
    model = str(data.get("model") or "").strip()
    fuel_raw = str(data.get("fuel") or data.get("fuel_type") or "").strip()
    volume = _parse_volume(str(data.get("engine") or data.get("displacement") or ""))
    state = _extract_state_from_text(str(data.get("state") or data.get("location") or ""))
    bid = _parse_price(data.get("sold_price") or data.get("final_bid") or data.get("bid"))
    acv = _parse_price(data.get("acv") or data.get("actual_cash_value"))
    doc_type = str(data.get("title_doc") or data.get("doc_type") or "").strip()
    seller = str(data.get("seller") or "").strip()
    sale_status = str(data.get("sale_status") or data.get("status") or "Архів / Продано").strip()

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
        {"label": "Лот / Stock", "value": lot_number},
        {"label": "Статус продажу", "value": sale_status},
        {"label": "Документи / Title", "value": doc_type},
        {"label": "Продавець", "value": seller},
        {"label": "Actual Cash Value", "value": f"${acv:,}" if acv else ""},
    ]
    return {
        "auction": auction,
        "lot_number": lot_number,
        "title": " ".join(x for x in (str(year or ""), make, model) if x).upper() or f"{auction} #{lot_number} (АРХІВ)",
        "year": year,
        "make": make,
        "model": model,
        "vin": found_vin,
        "engine": _fuel_to_engine(fuel_raw) if fuel_raw else "",
        "fuel_raw": fuel_raw,
        "volume": volume,
        "state": state,
        "region": "CA" if state in CA_PROVINCES else "US",
        "bid": bid or acv,
        "acv": acv,
        "sale_status": sale_status,
        "doc_type": doc_type,
        "seller": seller,
        "image_url": images[0] if images else "",
        "images": images,
        "details": [d for d in details if d["value"]],
        "found_in_archive": True,
    }


async def _fetch_fallback_lot_media(
    client: httpx.AsyncClient,
    lot_number: str,
    vin: str,
    query_hint: str,
    deadline: float,
) -> dict[str, Any]:
    """Резервний збір фото і VIN з публічних архівів/видачі по лоту або VIN."""
    found_vin = vin if VIN_RE.fullmatch(vin or "") else ""
    images: list[str] = []

    queries = []
    if found_vin:
        queries.append(f'"{found_vin}" (copart OR iaai OR auction OR photo)')
    if lot_number:
        queries.append(f'"{lot_number}" (copart OR iaai) (img OR photo OR jpg)')
    if query_hint:
        queries.append(f'{query_hint} (copart OR iaai) {lot_number or found_vin}'.strip())

    for q in queries[:2]:
        if time.monotonic() >= deadline - 1.5:
            break
        for engine_url in (
            f"https://www.bing.com/images/async?q={quote(q)}&first=1&count=20",
            f"https://html.duckduckgo.com/html/?q={quote(q)}",
        ):
            rem = deadline - time.monotonic()
            if rem < 1.5:
                break
            try:
                r = await client.get(
                    engine_url,
                    headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
                    timeout=min(4.0, rem),
                )
                if r.status_code != 200 or not r.text:
                    continue
                if not found_vin:
                    m_vin = VIN_IN_TEXT_RE.search(r.text.upper())
                    if m_vin:
                        found_vin = m_vin.group(0)
                for m in re.finditer(r"(?:murl|src|data-src)=[&quot;\"']?(https?://[^&quot;\"'\s<>]+)", r.text, re.I):
                    cand = _normalize_photo_candidate(m.group(1), "https://www.iaai.com/")
                    if not cand:
                        continue
                    if not AUCTION_IMAGE_HINTS.search(cand):
                        continue
                    hd = _best_image_url(cand)
                    if hd not in images:
                        images.append(hd)
                    if len(images) >= 10:
                        break
                if len(images) >= 10:
                    break
            except httpx.HTTPError:
                continue
        if len(images) >= 10:
            break

    return {"vin": found_vin, "images": images[:10]}


async def _decode_vin_nhtsa(client: httpx.AsyncClient, vin: str) -> dict[str, Any]:
    clean_vin = (vin or "").strip().upper()
    if not VIN_RE.fullmatch(clean_vin):
        return {}
    cache_key = f"VIN_NHTSA:{clean_vin}"
    cached = _cache_get(cache_key)
    if isinstance(cached, dict):
        return cached

    try:
        resp = await client.get(
            f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValuesExtended/{clean_vin}?format=json",
            timeout=5.0,
        )
        if resp.status_code != 200:
            return {}
        results = (resp.json() or {}).get("Results") or []
        row = results[0] if results and isinstance(results[0], dict) else {}
    except (httpx.HTTPError, ValueError):
        return {}

    year_s = str(row.get("ModelYear") or "").strip()
    make = str(row.get("Make") or "").strip()
    model = str(row.get("Model") or "").strip()
    fuel_raw = str(row.get("FuelTypePrimary") or "").strip()
    disp_l = _parse_volume(f"{row.get('DisplacementL') or ''}L")

    decoded = {
        "year": int(year_s) if year_s.isdigit() else None,
        "make": make,
        "model": model,
        "fuel_raw": fuel_raw,
        "engine": _fuel_to_engine(fuel_raw) if fuel_raw else "",
        "volume": disp_l,
    }
    _cache_put_ttl(cache_key, decoded, VIN_DECODE_TTL)
    return decoded


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/lot-media")
async def lot_media(lot: str = "", vin: str = "", q: str = "") -> dict[str, Any]:
    clean_vin = (vin or "").strip().upper()
    if clean_vin and not VIN_RE.fullmatch(clean_vin):
        clean_vin = ""
    deadline = time.monotonic() + 8.0
    async with _client(total_timeout=8.5) as client:
        media = await _fetch_fallback_lot_media(client, lot.strip(), clean_vin, q.strip(), deadline)
    return {"lot": lot.strip(), "vin": media["vin"], "images": media["images"]}


@app.get("/api/proxy-image")
async def proxy_image(url: str) -> Response:
    u = (url or "").strip()
    if not _is_valid_image_url(u):
        raise HTTPException(status_code=400, detail="bad url")
    parsed = urlparse(u)
    referer = f"https://{parsed.netloc.lower()}/"
    candidates = [u]
    orig = re.sub(r"_hd\.(jpg|jpeg|png|webp)(\?.*)?$", r"_ful.\1\2", u, flags=re.I)
    if orig not in candidates:
        candidates.append(orig)
    headers = {
        "User-Agent": UA,
        "Referer": referer,
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Sec-Fetch-Dest": "image",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Site": "cross-site",
    }
    try:
        async with _client(total_timeout=8.0) as client:
            for cand in candidates:
                try:
                    resp = await client.get(cand, headers=headers, timeout=7.0)
                except httpx.HTTPError:
                    continue
                if resp.status_code == 200 and resp.content and 256 < len(resp.content) <= 15_000_000:
                    ct = resp.headers.get("content-type", "image/jpeg").split(";")[0].strip().lower()
                    if not ct.startswith("image/"):
                        ct = "image/jpeg"
                    return Response(
                        content=resp.content,
                        media_type=ct,
                        headers={"Cache-Control": "public, max-age=3600"},
                    )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="image fetch error")
    raise HTTPException(status_code=502, detail="image unavailable")


@app.post("/api/scan-lot")
async def scan_lot(payload: ScanRequest) -> dict[str, Any]:
    url = _normalize_incoming_url(payload.url or "")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Вставте коректне посилання на лот (http/https)")

    deadline = time.monotonic() + SCAN_BUDGET_SEC
    base = _extract_lot_info_from_url(url)
    result: dict[str, Any] = {
        "auction": base["auction"],
        "lot_number": base["lot_number"],
        "title": base["title"] or f"Лот #{base['lot_number'] or '—'}",
        "year": base["year"],
        "state": base["state"],
        "region": "CA" if base["state"] in CA_PROVINCES else "US",
        "vin": "",
        "engine": "",
        "fuel_raw": "",
        "volume": 0,
        "bid": 0,
        "acv": 0,
        "sale_status": "",
        "seller": "",
        "doc_type": "",
        "image_url": "",
        "images": [],
        "details": [],
        "found_in_archive": False,
        "reason": "unsupported",
        "parsed_ok": False,
    }

    cache_key = f"{base['auction']}:{base['lot_number']}:{base['domain']}:{url}"
    reason = "unsupported"
    fetched: dict[str, Any] | None = None

    if base["lot_number"] and base["auction"] in ("Copart", "IAAI"):
        cached = _cache_get(cache_key)
        if isinstance(cached, dict) and cached.get("_neg_reason"):
            fetched, reason = None, str(cached["_neg_reason"])
        elif isinstance(cached, dict):
            fetched, reason = cached, ""
        else:
            async with _client(total_timeout=SCAN_BUDGET_SEC) as client:
                if base["auction"] == "Copart":
                    raw, reason = await _fetch_copart(client, base["lot_number"], base["domain"])
                    fetched = _normalize_copart(raw, base["lot_number"], base["domain"]) if raw else None
                else:
                    fetched, reason = await _fetch_iaai(client, url, base["lot_number"], deadline=deadline)

                if not fetched and time.monotonic() < deadline - 2.0:
                    hist = await _fetch_auction_history(client, base["auction"], base["lot_number"])
                    if hist:
                        fetched = hist
                        reason = ""

                cur_vin = str((fetched or {}).get("vin") or "").strip().upper()
                cur_imgs = list((fetched or {}).get("images") or [])
                if (not VIN_RE.fullmatch(cur_vin) or not cur_imgs) and time.monotonic() < deadline - 2.5:
                    fallback = await _fetch_fallback_lot_media(
                        client,
                        base["lot_number"],
                        cur_vin,
                        str((fetched or {}).get("title") or base["title"] or ""),
                        deadline,
                    )
                    if not fetched and (fallback["vin"] or fallback["images"]):
                        fetched = {
                            "auction": base["auction"],
                            "lot_number": base["lot_number"],
                            "title": base["title"] or f"{base['auction']} #{base['lot_number']}",
                            "vin": fallback["vin"],
                            "images": fallback["images"],
                            "image_url": fallback["images"][0] if fallback["images"] else "",
                            "found_in_archive": True,
                        }
                        reason = ""
                    elif fetched:
                        if not VIN_RE.fullmatch(cur_vin) and fallback["vin"]:
                            fetched["vin"] = fallback["vin"]
                        if not cur_imgs and fallback["images"]:
                            fetched["images"] = fallback["images"]
                            fetched["image_url"] = fallback["images"][0]

                if fetched and VIN_RE.fullmatch(str(fetched.get("vin") or "").upper()):
                    if not fetched.get("make") or not fetched.get("model") or not fetched.get("volume"):
                        vin_info = await _decode_vin_nhtsa(client, str(fetched["vin"]))
                        for k in ("year", "make", "model", "fuel_raw", "engine", "volume"):
                            if not fetched.get(k) and vin_info.get(k):
                                fetched[k] = vin_info[k]

            if fetched:
                _cache_put(cache_key, fetched)
            elif reason == "not_found":
                _cache_put_ttl(cache_key, {"_neg_reason": reason}, NOT_FOUND_TTL)

        if fetched:
            for k, v in fetched.items():
                if v not in ("", None, [], 0):
                    result[k] = v
            result["parsed_ok"] = bool(
                fetched.get("vin")
                or fetched.get("bid")
                or fetched.get("acv")
                or fetched.get("images")
                or fetched.get("make")
                or fetched.get("model")
                or fetched.get("doc_type")
            )

    result["reason"] = reason
    if result["parsed_ok"]:
        if result.get("found_in_archive"):
            result["message"] = "Дані лоту підтягнуто з архіву/історії — перевірте ставку вручну."
        else:
            result["message"] = (
                "Дані лоту підтягнуто автоматично."
                if result["images"]
                else "Дані лоту підтягнуто, але аукціон не повернув фото."
            )
    else:
        result["message"] = {
            "blocked": "Аукціон заблокував запит з IP сервера. Додайте IAAI_COOKIE, проксі або AUCTION_HISTORY_API_URL.",
            "not_found": "Лот не знайдено в активній базі та архіві — перевірте посилання або підключіть API історії.",
            "unsupported": "Для цього посилання автопарсинг недоступний — підставлено дані з посилання.",
        }.get(reason, "Не вдалося отримати дані лоту — підставлено дані з посилання.")
    return result


if ENABLE_DEBUG:
    @app.get("/api/debug/copart/{lot_id}")
    async def debug_copart(lot_id: str, domain: str = "copart.com") -> dict[str, Any]:
        if not lot_id.isdigit() or domain not in ("copart.com", "copart.ca"):
            raise HTTPException(status_code=400, detail="bad lot or domain")
        async with _client(total_timeout=12.0) as client:
            raw, reason = await _fetch_copart(client, lot_id, domain)
        if not raw:
            raise HTTPException(status_code=502, detail=reason)
        return {"fields": raw["lot"], "images": raw["images"]}


def _static(name: str):
    path = WEB_DIR / name

    async def handler() -> FileResponse:
        return FileResponse(str(path))

    return handler


for _name in WEB_FILES:
    if (WEB_DIR / _name).is_file():
        app.add_api_route(f"/{_name}", _static(_name), methods=["GET"], include_in_schema=False)
if (WEB_DIR / "index.html").is_file():
    app.add_api_route("/", _static("index.html"), methods=["GET", "HEAD"], include_in_schema=False)
else:
    @app.api_route("/", methods=["GET", "HEAD"])
    async def root() -> dict[str, str]:
        return {"service": "AutoShine Import API", "docs": "/docs"}
