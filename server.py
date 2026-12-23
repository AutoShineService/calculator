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

ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
SCRAPER_API_KEY = os.getenv("SCRAPER_API_KEY", "").strip()
SCRAPER_PARAMS = os.getenv("SCRAPER_PARAMS", "country_code=us").strip()
PROXY_URL = os.getenv("PROXY_URL", "").strip() or None
ENABLE_DEBUG = os.getenv("ENABLE_DEBUG") == "1"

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
    r"(^|/|_|-)(logo|icon|sprite|avatar|banner|badge|watermark|placeholder|blank|spacer|favicon|thumb_blank|no-image|nophoto|alien|emoji|clipart|cartoon)(/|_|-|\.|\?|$)",
    re.I,
)
BLOCKED_IMAGE_HOSTS = (
    "bing.com", "microsoft.com", "duckduckgo.com", "gstatic.com", "doubleclick", "w3.org",
    "vecteezy.com", "pinterest.com", "pinimg.com", "pixabay.com", "clipart-library.com",
    "nicepng.com", "stickpng.com", "simpsonswiki.com", "emojiterra.com", "yaytext.com",
    "pngimg.com", "vectorkhazana.com",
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
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


class ScanRequest(BaseModel):
    url: str


_CACHE: dict[str, tuple[float, Any]] = {}
CACHE_TTL = 900
CACHE_MAX = 256


def _cache_get(key: str) -> Any:
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    _CACHE.pop(key, None)
    return None


def _cache_put(key: str, value: Any) -> None:
    if len(_CACHE) >= CACHE_MAX:
        _CACHE.pop(min(_CACHE, key=lambda k: _CACHE[k][0]), None)
    _CACHE[key] = (time.time(), value)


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
        return int(val) if val > 0 else 0
    if isinstance(val, str):
        nums = re.findall(r"\d[\d,]*(?:\.\d+)?", val)
        if nums:
            try:
                n = float(nums[0].replace(",", ""))
                return int(n) if n > 0 else 0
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

    ignored = {"lot", "vehicledetail", "catalog", "cars", "auto", "ps", "us"}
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
    words = [w for w in words if w and "~" not in w]

    year = None
    yi = next((i for i, w in enumerate(words) if re.fullmatch(r"(19|20)\d{2}", w)), -1)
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


def _client() -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(25.0, connect=8.0),
        "follow_redirects": True,
    }
    if PROXY_URL:
        kwargs["proxy"] = PROXY_URL
    return httpx.AsyncClient(**kwargs)


async def _get(
    client: httpx.AsyncClient,
    url: str,
    referer: str,
    timeout: float = 20.0,
    render: bool = False,
) -> httpx.Response:
    if SCRAPER_API_KEY:
        extra = SCRAPER_PARAMS
        if render and "render=" not in extra:
            extra = f"{extra}&render=true" if extra else "render=true"
        wrapped = (
            f"https://api.scraperapi.com/?api_key={SCRAPER_API_KEY}"
            f"&url={quote(url, safe='')}"
            f"{'&' + extra if extra else ''}"
        )
        return await client.get(wrapped, timeout=max(timeout, 28.0))
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": referer,
    }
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
        return float(m.group(1))
    m = re.search(r"(\d{3,4})\s*(?:cc|cm3)", text, re.I)
    return round(int(m.group(1)) / 1000, 1) if m else 0.0


def _fuel_to_engine(ft: str) -> str:
    u = ft.upper().strip()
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
    s = raw.strip()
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
    base_url = f"https://www.{domain}"
    referer = f"{base_url}/lot/{lot_id}"
    try:
        resp = await _get(client, f"{base_url}/public/data/lotdetails/solr/{lot_id}", referer, timeout=18.0)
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
                timeout=14.0,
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


