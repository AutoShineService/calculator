import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Auto Import Calculator")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

STATE_DELIVERY_RATES: dict[str, int] = {
    "NJ": 1450, "NY": 1480, "PA": 1520, "CT": 1500, "MA": 1540,
    "MD": 1500, "DE": 1490, "VA": 1530, "NC": 1560, "SC": 1550,
    "GA": 1520, "FL": 1540, "OH": 1620, "MI": 1660, "IN": 1650,
    "IL": 1680, "WI": 1720, "MN": 1780, "TN": 1630, "KY": 1630,
    "AL": 1600, "MS": 1640, "LA": 1650, "TX": 1620, "OK": 1720,
    "AR": 1690, "MO": 1720, "IA": 1750, "KS": 1780, "NE": 1820,
    "CO": 1880, "UT": 1920, "AZ": 1820, "NV": 1800, "CA": 1760,
    "OR": 1890, "WA": 1880, "ID": 1950, "MT": 2050, "WY": 2000,
    "NM": 1860, "ND": 1980, "SD": 1940, "AK": 2650, "HI": 2550,
    "ON": 1750, "QC": 1780, "BC": 2050, "AB": 2020, "MB": 1920, "NS": 1850,
}

CANADA_PROVINCES = {"ON", "QC", "BC", "AB", "MB", "NS", "SK", "NB", "NL", "PE"}


class ScanRequest(BaseModel):
    url: str


def _extract_lot_info_from_url(url: str) -> dict[str, Any]:
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()
    path = parsed.path

    auction = "Copart" if "copart" in host else ("IAAI" if "iaai" in host else "Auction")
    lot_match = (
        re.search(r"/lot/(\d+)", path)
        or re.search(r"/VehicleDetail/(\d+)", path, re.I)
        or re.search(r"(\d{7,10})", path)
    )
    lot_number = lot_match.group(1) if lot_match else ""

    slug_parts = [
        p
        for p in path.split("/")
        if p and not p.isdigit() and p.lower() not in {"lot", "vehicledetail", "catalog"}
    ]
    title_guess = ""
    year_guess = None
    if slug_parts:
        raw_slug = re.sub(r"\.html?$", "", slug_parts[-1], flags=re.I)
        raw_slug = raw_slug.replace("-", " ").strip()
        raw_slug = re.sub(r"\s+\d{4,10}$", "", raw_slug).strip()
        y_m = re.search(r"\b(19\d{2}|20\d{2})\b", raw_slug)
        if y_m:
            year_guess = int(y_m.group(1))
        title_guess = raw_slug.upper()

    return {
        "auction": auction,
        "lot_number": lot_number,
        "title": title_guess,
        "year": year_guess,
    }


def _parse_html_metadata(html: str, base_info: dict[str, Any]) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)

    title_tag = soup.find("meta", property="og:title") or soup.find("title")
    raw_title = (
        title_tag.get("content")
        if title_tag and title_tag.has_attr("content")
        else (title_tag.text if title_tag else "")
    ) or ""
    raw_title = re.sub(r"\s*\|\s*(Copart|IAAI).*$", "", raw_title, flags=re.I).strip()

    year = base_info.get("year")
    ym = re.search(r"\b(20\d{2}|199\d)\b", raw_title or text[:2000])
    if ym:
        year = int(ym.group(1))

    vin_m = re.search(r"\b([A-HJ-NPR-Z0-9]{17})\b", text)
    vin = vin_m.group(1) if vin_m else ""

    vol_m = re.search(r"\b(\d\.\d)\s*L\b", text, re.I)
    volume = float(vol_m.group(1)) if vol_m else 2.0

    engine = "gasoline"
    if re.search(r"\belectric\b|\bev\b", text, re.I):
        engine = "electric"
    elif re.search(r"\bdiesel\b", text, re.I):
        engine = "diesel"

    state = ""
    loc_m = re.search(r"\b([A-Z]{2})\s*-\s*[A-Z]{3,}", text) or re.search(r",\s*([A-Z]{2})\b", text)
    if loc_m and loc_m.group(1) in STATE_DELIVERY_RATES:
        state = loc_m.group(1)

    bid_m = re.search(r"(?:Current Bid|Bid|Price)\D{0,15}\$\s*([\d,]+)", text, re.I)
    bid = int(bid_m.group(1).replace(",", "")) if bid_m else 0

    img_tag = soup.find("meta", property="og:image")
    image_url = img_tag.get("content", "") if img_tag else ""

    region = "CA" if state in CANADA_PROVINCES else "US"
    delivery_klaipeda = STATE_DELIVERY_RATES.get(state, 1780 if region == "CA" else 1650)

    return {
        "auction": base_info.get("auction", "Copart"),
        "lot_number": base_info.get("lot_number", ""),
        "title": raw_title or base_info.get("title") or "Авто з аукціону",
        "year": year or 2021,
        "vin": vin,
        "engine": engine,
        "volume": volume,
        "state": state,
        "region": region,
        "delivery_klaipeda": delivery_klaipeda,
        "bid": bid,
        "image_url": image_url,
    }


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.post("/api/scan-lot")
async def scan_lot(payload: ScanRequest) -> dict[str, Any]:
    url = (payload.url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Вставте коректне посилання на лот (http/https)")

    base_info = _extract_lot_info_from_url(url)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }

    parsed_ok = False
    result: dict[str, Any] = {
        "auction": base_info["auction"],
        "lot_number": base_info["lot_number"],
        "title": base_info["title"] or f"Лот #{base_info['lot_number'] or '—'}",
        "year": base_info["year"] or 2021,
        "vin": "",
        "engine": "gasoline",
        "volume": 2.0,
        "state": "",
        "region": "US",
        "delivery_klaipeda": 1650,
        "bid": 0,
        "image_url": "",
    }

    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200 and len(resp.text) > 1500:
                meta = _parse_html_metadata(resp.text, base_info)
                result.update({k: v for k, v in meta.items() if v not in ("", None)})
                parsed_ok = bool(meta.get("vin") or meta.get("state") or meta.get("bid"))
    except Exception:
        parsed_ok = False

    result["parsed_ok"] = parsed_ok
    result["message"] = (
        "Дані лоту підтягнуто автоматично."
        if parsed_ok
        else "Аукціон обмежив автопарсинг — перевірте штат локації та ставку вручну."
    )
    return result
