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
    domain = "copart.ca" if "copart.ca" in host else "copart.com"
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
        "domain": domain,
        "lot_number": lot_number,
        "title": title_guess,
        "year": year_guess,
    }


async def _fetch_copart_json(client: httpx.AsyncClient, lot_id: str, domain: str) -> dict[str, Any] | None:
    if not lot_id:
        return None
    api_url = f"https://www.{domain}/public/data/lotdetails/solr/{lot_id}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Referer": f"https://www.{domain}/lot/{lot_id}",
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        resp = await client.get(api_url, headers=headers)
        if resp.status_code != 200:
            return None
        payload = resp.json()
        data = (payload.get("data") or {}).get("lotDetails")
        if not data:
            return None

        # Собираем объем двигателя
        eng_str = str(data.get("egn") or data.get("engn") or "")
        vol_m = re.search(r"(\d\.\d)", eng_str)
        volume = float(vol_m.group(1)) if vol_m else 2.0

        # Тип топлива
        ft = str(data.get("ft") or "").upper()
        if "ELECTRIC" in ft or "EV" in ft:
            engine = "electric"
        elif "DIESEL" in ft:
            engine = "diesel"
        else:
            engine = "gasoline"

        # Штат / локация
        state = str(data.get("yn") or "").split("-")[0].strip().upper()
        if len(state) != 2 or state not in STATE_DELIVERY_RATES:
            state = str(data.get("lcy") or "").upper()
            if state not in STATE_DELIVERY_RATES:
                state = ""

        # Фото
        images: list[str] = []
        tims = data.get("tims") or ""
        if tims:
            images.append(tims)

        # Попытка вытащить остальные фото из списка изображений, если есть
        for key in ("images", "lotImages"):
            arr = data.get(key)
            if isinstance(arr, list):
                for item in arr:
                    if isinstance(item, dict):
                        u = item.get("url") or item.get("link") or ""
                        if u and u not in images:
                            images.append(u)
                    elif isinstance(item, str) and item not in images:
                        images.append(item)

        region = "CA" if state in CANADA_PROVINCES or domain == "copart.ca" else "US"
        delivery = STATE_DELIVERY_RATES.get(state, 1780 if region == "CA" else 1650)

        return {
            "auction": "Copart",
            "lot_number": str(data.get("ln") or lot_id),
            "title": str(data.get("ld") or "").strip(),
            "year": int(data.get("lcy") or 2021) if str(data.get("lcy") or "").isdigit() else 2021,
            "vin": str(data.get("fv") or data.get("vin") or "").strip(),
            "engine": engine,
            "volume": volume,
            "state": state,
            "region": region,
            "delivery_klaipeda": delivery,
            "bid": int(float(data.get("hb") or data.get("la") or 0)),
            "sale_status": str(data.get("ess") or data.get("ts") or ""),
            "doc_type": str(data.get("tgd") or data.get("ts") or ""),
            "seller": str(data.get("scn") or ""),
            "image_url": images[0] if images else "",
            "images": images[:6],
        }
    except Exception:
        return None


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.post("/api/scan-lot")
async def scan_lot(payload: ScanRequest) -> dict[str, Any]:
    url = (payload.url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Вставте коректне посилання на лот (http/https)")

    base_info = _extract_lot_info_from_url(url)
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
        "images": [],
        "parsed_ok": False,
    }

    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        if base_info["auction"] == "Copart" and base_info["lot_number"]:
            copart_data = await _fetch_copart_json(client, base_info["lot_number"], base_info["domain"])
            if copart_data:
                result.update({k: v for k, v in copart_data.items() if v not in ("", None, [])})
                result["parsed_ok"] = bool(copart_data.get("vin") or copart_data.get("bid") or copart_data.get("image_url"))

    result["message"] = (
        "Дані лоту підтягнуто автоматично."
        if result["parsed_ok"]
        else "Аукціон обмежив автопарсинг з цього IP — перевірте штат локації та ставку вручну."
    )
    return result