def _parse_iaai_html(html_text: str, base_url: str, lot_number: str = "") -> dict[str, Any] | None:
    if not html_text or len(html_text) < 300:
        return None
    upper_html = html_text.upper()
    if "DETAILSNOTFOUNDVIEW" in upper_html or "VEHICLE NOT FOUND" in upper_html:
        return None

    soup = BeautifulSoup(html_text, "html.parser")
    blobs = _extract_json_blobs(soup)

    vin = ""
    masked_vin = ""
    year = None
    make = ""
    model = ""
    odometer = ""
    bid = 0
    state = ""
    location_text = ""
    fuel_raw = ""
    volume = 0.0
    primary_damage = ""
    secondary_damage = ""
    doc_type = ""
    seller = ""

    for blob in blobs:
        if not vin:
            v_cand = _deep_find(blob, "VIN", "vin", "vinCode", "vin_code")
            if isinstance(v_cand, str):
                up = v_cand.upper().strip()
                m_full = VIN_IN_TEXT_RE.search(up)
                if m_full:
                    vin = m_full.group(0)
                elif not masked_vin:
                    m_mask = MASKED_VIN_RE.search(up)
                    if m_mask:
                        masked_vin = m_mask.group(0)
        if year is None:
            y_cand = _deep_find(blob, "Year", "year", "modelYear", "model_year")
            if y_cand is not None and re.fullmatch(r"(19|20)\d{2}", str(y_cand).strip()):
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
            b_cand = _deep_find(blob, "CurrentBid", "HighBid", "BidAmount", "BuyNowPrice", "ACV", "bid", "price")
            p = _parse_price(b_cand)
            if p > 0:
                bid = p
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

    page_text = soup.get_text(" ", strip=True)
    if not vin:
        vm = VIN_IN_TEXT_RE.search(page_text.upper())
        if vm:
            vin = vm.group(0)
    if not masked_vin:
        mm = MASKED_VIN_RE.search(page_text.upper())
        if mm:
            masked_vin = mm.group(0)

    if not doc_type:
        doc_type = _extract_doc_from_text(page_text)
    if not state and location_text:
        state = _extract_state_from_text(location_text)
    if not volume and page_text:
        volume = _parse_volume(page_text)

    images: list[str] = []
    og_img = soup.find("meta", property="og:image")
    if og_img and og_img.get("content"):
        norm_og = _normalize_photo_candidate(str(og_img["content"]).strip(), base_url)
        if norm_og:
            images.append(_best_image_url(norm_og))

    for img in soup.find_all("img"):
        for attr in ("data-src", "data-lazy-src", "data-original", "src"):
            val = img.get(attr)
            if not val:
                continue
            norm = _normalize_photo_candidate(str(val).strip(), base_url)
            if norm and re.search(r"iaai|vis\.|images\.|vehicle|lot", norm, re.I):
                hd = _best_image_url(norm)
                if hd not in images:
                    images.append(hd)
                if len(images) >= 14:
                    break
        if len(images) >= 14:
            break

    title = " ".join(x for x in (str(year or ""), make, model) if x).upper().strip()
    if not any([vin, masked_vin, make, model, images, bid, odometer]):
        return None

    details = []
    if lot_number:
        details.append({"label": "Лот / Stock", "value": lot_number})
    if doc_type:
        details.append({"label": "Документи / Title", "value": doc_type})
    if seller:
        details.append({"label": "Продавець", "value": seller})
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
        "bid": bid,
        "seller": seller,
        "primary_damage": primary_damage,
        "secondary_damage": secondary_damage,
        "doc_type": doc_type,
        "image_url": images[0] if images else "",
        "images": images[:14],
        "details": details,
    }


async def _fetch_iaai(client: httpx.AsyncClient, url: str, lot_number: str = "") -> tuple[dict[str, Any] | None, str]:
    clean_url = _normalize_incoming_url(url)
    candidate_urls: list[str] = []
    if lot_number:
        candidate_urls.append(f"https://www.iaai.com/VehicleDetail/{lot_number}~US")
    if "iaai24.com" not in clean_url.lower() and clean_url not in candidate_urls:
        candidate_urls.append(clean_url)

    last_status = 0
    for target_url in candidate_urls:
        resp = None
        try:
            resp = await _get(client, target_url, "https://www.iaai.com/", timeout=20.0, render=False)
            last_status = resp.status_code
            print(f"[IAAI] url={target_url} render=False status={resp.status_code} len={len(resp.text)}")
        except httpx.HTTPError as e:
            print(f"[IAAI] url={target_url} render=False error={e}")

        if resp is not None and resp.status_code == 200:
            parsed_data = _parse_iaai_html(resp.text, target_url, lot_number)
            if parsed_data:
                return parsed_data, ""

        if SCRAPER_API_KEY:
            try:
                r_render = await _get(client, target_url, "https://www.iaai.com/", timeout=28.0, render=True)
                last_status = r_render.status_code
                print(f"[IAAI] url={target_url} render=True status={r_render.status_code} len={len(r_render.text)}")
                if r_render.status_code == 200:
                    parsed_data = _parse_iaai_html(r_render.text, target_url, lot_number)
                    if parsed_data:
                        return parsed_data, ""
            except httpx.HTTPError as e:
                print(f"[IAAI] url={target_url} render=True error={e}")

    if last_status in (401, 403, 429):
        return None, "blocked"
    return None, "not_found"


async def _search_vin_images(vin: str, extra_query: str = "") -> list[str]:
    clean_vin = (vin or "").strip().upper()
    if not VIN_RE.fullmatch(clean_vin):
        return []
    found: list[str] = []
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    queries = [clean_vin]
    if extra_query.strip():
        queries.append(f"{clean_vin} {extra_query.strip()}")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=6.0), follow_redirects=True) as client:
            for q_str in queries:
                for search_url, referer in (
                    (f"https://www.bing.com/images/search?q={quote(q_str)}&form=HDRSC2", "https://www.bing.com/"),
                    (f"https://html.duckduckgo.com/html/?q={quote(q_str)}", "https://html.duckduckgo.com/"),
                ):
                    try:
                        r = await client.get(search_url, headers={**headers, "Referer": referer})
                    except httpx.HTTPError:
                        continue
                    if r.status_code != 200 or not r.text:
                        continue
                    for raw_match in re.findall(
                        r"https?://[^\s\"'<>\\&]+?\.(?:jpg|jpeg|png|webp)(?:\?[^\s\"'<>\\&]*)?",
                        r.text,
                        re.I,
                    ):
                        unescaped = unquote(raw_match.replace("\\/", "/"))
                        norm = _normalize_photo_candidate(unescaped, referer)
                        if not norm:
                            continue
                        if norm not in found:
                            found.append(norm)
                        if len(found) >= 12:
                            return found
    except Exception:
        pass
    return found


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/vin-photos")
async def vin_photos(vin: str, q: str = "") -> dict[str, Any]:
    clean_vin = (vin or "").strip().upper()
    if not VIN_RE.fullmatch(clean_vin):
        raise HTTPException(status_code=400, detail="bad vin")
    clean_q = (q or "").strip()[:80]
    cache_key = f"VIN_PHOTOS:{clean_vin}:{clean_q.lower()}"
    cached = _cache_get(cache_key)
    if isinstance(cached, list):
        return {"vin": clean_vin, "images": cached}
    images = await _search_vin_images(clean_vin, clean_q)
    _cache_put(cache_key, images)
    return {"vin": clean_vin, "images": images}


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
        async with _client() as client:
            for cand in candidates:
                resp = await client.get(cand, headers=headers, timeout=15.0)
                if resp.status_code == 200 and resp.content and len(resp.content) > 256:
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
        "seller": "",
        "doc_type": "",
        "image_url": "",
        "images": [],
        "details": [],
        "parsed_ok": False,
    }

    cache_key = f"{base['auction']}:{base['lot_number']}:{base['domain']}:{url}"
    reason = "unsupported"
    if base["lot_number"] and base["auction"] in ("Copart", "IAAI"):
        cached = _cache_get(cache_key)
        if cached is not None:
            fetched, reason = cached, ""
        else:
            async with _client() as client:
                if base["auction"] == "Copart":
                    raw, reason = await _fetch_copart(client, base["lot_number"], base["domain"])
                    fetched = _normalize_copart(raw, base["lot_number"], base["domain"]) if raw else None
                else:
                    fetched, reason = await _fetch_iaai(client, url, base["lot_number"])
            if fetched:
                _cache_put(cache_key, fetched)
        if fetched:
            result.update({k: v for k, v in fetched.items() if v not in ("", None, [], 0)})
            result["parsed_ok"] = bool(
                fetched.get("vin")
                or fetched.get("bid")
                or fetched.get("images")
                or fetched.get("make")
                or fetched.get("model")
                or fetched.get("doc_type")
            )

    if result["parsed_ok"]:
        result["message"] = (
            "Дані лоту підтягнуто автоматично."
            if result["images"]
            else "Дані лоту підтягнуто, але аукціон не повернув фото."
        )
    else:
        result["message"] = {
            "blocked": "Аукціон заблокував запит з IP сервера. Підключіть проксі (SCRAPER_API_KEY або PROXY_URL) — інакше дані лоту не отримати; тимчасово введіть VIN і ставку вручну.",
            "not_found": "Лот не знайдено або вже знято з торгів — перевірте посилання.",
            "unsupported": "Для цього посилання автопарсинг недоступний — підставлено дані з посилання.",
        }.get(reason, "Не вдалося отримати дані лоту — підставлено дані з посилання.")
    return result


if ENABLE_DEBUG:
    @app.get("/api/debug/copart/{lot_id}")
    async def debug_copart(lot_id: str, domain: str = "copart.com") -> dict[str, Any]:
        if not lot_id.isdigit() or domain not in ("copart.com", "copart.ca"):
            raise HTTPException(status_code=400, detail="bad lot or domain")
        async with _client() as client:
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
    app.add_api_route("/", _static("index.html"), methods=["GET"], include_in_schema=False)
else:
    @app.get("/")
    async def root() -> dict[str, str]:
        return {"service": "AutoShine Import API", "docs": "/docs"}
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

ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
SCRAPER_API_KEY = os.getenv("SCRAPER_API_KEY", "").strip()
SCRAPER_PARAMS = os.getenv("SCRAPER_PARAMS", "country_code=us").strip()
PROXY_URL = os.getenv("PROXY_URL", "").strip() or None
ENABLE_DEBUG = os.getenv("ENABLE_DEBUG") == "1"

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
    r"(^|/|_|-)(logo|icon|sprite|avatar|banner|badge|watermark|placeholder|blank|spacer|favicon|thumb_blank|no-image|nophoto|alien|emoji|clipart|cartoon)(/|_|-|\.|\?|$)",
    re.I,
)
BLOCKED_IMAGE_HOSTS = (
    "bing.com", "microsoft.com", "duckduckgo.com", "gstatic.com", "doubleclick", "w3.org",
    "vecteezy.com", "pinterest.com", "pinimg.com", "pixabay.com", "clipart-library.com",
    "nicepng.com", "stickpng.com", "simpsonswiki.com", "emojiterra.com", "yaytext.com",
    "pngimg.com", "vectorkhazana.com",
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
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


class ScanRequest(BaseModel):
    url: str


_CACHE: dict[str, tuple[float, Any]] = {}
CACHE_TTL = 900
CACHE_MAX = 256


def _cache_get(key: str) -> Any:
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    _CACHE.pop(key, None)
    return None


def _cache_put(key: str, value: Any) -> None:
    if len(_CACHE) >= CACHE_MAX:
        _CACHE.pop(min(_CACHE, key=lambda k: _CACHE[k][0]), None)
    _CACHE[key] = (time.time(), value)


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
        return int(val) if val > 0 else 0
    if isinstance(val, str):
        nums = re.findall(r"\d[\d,]*(?:\.\d+)?", val)
        if nums:
            try:
                n = float(nums[0].replace(",", ""))
                return int(n) if n > 0 else 0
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

    ignored = {"lot", "vehicledetail", "catalog", "cars", "auto", "ps", "us"}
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
    words = [w for w in words if w and "~" not in w]

    year = None
    yi = next((i for i, w in enumerate(words) if re.fullmatch(r"(19|20)\d{2}", w)), -1)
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


def _client() -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(25.0, connect=8.0),
        "follow_redirects": True,
    }
    if PROXY_URL:
        kwargs["proxy"] = PROXY_URL
    return httpx.AsyncClient(**kwargs)


async def _get(
    client: httpx.AsyncClient,
    url: str,
    referer: str,
    timeout: float = 20.0,
    render: bool = False,
) -> httpx.Response:
    if SCRAPER_API_KEY:
        extra = SCRAPER_PARAMS
        if render and "render=" not in extra:
            extra = f"{extra}&render=true" if extra else "render=true"
        wrapped = (
            f"https://api.scraperapi.com/?api_key={SCRAPER_API_KEY}"
            f"&url={quote(url, safe='')}"
            f"{'&' + extra if extra else ''}"
        )
        return await client.get(wrapped, timeout=max(timeout, 28.0))
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": referer,
    }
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
        return float(m.group(1))
    m = re.search(r"(\d{3,4})\s*(?:cc|cm3)", text, re.I)
    return round(int(m.group(1)) / 1000, 1) if m else 0.0


def _fuel_to_engine(ft: str) -> str:
    u = ft.upper().strip()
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
    s = raw.strip()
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
    base_url = f"https://www.{domain}"
    referer = f"{base_url}/lot/{lot_id}"
    try:
        resp = await _get(client, f"{base_url}/public/data/lotdetails/solr/{lot_id}", referer, timeout=18.0)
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
                timeout=14.0,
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


def _parse_iaai_html(html_text: str, base_url: str, lot_number: str = "") -> dict[str, Any] | None:
    if not html_text or len(html_text) < 300:
        return None
    upper_html = html_text.upper()
    if "DETAILSNOTFOUNDVIEW" in upper_html or "VEHICLE NOT FOUND" in upper_html:
        return None

    soup = BeautifulSoup(html_text, "html.parser")
    blobs = _extract_json_blobs(soup)

    vin = ""
    masked_vin = ""
    year = None
    make = ""
    model = ""
    odometer = ""
    bid = 0
    state = ""
    location_text = ""
    fuel_raw = ""
    volume = 0.0
    primary_damage = ""
    secondary_damage = ""
    doc_type = ""
    seller = ""

    for blob in blobs:
        if not vin:
            v_cand = _deep_find(blob, "VIN", "vin", "vinCode", "vin_code")
            if isinstance(v_cand, str):
                up = v_cand.upper().strip()
                m_full = VIN_IN_TEXT_RE.search(up)
                if m_full:
                    vin = m_full.group(0)
                elif not masked_vin:
                    m_mask = MASKED_VIN_RE.search(up)
                    if m_mask:
                        masked_vin = m_mask.group(0)
        if year is None:
            y_cand = _deep_find(blob, "Year", "year", "modelYear", "model_year")
            if y_cand is not None and re.fullmatch(r"(19|20)\d{2}", str(y_cand).strip()):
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
            b_cand = _deep_find(blob, "CurrentBid", "HighBid", "BidAmount", "BuyNowPrice", "ACV", "bid", "price")
            p = _parse_price(b_cand)
            if p > 0:
                bid = p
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

    page_text = soup.get_text(" ", strip=True)
    if not vin:
        vm = VIN_IN_TEXT_RE.search(page_text.upper())
        if vm:
            vin = vm.group(0)
    if not masked_vin:
        mm = MASKED_VIN_RE.search(page_text.upper())
        if mm:
            masked_vin = mm.group(0)

    if not doc_type:
        doc_type = _extract_doc_from_text(page_text)
    if not state and location_text:
        state = _extract_state_from_text(location_text)
    if not volume and page_text:
        volume = _parse_volume(page_text)

    images: list[str] = []
    og_img = soup.find("meta", property="og:image")
    if og_img and og_img.get("content"):
        norm_og = _normalize_photo_candidate(str(og_img["content"]).strip(), base_url)
        if norm_og:
            images.append(_best_image_url(norm_og))

    for img in soup.find_all("img"):
        for attr in ("data-src", "data-lazy-src", "data-original", "src"):
            val = img.get(attr)
            if not val:
                continue
            norm = _normalize_photo_candidate(str(val).strip(), base_url)
            if norm and re.search(r"iaai|vis\.|images\.|vehicle|lot", norm, re.I):
                hd = _best_image_url(norm)
                if hd not in images:
                    images.append(hd)
                if len(images) >= 14:
                    break
        if len(images) >= 14:
            break

    title = " ".join(x for x in (str(year or ""), make, model) if x).upper().strip()
    if not any([vin, masked_vin, make, model, images, bid, odometer]):
        return None

    details = []
    if lot_number:
        details.append({"label": "Лот / Stock", "value": lot_number})
    if doc_type:
        details.append({"label": "Документи / Title", "value": doc_type})
    if seller:
        details.append({"label": "Продавець", "value": seller})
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
        "bid": bid,
        "seller": seller,
        "primary_damage": primary_damage,
        "secondary_damage": secondary_damage,
        "doc_type": doc_type,
        "image_url": images[0] if images else "",
        "images": images[:14],
        "details": details,
    }


async def _fetch_iaai(client: httpx.AsyncClient, url: str, lot_number: str = "") -> tuple[dict[str, Any] | None, str]:
    clean_url = _normalize_incoming_url(url)
    candidate_urls: list[str] = []
    if lot_number:
        candidate_urls.append(f"https://www.iaai.com/VehicleDetail/{lot_number}~US")
    if "iaai24.com" not in clean_url.lower() and clean_url not in candidate_urls:
        candidate_urls.append(clean_url)

    last_status = 0
    for target_url in candidate_urls:
        resp = None
        try:
            resp = await _get(client, target_url, "https://www.iaai.com/", timeout=20.0, render=False)
            last_status = resp.status_code
            print(f"[IAAI] url={target_url} render=False status={resp.status_code} len={len(resp.text)}")
        except httpx.HTTPError as e:
            print(f"[IAAI] url={target_url} render=False error={e}")

        if resp is not None and resp.status_code == 200:
            parsed_data = _parse_iaai_html(resp.text, target_url, lot_number)
            if parsed_data:
                return parsed_data, ""

        if SCRAPER_API_KEY:
            try:
                r_render = await _get(client, target_url, "https://www.iaai.com/", timeout=28.0, render=True)
                last_status = r_render.status_code
                print(f"[IAAI] url={target_url} render=True status={r_render.status_code} len={len(r_render.text)}")
                if r_render.status_code == 200:
                    parsed_data = _parse_iaai_html(r_render.text, target_url, lot_number)
                    if parsed_data:
                        return parsed_data, ""
            except httpx.HTTPError as e:
                print(f"[IAAI] url={target_url} render=True error={e}")

    if last_status in (401, 403, 429):
        return None, "blocked"
    return None, "not_found"


async def _search_vin_images(vin: str, extra_query: str = "") -> list[str]:
    clean_vin = (vin or "").strip().upper()
    if not VIN_RE.fullmatch(clean_vin):
        return []
    found: list[str] = []
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    queries = [clean_vin]
    if extra_query.strip():
        queries.append(f"{clean_vin} {extra_query.strip()}")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=6.0), follow_redirects=True) as client:
            for q_str in queries:
                for search_url, referer in (
                    (f"https://www.bing.com/images/search?q={quote(q_str)}&form=HDRSC2", "https://www.bing.com/"),
                    (f"https://html.duckduckgo.com/html/?q={quote(q_str)}", "https://html.duckduckgo.com/"),
                ):
                    try:
                        r = await client.get(search_url, headers={**headers, "Referer": referer})
                    except httpx.HTTPError:
                        continue
                    if r.status_code != 200 or not r.text:
                        continue
                    for raw_match in re.findall(
                        r"https?://[^\s\"'<>\\&]+?\.(?:jpg|jpeg|png|webp)(?:\?[^\s\"'<>\\&]*)?",
                        r.text,
                        re.I,
                    ):
                        unescaped = unquote(raw_match.replace("\\/", "/"))
                        norm = _normalize_photo_candidate(unescaped, referer)
                        if not norm:
                            continue
                        if norm not in found:
                            found.append(norm)
                        if len(found) >= 12:
                            return found
    except Exception:
        pass
    return found


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/vin-photos")
async def vin_photos(vin: str, q: str = "") -> dict[str, Any]:
    clean_vin = (vin or "").strip().upper()
    if not VIN_RE.fullmatch(clean_vin):
        raise HTTPException(status_code=400, detail="bad vin")
    clean_q = (q or "").strip()[:80]
    cache_key = f"VIN_PHOTOS:{clean_vin}:{clean_q.lower()}"
    cached = _cache_get(cache_key)
    if isinstance(cached, list):
        return {"vin": clean_vin, "images": cached}
    images = await _search_vin_images(clean_vin, clean_q)
    _cache_put(cache_key, images)
    return {"vin": clean_vin, "images": images}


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
        async with _client() as client:
            for cand in candidates:
                resp = await client.get(cand, headers=headers, timeout=15.0)
                if resp.status_code == 200 and resp.content and len(resp.content) > 256:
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
        "seller": "",
        "doc_type": "",
        "image_url": "",
        "images": [],
        "details": [],
        "parsed_ok": False,
    }

    cache_key = f"{base['auction']}:{base['lot_number']}:{base['domain']}:{url}"
    reason = "unsupported"
    if base["lot_number"] and base["auction"] in ("Copart", "IAAI"):
        cached = _cache_get(cache_key)
        if cached is not None:
            fetched, reason = cached, ""
        else:
            async with _client() as client:
                if base["auction"] == "Copart":
                    raw, reason = await _fetch_copart(client, base["lot_number"], base["domain"])
                    fetched = _normalize_copart(raw, base["lot_number"], base["domain"]) if raw else None
                else:
                    fetched, reason = await _fetch_iaai(client, url, base["lot_number"])
            if fetched:
                _cache_put(cache_key, fetched)
        if fetched:
            result.update({k: v for k, v in fetched.items() if v not in ("", None, [], 0)})
            result["parsed_ok"] = bool(
                fetched.get("vin")
                or fetched.get("bid")
                or fetched.get("images")
                or fetched.get("make")
                or fetched.get("model")
                or fetched.get("doc_type")
            )

    if result["parsed_ok"]:
        result["message"] = (
            "Дані лоту підтягнуто автоматично."
            if result["images"]
            else "Дані лоту підтягнуто, але аукціон не повернув фото."
        )
    else:
        result["message"] = {
            "blocked": "Аукціон заблокував запит з IP сервера. Підключіть проксі (SCRAPER_API_KEY або PROXY_URL) — інакше дані лоту не отримати; тимчасово введіть VIN і ставку вручну.",
            "not_found": "Лот не знайдено або вже знято з торгів — перевірте посилання.",
            "unsupported": "Для цього посилання автопарсинг недоступний — підставлено дані з посилання.",
        }.get(reason, "Не вдалося отримати дані лоту — підставлено дані з посилання.")
    return result


if ENABLE_DEBUG:
    @app.get("/api/debug/copart/{lot_id}")
    async def debug_copart(lot_id: str, domain: str = "copart.com") -> dict[str, Any]:
        if not lot_id.isdigit() or domain not in ("copart.com", "copart.ca"):
            raise HTTPException(status_code=400, detail="bad lot or domain")
        async with _client() as client:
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
    app.add_api_route("/", _static("index.html"), methods=["GET"], include_in_schema=False)
else:
    @app.get("/")
    async def root() -> dict[str, str]:
        return {"service": "AutoShine Import API", "docs": "/docs"}
