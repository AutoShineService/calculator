(() => {
  "use strict";

  const RENDER_API_BASE = "https://autoshine-calc-api.onrender.com";
  const SCAN_API_URL = RENDER_API_BASE
    ? `${RENDER_API_BASE.replace(/\/+$/, "")}/api/scan-lot`
    : "/api/scan-lot";
  const PROXY_IMG_URL = RENDER_API_BASE
    ? `${RENDER_API_BASE.replace(/\/+$/, "")}/api/proxy-image`
    : "/api/proxy-image";
  const VIN_PHOTOS_URL = RENDER_API_BASE
    ? `${RENDER_API_BASE.replace(/\/+$/, "")}/api/vin-photos`
    : "/api/vin-photos";

  const {
    PRICING: CFG,
    STATES,
    STATE_MAP,
    auctionFee,
    deliveryCost,
    canadaFee,
    customs,
    pensionFund,
    tempSurcharge,
    sumTotal,
  } = window.AutoShineCalc;

  const $ = (id) => document.getElementById(id);
  const els = Object.fromEntries(
    [
      "lotUrlInput", "clearUrlBtn", "scanLotBtn", "scanStatus", "lotGallery", "lotPhotoBox", "lotThumbs",
      "lotPhotoPlaceholder", "lotTitleDisplay", "vinInput", "copyVinBtn", "copyEstimateBtn", "printPdfBtn",
      "yearInput", "bidInput", "stateSelect", "engineSelect", "volumeInput", "auctionFeeInput",
      "deliveryKlaipedaInput", "bodyTypeGroup", "bodyHint", "mandatoryInsuranceCheck", "storageInput",
      "expeditionInput", "towKlaipedaLvivInput", "lvivKharkivInput", "customsInput", "customsHint",
      "certInput", "pfInput", "serviceInput", "extraSurchargeInput", "commentInput", "totalCostDisplay",
      "summaryBreakdown", "metaVolume", "metaFuel", "metaLocation", "lotDetails", "lotWarnings",
    ].map((id) => [id, $(id)])
  );

  let selectedBodyType = "standard";
  let manualAuctionFee = false;
  let manualDelivery = false;
  let manualCustoms = false;
  let manualPf = false;
  let autoSurcharge = false;
  let lastBreakdown = [];
  let scanToken = 0;
  let hasRenderedPhotos = false;
  const known = { volume: false, fuel: false, year: false };

  function num(input, fallback = 0) {
    const v = parseFloat(String(input?.value ?? "").replace(",", "."));
    return Number.isFinite(v) && v >= 0 ? v : fallback;
  }

  function parseNumber(val) {
    if (typeof val === "number") return Number.isFinite(val) ? val : 0;
    if (typeof val !== "string") return 0;
    const cleaned = val.replace(/[^0-9.,-]/g, "").replace(",", ".");
    const n = parseFloat(cleaned);
    return Number.isFinite(n) ? n : 0;
  }

  function normalizeEngine(rawEngine, rawFuel) {
    const src = `${rawEngine || ""} ${rawFuel || ""}`.toLowerCase();
    if (/diesel|дизел/i.test(src)) return "diesel";
    if (/electric|elect|ev\b|електр/i.test(src) && !/gas|petrol|hybrid|бенз/i.test(src)) return "electric";
    return "gasoline";
  }

  function normalizeStateCode(rawState, rawLocation) {
    const direct = String(rawState || "").trim().toUpperCase();
    if (direct && STATE_MAP[direct]) return direct;

    const loc = String(rawLocation || "").toLowerCase();
    if (!loc) return "";

    const twoLetterMatch = loc.match(/\b([a-z]{2})\b/i);
    if (twoLetterMatch && STATE_MAP[twoLetterMatch[1].toUpperCase()]) {
      return twoLetterMatch[1].toUpperCase();
    }

    for (const [code, name] of STATES) {
      if (loc.includes(name.toLowerCase())) return code;
    }
    return "";
  }

  function normalizeLotUrl(rawUrl) {
    const trimmed = String(rawUrl || "").trim();
    if (!trimmed) return "";
    const fixedPath = trimmed.replace(/\/VehilceDetail\//i, "/VehicleDetail/");
    try {
      const u = new URL(fixedPath);
      u.pathname = u.pathname.replace(/\/VehilceDetail\//i, "/VehicleDetail/");
      return u.toString();
    } catch {
      return fixedPath;
    }
  }

  function normalizeLotPayload(raw) {
    if (!raw || typeof raw !== "object") return {};
    const src = raw.lot || raw.data || raw.info || raw;
    const images = Array.isArray(raw.images)
      ? raw.images
      : Array.isArray(src.images)
        ? src.images
        : Array.isArray(src.photos)
          ? src.photos
          : Array.isArray(src.photo_urls)
            ? src.photo_urls
            : [];

    const bidCandidate = parseNumber(
      raw.bid ?? src.bid ?? raw.price ?? src.current_bid ?? raw.high_bid ?? raw.buy_it_now
    );

    return {
      lot_number: src.lot_number || raw.lot_number || src.lotId || "",
      title: src.title || raw.title || [src.year, src.make, src.model, src.trim].filter(Boolean).join(" ").trim(),
      vin: String(src.vin || raw.vin || src.vin_code || "").trim().toUpperCase(),
      year: parseInt(src.year || raw.year || src.model_year, 10) || null,
      bid: bidCandidate > 0 ? bidCandidate : 0,
      engine: normalizeEngine(src.engine || raw.engine, src.fuel || src.fuel_type || raw.fuel_type),
      volume: src.volume ?? raw.volume ?? src.engine_volume ?? src.displacement ?? "",
      state: normalizeStateCode(
        src.state || raw.state || src.state_code || src.location_state,
        src.location || raw.location || src.yard || src.city
      ),
      images,
      image_url: src.image_url || raw.image_url || images[0] || "",
      details: Array.isArray(src.details) ? src.details : Array.isArray(raw.details) ? raw.details : [],
      primary_damage: src.primary_damage || raw.primary_damage || "",
      secondary_damage: src.secondary_damage || raw.secondary_damage || "",
      seller_type: src.seller_type || raw.seller_type || "",
      doc_type: src.doc_type || raw.doc_type || src.cert || "",
      found_in_archive: Boolean(raw.found_in_archive ?? src.found_in_archive),
    };
  }

  function fmt(amount) {
    return `${Math.round(amount).toLocaleString("uk-UA").replace(/\u00a0/g, " ")}$`;
  }

  function setStatus(text, isError = false) {
    if (!els.scanStatus) return;
    els.scanStatus.hidden = !text;
    els.scanStatus.textContent = text || "";
    els.scanStatus.style.color = isError ? "#b91c1c" : "";
  }

  function isVin(s) {
    return /^[A-HJ-NPR-Z0-9]{17}$/i.test((s || "").trim());
  }

  function normalizeVolume(v) {
    const n = parseNumber(v);
    if (!Number.isFinite(n) || n <= 0) return 0;
    return n > 20 ? Math.round(n / 100) / 10 : n;
  }

  function isValidUrl(u) {
    return typeof u === "string" && /^https?:\/\//i.test(u.trim());
  }

  function toProxiedUrl(url) {
    return `${PROXY_IMG_URL}?url=${encodeURIComponent(url.trim())}`;
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function resetMainPhoto() {
    els.lotPhotoBox?.querySelectorAll("img").forEach((n) => n.remove());
    if (els.lotPhotoPlaceholder) els.lotPhotoPlaceholder.hidden = false;
    hasRenderedPhotos = false;
  }

  function resolveWorkingImage(url, onReady) {
    const clean = url.trim();
    const tryUrl = (candidate, allowProxy) => {
      const tester = new Image();
      tester.referrerPolicy = "no-referrer";
      tester.onload = () => {
        if (tester.naturalWidth > 40 && tester.naturalHeight > 40) {
          onReady(candidate);
        } else if (allowProxy) {
          tryUrl(toProxiedUrl(clean), false);
        } else {
          onReady("");
        }
      };
      tester.onerror = () => {
        if (allowProxy) {
          tryUrl(toProxiedUrl(clean), false);
        } else {
          onReady("");
        }
      };
      tester.src = candidate;
    };
    tryUrl(clean, true);
  }

  function setMainDisplaySrc(workingSrc, token) {
    if (token !== scanToken || !workingSrc || !els.lotPhotoBox) return;
    els.lotPhotoBox.querySelectorAll("img").forEach((n) => n.remove());
    const img = document.createElement("img");
    img.className = "lot-main-img";
    img.alt = "Фото авто";
    img.referrerPolicy = "no-referrer";
    img.src = workingSrc;
    if (els.lotPhotoPlaceholder) els.lotPhotoPlaceholder.hidden = true;
    hasRenderedPhotos = true;
    els.lotPhotoBox.append(img);
  }

  function renderGallery(images, token = scanToken) {
    const unique = [...new Set((images || []).filter(isValidUrl))].slice(0, 14);
    if (!els.lotThumbs) return;
    els.lotThumbs.replaceChildren();
    els.lotThumbs.hidden = true;
    resetMainPhoto();

    if (!unique.length) return;

    let mainAssigned = false;
    const loadedEntries = [];

    unique.forEach((rawUrl) => {
      resolveWorkingImage(rawUrl, (workingSrc) => {
        if (token !== scanToken || !workingSrc) return;
        const idx = loadedEntries.length;
        loadedEntries.push(workingSrc);

        const thumb = document.createElement("img");
        thumb.alt = `Фото ${idx + 1}`;
        thumb.referrerPolicy = "no-referrer";
        thumb.src = workingSrc;
        if (!mainAssigned) {
          mainAssigned = true;
          thumb.classList.add("is-selected");
          setMainDisplaySrc(workingSrc, token);
        }
        thumb.addEventListener("click", () => {
          if (token !== scanToken) return;
          [...els.lotThumbs.children].forEach((n) => n.classList.remove("is-selected"));
          thumb.classList.add("is-selected");
          setMainDisplaySrc(workingSrc, token);
        });
        els.lotThumbs.append(thumb);
        els.lotThumbs.hidden = els.lotThumbs.children.length === 0;
      });
    });
  }

  async function fetchVinPhotos(vin, extraQuery = "") {
    const clean = (vin || "").trim().toUpperCase();
    if (!isVin(clean)) return [];
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), 14000);
    try {
      const qs = new URLSearchParams({ vin: clean });
      if (extraQuery.trim()) qs.set("q", extraQuery.trim());
      const r = await fetch(`${VIN_PHOTOS_URL}?${qs.toString()}`, { signal: ctrl.signal });
      if (!r.ok) return [];
      const data = await r.json();
      return Array.isArray(data?.images) ? data.images.filter(isValidUrl) : [];
    } catch {
      return [];
    } finally {
      clearTimeout(t);
    }
  }

  function initStaticUi() {
    const nowYear = new Date().getFullYear();
    if (els.stateSelect) {
      els.stateSelect.append(new Option(`США — базовий (${fmt(CFG.defaultDelivery)})`, ""));
      STATES.forEach(([code, name, price, region]) => {
        const suffix = region === "CA" ? ", Canada" : "";
        els.stateSelect.append(new Option(`${code} — ${name}${suffix} (${fmt(price)})`, code));
      });
    }
    if (els.yearInput) {
      els.yearInput.max = String(nowYear + 1);
      els.yearInput.value = String(nowYear + CFG.defaults.yearOffset);
    }
    if (els.volumeInput) els.volumeInput.value = CFG.defaults.volume.toFixed(1);
    if (els.deliveryKlaipedaInput) els.deliveryKlaipedaInput.value = String(CFG.defaultDelivery);
    if (els.storageInput) els.storageInput.value = String(CFG.defaults.storage);
    if (els.expeditionInput) els.expeditionInput.value = String(CFG.defaults.expedition);
    if (els.towKlaipedaLvivInput) els.towKlaipedaLvivInput.value = String(CFG.defaults.towKlaipedaLviv);
    if (els.lvivKharkivInput) els.lvivKharkivInput.value = String(CFG.defaults.lvivKharkiv);
    if (els.certInput) els.certInput.value = String(CFG.defaults.cert);
    if (els.pfInput) els.pfInput.value = String(CFG.defaults.pf);
    if (els.serviceInput) els.serviceInput.value = String(CFG.defaults.service);
    if (els.extraSurchargeInput) els.extraSurchargeInput.value = String(CFG.defaults.extra);

    document.querySelectorAll(".js-insurance").forEach((n) => (n.textContent = String(CFG.insurance)));
    document.querySelectorAll(".js-year").forEach((n) => (n.textContent = String(nowYear)));
  }

  function recalculate() {
    const nowYear = new Date().getFullYear();
    const year = Math.round(num(els.yearInput, nowYear + CFG.defaults.yearOffset));
    const bid = num(els.bidInput, 0);
    const state = els.stateSelect?.value || "";
    const engine = els.engineSelect?.value || "gasoline";
    const volume = num(els.volumeInput, 0);

    if (!manualAuctionFee && els.auctionFeeInput) els.auctionFeeInput.value = auctionFee(bid);
    const fee = num(els.auctionFeeInput, 0);

    if (!manualDelivery && els.deliveryKlaipedaInput) {
      els.deliveryKlaipedaInput.value = deliveryCost(state, selectedBodyType);
    }
    const delivery = num(els.deliveryKlaipedaInput, 0);

    const insurance = els.mandatoryInsuranceCheck?.checked ? CFG.insurance : 0;

    const auto = customs({ bid, auctionFee: fee, delivery, insurance, year, engine, volume, nowYear });
    if (!manualCustoms && els.customsInput) els.customsInput.value = auto.total;
    const customsTotal = num(els.customsInput, 0);

    const autoPf = typeof pensionFund === "function"
      ? pensionFund({ bid, auctionFee: fee, bodyType: selectedBodyType })
      : num(els.pfInput, CFG.defaults.pf);
    if (!manualPf && els.pfInput) {
      els.pfInput.value = bid > 0 ? autoPf : CFG.defaults.pf;
    }
    const pfTotal = num(els.pfInput, 0);

    const canadaTotal = typeof canadaFee === "function" ? canadaFee(state, bid, fee) : 0;

    const v = {
      bid,
      auctionFee: fee,
      delivery,
      insurance,
      storage: num(els.storageInput),
      expedition: num(els.expeditionInput),
      towKlaipedaLviv: num(els.towKlaipedaLvivInput),
      lvivKharkiv: num(els.lvivKharkivInput),
      customs: customsTotal,
      cert: num(els.certInput),
      pf: pfTotal,
      service: num(els.serviceInput),
      extra: num(els.extraSurchargeInput),
      canada: canadaTotal,
    };
    if (els.totalCostDisplay) els.totalCostDisplay.textContent = fmt(sumTotal(v));

    const fuelLabels = { gasoline: "Бензин", diesel: "Дизель", electric: "Електро" };
    if (els.metaVolume) els.metaVolume.textContent = volume > 0 ? `${volume.toFixed(1)} л` : "—";
    if (els.metaFuel) els.metaFuel.textContent = fuelLabels[engine] || engine;
    const st = STATE_MAP[state];
    if (els.metaLocation) els.metaLocation.textContent = st ? `${st.code} — ${st.name}` : "США (базовий тариф)";
    if (els.customsHint) {
      els.customsHint.textContent = auto.manual
        ? "Для електромобілів розмитнення вводиться вручну"
        : bid > 0
          ? `Мито ${fmt(auto.duty)} · акциз ${fmt(auto.excise)} · ПДВ ${fmt(auto.vat)}`
          : "Мито + акциз + ПДВ розраховуються автоматично після введення ставки";
    }

    lastBreakdown = [
      ["Ставка", v.bid],
      ["Збір аукціону", v.auctionFee],
      ["Доставка до Klaipėda", v.delivery],
      ["HST TAX (Канада)", v.canada],
      ["Страхування по фото з аукціону", v.insurance],
      ["Стоянка в Клайпеді", v.storage],
      ["Експедиція", v.expedition],
      ["Евакуатор Клайпеда — Львів", v.towKlaipedaLviv],
      ["Доставка Львів — Харків", v.lvivKharkiv],
      ["Розмитнення", v.customs],
      ["Сертифікація", v.cert],
      ["Пенсійний фонд", v.pf],
      ["Послуги компанії", v.service],
      ["Додаткові платежі", v.extra],
    ].filter(([label, value]) => value > 0 || ["Ставка", "Збір аукціону", "Доставка до Klaipėda", "Розмитнення"].includes(label));
    if (els.summaryBreakdown) {
      els.summaryBreakdown.textContent = lastBreakdown.map(([l, a]) => `${l}: ${fmt(a)}`).join(" · ");
    }
  }

  function parseLotUrl(rawUrl) {
    const normalized = normalizeLotUrl(rawUrl);
    const out = { lot_number: "", title: "", year: null, state: "" };
    let url;
    try { url = new URL(normalized); } catch { return out; }
    const path = url.pathname;
    out.lot_number = (
      path.match(/\/lot\/(\d+)/i) ||
      path.match(/\/VehicleDetail\/(\d+)/i) ||
      path.match(/\/(\d{6,10})(?:[-_/]|$)/) ||
      path.match(/(\d{7,10})/) ||
      []
    )[1] || "";

    const ignored = new Set(["lot", "vehicledetail", "catalog", "cars", "auto"]);
    const slug = path.split("/").filter((p) => p && !/^\d+(?:[-_][A-Za-z0-9]+|~\w+)?$/.test(p) && !ignored.has(p.toLowerCase())).pop() || "";
    const words = slug.replace(/\.html?$/i, "").split(/[-_]+/).filter(Boolean);
    const yi = words.findIndex((w) => /^(19|20)\d{2}$/.test(w));
    if (yi >= 0) out.year = parseInt(words[yi], 10);

    for (let i = words.length - 2; i > Math.max(yi, 0); i--) {
      if (STATE_MAP[words[i].toUpperCase()] && words[i].length === 2) {
        out.state = words[i].toUpperCase();
        break;
      }
    }
    const dropped = new Set(["clean", "salvage", "title", "certificate", "of", "destruction"]);
    const titleWords = yi >= 0 ? words.slice(yi) : words.filter((w) => !dropped.has(w.toLowerCase()));
    const cut = out.state ? titleWords.findIndex((w) => w.toUpperCase() === out.state) : -1;
    out.title = (cut > 0 ? titleWords.slice(0, cut) : titleWords).join(" ").toUpperCase();
    return out;
  }

  function renderDetails(details) {
    if (!els.lotDetails) return;
    els.lotDetails.replaceChildren();
    (details || []).forEach(({ label, value }) => {
      if (value === undefined || value === null || String(value).trim() === "") return;
      const row = el("div", "lot-meta__row");
      row.append(el("span", "", label), el("strong", "", String(value)));
      els.lotDetails.append(row);
    });
  }

  function renderWarnings(items) {
    if (!els.lotWarnings) return;
    els.lotWarnings.replaceChildren();
    items.forEach(({ level, title, text }) => {
      const box = el("div", `doc-box doc-box--${level}`);
      box.append(el("div", "doc-box__title", title), el("p", "", text));
      els.lotWarnings.append(box);
    });
  }

  function buildWarnings(d) {
    const w = [];
    const damage = `${d.primary_damage || ""} ${d.secondary_damage || ""}`;
    if (d.engine === "electric" || /water|flood/i.test(damage)) {
      w.push({ level: "danger", title: "Waterflood / Electro", text: "НЕ купувати без підтвердження компанії." });
    }
    if (d.seller_type && /dealer|дилер/i.test(d.seller_type)) {
      w.push({ level: "danger", title: "Продавець — Дилер", text: "Дилер не є надійною особою. Для уточнення інформації зверніться до робочого чату." });
    }
    if (/non-?repairable|destruction|junk|parts only/i.test(d.doc_type || "")) {
      w.push({ level: "danger", title: "Нестандартні документи", text: "Такі документи аукціону можуть потребувати додаткових витрат на оформлення та не завжди дозволяють експорт." });
    }
    return w;
  }

  function applyTempSurcharge(title) {
    const amount = tempSurcharge(title);
    if (!els.extraSurchargeInput) return;
    if (amount > 0) {
      els.extraSurchargeInput.value = amount;
      autoSurcharge = true;
    } else if (autoSurcharge) {
      els.extraSurchargeInput.value = 0;
      autoSurcharge = false;
    }
  }

  function applyLot(d, shouldRecalc = true, token = scanToken) {
    const title = d.title || [d.year, d.make, d.model].filter(Boolean).join(" ").toUpperCase();
    if (title && els.lotTitleDisplay) els.lotTitleDisplay.textContent = title;
    if (d.vin && isVin(d.vin) && els.vinInput) els.vinInput.value = d.vin.toUpperCase();
    if (d.year && els.yearInput) { els.yearInput.value = d.year; known.year = true; }
    if (d.bid > 0 && els.bidInput) {
      els.bidInput.value = d.bid;
      manualAuctionFee = false;
      manualCustoms = false;
      manualPf = false;
    }
    if (["gasoline", "diesel", "electric"].includes(d.engine) && els.engineSelect) {
      els.engineSelect.value = d.engine;
      known.fuel = true;
    }
    const vol = normalizeVolume(d.volume);
    if (vol > 0 && els.volumeInput) {
      els.volumeInput.value = vol.toFixed(1);
      known.volume = true;
    }
    if (d.state && STATE_MAP[d.state] && els.stateSelect) {
      els.stateSelect.value = d.state;
      manualDelivery = false;
    }
    if (Array.isArray(d.images) && d.images.length) renderGallery(d.images, token);
    else if (d.image_url) renderGallery([d.image_url], token);
    if (Array.isArray(d.details)) renderDetails(d.details);
    renderWarnings(buildWarnings(d));
    applyTempSurcharge(title);
    manualCustoms = false;
    manualPf = false;
    if (shouldRecalc) recalculate();
  }

  function resetLotView() {
    known.volume = false;
    known.fuel = false;
    known.year = false;
    if (els.vinInput) els.vinInput.value = "";
    if (els.lotTitleDisplay) els.lotTitleDisplay.textContent = "Ручний розрахунок автомобіля";
    if (els.bodyHint) els.bodyHint.hidden = true;
    renderGallery([]);
    renderDetails([]);
    renderWarnings([]);
    applyTempSurcharge("");
    manualDelivery = false;
    manualPf = false;
  }

  async function fetchRemote(url, notes) {
    if (!SCAN_API_URL) {
      notes.push("Бекенд не налаштовано — використано лише дані з посилання.");
      return null;
    }
    const ctrl = new AbortController();
    const hardTimeout = setTimeout(() => ctrl.abort(), 28000);
    const slowHint = setTimeout(() => setStatus("Сервер прокидається на Render — зачекайте кілька секунд…"), 2500);
    try {
      const resp = await fetch(SCAN_API_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
        signal: ctrl.signal,
      });
      if (!resp.ok) {
        let detail = `HTTP ${resp.status}`;
        try { detail = (await resp.json()).detail || detail; } catch {}
        throw new Error(detail);
      }
      return await resp.json();
    } catch (e) {
      notes.push(`Бекенд недоступний (${e.name === "AbortError" ? "таймаут" : e.message}) — використано дані з посилання.`);
      return null;
    } finally {
      clearTimeout(hardTimeout);
      clearTimeout(slowHint);
    }
  }

  async function decodeVin(vin) {
    const clean = (vin || "").trim().toUpperCase();
    if (!isVin(clean)) return null;
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), 6000);
    try {
      const r = await fetch(`https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/${encodeURIComponent(clean)}?format=json`, { signal: ctrl.signal });
      if (!r.ok) return null;
      const x = (await r.json()).Results?.[0];
      return x && x.Make ? x : null;
    } catch {
      return null;
    } finally {
      clearTimeout(t);
    }
  }

  function applyDecodedVin(x, shouldRecalc = true) {
    const vol = normalizeVolume(x.DisplacementL);
    if (vol > 0 && !known.volume && els.volumeInput) { els.volumeInput.value = vol.toFixed(1); known.volume = true; }
    const fuel = (x.FuelTypePrimary || "").toLowerCase();
    if (!known.fuel && fuel && els.engineSelect) {
      els.engineSelect.value = fuel.includes("diesel")
        ? "diesel"
        : fuel.includes("electric") && !/gasoline/i.test(x.FuelTypeSecondary || "")
          ? "electric"
          : "gasoline";
      known.fuel = true;
    }
    if (!known.year && x.ModelYear && els.yearInput) { els.yearInput.value = x.ModelYear; known.year = true; }

    const body = x.BodyClass || "";
    let hint = "";
    if (/pickup/i.test(body)) hint = "За VIN це пікап — перевірте габарити (Pickup +50% доставки).";
    else if (/motorcycle/i.test(body)) hint = "За VIN це мотоцикл — оберіть Motorcycle.";
    else if (/sport utility|crossover|suv|multi-purpose/i.test(body)) hint = "За VIN це SUV/кросовер — за потреби оберіть Crossover (+100$).";
    if (els.bodyHint) {
      els.bodyHint.hidden = !hint;
      els.bodyHint.textContent = hint;
    }

    if (els.lotTitleDisplay && (!els.lotTitleDisplay.textContent || els.lotTitleDisplay.textContent === "Ручний розрахунок автомобіля")) {
      els.lotTitleDisplay.textContent = [x.ModelYear, x.Make, x.Model, x.Trim].filter(Boolean).join(" ").toUpperCase();
    }
    const extra = [
      { label: "VIN-декодер: марка / модель", value: [x.Make, x.Model, x.Trim].filter(Boolean).join(" ") },
      { label: "Тип кузова (VIN)", value: body },
      { label: "Привід (VIN)", value: x.DriveType },
      { label: "Циліндрів (VIN)", value: x.EngineCylinders },
    ];
    const existing = els.lotDetails
      ? [...els.lotDetails.querySelectorAll(".lot-meta__row")].map((r) => ({
          label: r.children[0].textContent,
          value: r.children[1].textContent,
        }))
      : [];
    const labels = new Set(existing.map((e) => e.label));
    renderDetails([...existing, ...extra.filter((e) => !labels.has(e.label))]);
    if (shouldRecalc) recalculate();
  }

  async function maybeLoadVinPhotos(vin, token, decoded = null) {
    if (!isVin(vin) || hasRenderedPhotos) return;
    const extra = decoded ? [decoded.ModelYear, decoded.Make, decoded.Model].filter(Boolean).join(" ") : (els.lotTitleDisplay?.textContent || "");
    const photos = await fetchVinPhotos(vin, extra);
    if (token !== scanToken || hasRenderedPhotos || !photos.length) return;
    renderGallery(photos, token);
  }

  function classifyInput(raw) {
    const s = (raw || "").trim();
    if (isVin(s)) return { kind: "vin", vin: s.toUpperCase() };
    if (/^\d{7,10}$/.test(s)) return { kind: "url", url: `https://www.copart.com/lot/${s}` };
    if (/^https?:\/\//i.test(s)) return { kind: "url", url: normalizeLotUrl(s) };
    return { kind: "invalid" };
  }

  async function scanLot() {
    const input = classifyInput(els.lotUrlInput?.value || "");
    if (input.kind === "invalid") {
      setStatus("Вставте посилання на лот (http/https), номер лоту або 17-значний VIN.", true);
      return;
    }
    const token = ++scanToken;
    const notes = [];
    if (els.scanLotBtn) els.scanLotBtn.disabled = true;
    resetLotView();
    setStatus("Сканування лоту…");

    try {
      let data = {};
      if (input.kind === "url") {
        if (els.lotUrlInput && els.lotUrlInput.value.trim() !== input.url) {
          els.lotUrlInput.value = input.url;
        }
        data = parseLotUrl(input.url);
        applyLot(data, false, token);
        const remote = await fetchRemote(input.url, notes);
        if (token !== scanToken) return;
        if (remote) {
          const normalized = normalizeLotPayload(remote);
          const clean = Object.fromEntries(
            Object.entries(normalized).filter(([, v]) => v !== "" && v !== null && v !== 0 && !(Array.isArray(v) && !v.length))
          );
          data = { ...data, ...clean };
          applyLot(data, false, token);
          notes.unshift(remote.message || (remote.parsed_ok ? "Дані лоту підтягнуто автоматично." : "Аукціон не віддав повні дані — перевірте штат і ставку вручну."));
        }
      } else {
        data = { vin: input.vin };
        if (els.vinInput) els.vinInput.value = input.vin;
        applyLot(data, false, token);
      }

      const rawVin = String(data.vin || (els.vinInput?.value || "")).trim().toUpperCase();
      const vin = isVin(rawVin) ? rawVin : "";
      if (vin) {
        const decoded = await decodeVin(vin);
        if (token !== scanToken) return;
        if (decoded) {
          applyDecodedVin(decoded, false);
          notes.push("VIN розшифровано (NHTSA).");
        } else if (input.kind === "vin") {
          notes.push("VIN не розпізнано в базі NHTSA.");
        }
        await maybeLoadVinPhotos(vin, token, decoded);
        if (token !== scanToken) return;
      } else if (input.kind === "url") {
        notes.push(
          rawVin.includes("*")
            ? "Аукціон приховав частину VIN — введіть повний 17-значний код вручну."
            : "VIN не отримано — введіть його вручну для розшифровки."
        );
      }
      recalculate();
      setStatus(notes.join(" "));
    } finally {
      if (token === scanToken && els.scanLotBtn) els.scanLotBtn.disabled = false;
    }
  }

  function buildEstimateText() {
    const comment = els.commentInput?.value.trim() || "";
    const vin = els.vinInput?.value.trim() || "";
    return [
      els.lotTitleDisplay?.textContent || "",
      vin ? `VIN: ${vin}` : "",
      "",
      ...lastBreakdown.map(([l, a]) => `${l}: ${fmt(a)}`),
      comment ? `\nПримітка: ${comment}` : "",
      `\nЗагальна вартість: ${els.totalCostDisplay?.textContent || "0$"}`,
    ].filter((x, i, a) => x !== "" || (a[i - 1] !== "" && i > 0)).join("\n");
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.append(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    }
  }

  function flash(btn, text, original) {
    if (!btn) return;
    btn.textContent = text;
    setTimeout(() => (btn.textContent = original), 1500);
  }

  els.scanLotBtn?.addEventListener("click", scanLot);
  els.lotUrlInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); scanLot(); }
  });
  els.clearUrlBtn?.addEventListener("click", () => {
    if (els.lotUrlInput) els.lotUrlInput.value = "";
    setStatus("");
  });

  els.vinInput?.addEventListener("change", async () => {
    const raw = els.vinInput.value.trim();
    if (/^\d{7,10}$/.test(raw)) {
      if (els.lotUrlInput) els.lotUrlInput.value = raw;
      scanLot();
      return;
    }
    if (!isVin(raw)) return;
    const cleanVin = raw.toUpperCase();
    els.vinInput.value = cleanVin;
    const token = ++scanToken;
    setStatus("Розшифровка VIN…");
    const decoded = await decodeVin(cleanVin);
    if (token !== scanToken) return;
    if (decoded) {
      applyDecodedVin(decoded, true);
      await maybeLoadVinPhotos(cleanVin, token, decoded);
      if (token !== scanToken) return;
      setStatus("VIN розшифровано (NHTSA).");
    } else {
      await maybeLoadVinPhotos(cleanVin, token, null);
      if (token !== scanToken) return;
      setStatus("VIN не розпізнано в базі NHTSA.", true);
    }
  });

  els.bodyTypeGroup?.addEventListener("click", (e) => {
    const btn = e.target.closest(".body-btn");
    if (!btn) return;
    selectedBodyType = btn.dataset.body;
    document.querySelectorAll(".body-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
    if (selectedBodyType === "motorcycle") {
      if (els.expeditionInput) els.expeditionInput.value = "260";
      if (els.towKlaipedaLvivInput) els.towKlaipedaLvivInput.value = "550";
    } else {
      if (els.expeditionInput && els.expeditionInput.value === "260") {
        els.expeditionInput.value = String(CFG.defaults.expedition);
      }
      if (els.towKlaipedaLvivInput && els.towKlaipedaLvivInput.value === "550") {
        els.towKlaipedaLvivInput.value = String(CFG.defaults.towKlaipedaLviv);
      }
    }
    manualDelivery = false;
    manualPf = false;
    recalculate();
  });

  [
    els.mandatoryInsuranceCheck, els.storageInput, els.expeditionInput, els.towKlaipedaLvivInput,
    els.lvivKharkivInput, els.certInput, els.serviceInput,
  ].forEach((n) => {
    n?.addEventListener("input", recalculate);
    n?.addEventListener("change", recalculate);
  });

  els.pfInput?.addEventListener("input", () => {
    manualPf = true;
    recalculate();
  });

  [els.yearInput, els.engineSelect, els.volumeInput].forEach((n) => {
    const handler = () => {
      manualCustoms = false;
      manualPf = false;
      recalculate();
    };
    n?.addEventListener("input", handler);
    n?.addEventListener("change", handler);
  });
  els.engineSelect?.addEventListener("change", () => { known.fuel = true; });
  els.volumeInput?.addEventListener("input", () => { known.volume = true; });

  els.extraSurchargeInput?.addEventListener("input", () => { autoSurcharge = false; recalculate(); });
  els.stateSelect?.addEventListener("change", () => { manualDelivery = false; recalculate(); });

  els.bidInput?.addEventListener("input", () => {
    manualAuctionFee = false;
    manualCustoms = false;
    manualPf = false;
    recalculate();
  });
  els.auctionFeeInput?.addEventListener("input", () => {
    manualAuctionFee = true;
    manualCustoms = false;
    manualPf = false;
    recalculate();
  });
  els.deliveryKlaipedaInput?.addEventListener("input", () => {
    manualDelivery = true;
    manualCustoms = false;
    recalculate();
  });
  els.customsInput?.addEventListener("input", () => {
    manualCustoms = true;
    recalculate();
  });

  els.copyVinBtn?.addEventListener("click", async () => {
    const vin = els.vinInput?.value.trim() || "";
    if (!vin) return;
    if (await copyText(vin)) flash(els.copyVinBtn, "Скопійовано", "Копіювати VIN");
  });
  els.copyEstimateBtn?.addEventListener("click", async () => {
    if (await copyText(buildEstimateText())) flash(els.copyEstimateBtn, "Кошторис скопійовано", "Копіювати кошторис");
  });
  els.printPdfBtn?.addEventListener("click", () => window.print());

  initStaticUi();
  recalculate();
})();
(() => {
  "use strict";

  const RENDER_API_BASE = "https://autoshine-calc-api.onrender.com";
  const SCAN_API_URL = RENDER_API_BASE
    ? `${RENDER_API_BASE.replace(/\/+$/, "")}/api/scan-lot`
    : "/api/scan-lot";
  const PROXY_IMG_URL = RENDER_API_BASE
    ? `${RENDER_API_BASE.replace(/\/+$/, "")}/api/proxy-image`
    : "/api/proxy-image";
  const VIN_PHOTOS_URL = RENDER_API_BASE
    ? `${RENDER_API_BASE.replace(/\/+$/, "")}/api/vin-photos`
    : "/api/vin-photos";

  const {
    PRICING: CFG,
    STATES,
    STATE_MAP,
    auctionFee,
    deliveryCost,
    canadaFee,
    customs,
    pensionFund,
    tempSurcharge,
    sumTotal,
  } = window.AutoShineCalc;

  const $ = (id) => document.getElementById(id);
  const els = Object.fromEntries(
    [
      "lotUrlInput", "clearUrlBtn", "scanLotBtn", "scanStatus", "lotGallery", "lotPhotoBox", "lotThumbs",
      "lotPhotoPlaceholder", "lotTitleDisplay", "vinInput", "copyVinBtn", "copyEstimateBtn", "printPdfBtn",
      "yearInput", "bidInput", "stateSelect", "engineSelect", "volumeInput", "auctionFeeInput",
      "deliveryKlaipedaInput", "bodyTypeGroup", "bodyHint", "mandatoryInsuranceCheck", "storageInput",
      "expeditionInput", "towKlaipedaLvivInput", "lvivKharkivInput", "customsInput", "customsHint",
      "certInput", "pfInput", "serviceInput", "extraSurchargeInput", "commentInput", "totalCostDisplay",
      "summaryBreakdown", "metaVolume", "metaFuel", "metaLocation", "lotDetails", "lotWarnings",
    ].map((id) => [id, $(id)])
  );

  let selectedBodyType = "standard";
  let manualAuctionFee = false;
  let manualDelivery = false;
  let manualCustoms = false;
  let manualPf = false;
  let autoSurcharge = false;
  let lastBreakdown = [];
  let scanToken = 0;
  let hasRenderedPhotos = false;
  const known = { volume: false, fuel: false, year: false };

  function num(input, fallback = 0) {
    const v = parseFloat(String(input?.value ?? "").replace(",", "."));
    return Number.isFinite(v) && v >= 0 ? v : fallback;
  }

  function parseNumber(val) {
    if (typeof val === "number") return Number.isFinite(val) ? val : 0;
    if (typeof val !== "string") return 0;
    const cleaned = val.replace(/[^0-9.,-]/g, "").replace(",", ".");
    const n = parseFloat(cleaned);
    return Number.isFinite(n) ? n : 0;
  }

  function normalizeEngine(rawEngine, rawFuel) {
    const src = `${rawEngine || ""} ${rawFuel || ""}`.toLowerCase();
    if (/diesel|дизел/i.test(src)) return "diesel";
    if (/electric|elect|ev\b|електр/i.test(src) && !/gas|petrol|hybrid|бенз/i.test(src)) return "electric";
    return "gasoline";
  }

  function normalizeStateCode(rawState, rawLocation) {
    const direct = String(rawState || "").trim().toUpperCase();
    if (direct && STATE_MAP[direct]) return direct;

    const loc = String(rawLocation || "").toLowerCase();
    if (!loc) return "";

    const twoLetterMatch = loc.match(/\b([a-z]{2})\b/i);
    if (twoLetterMatch && STATE_MAP[twoLetterMatch[1].toUpperCase()]) {
      return twoLetterMatch[1].toUpperCase();
    }

    for (const [code, name] of STATES) {
      if (loc.includes(name.toLowerCase())) return code;
    }
    return "";
  }

  function normalizeLotUrl(rawUrl) {
    const trimmed = String(rawUrl || "").trim();
    if (!trimmed) return "";
    const fixedPath = trimmed.replace(/\/VehilceDetail\//i, "/VehicleDetail/");
    try {
      const u = new URL(fixedPath);
      u.pathname = u.pathname.replace(/\/VehilceDetail\//i, "/VehicleDetail/");
      return u.toString();
    } catch {
      return fixedPath;
    }
  }

  function normalizeLotPayload(raw) {
    if (!raw || typeof raw !== "object") return {};
    const src = raw.lot || raw.data || raw.info || raw;
    const images = Array.isArray(raw.images)
      ? raw.images
      : Array.isArray(src.images)
        ? src.images
        : Array.isArray(src.photos)
          ? src.photos
          : Array.isArray(src.photo_urls)
            ? src.photo_urls
            : [];

    const bidCandidate = parseNumber(
      raw.bid ?? src.bid ?? raw.price ?? src.current_bid ?? raw.high_bid ?? raw.buy_it_now
    );

    return {
      lot_number: src.lot_number || raw.lot_number || src.lotId || "",
      title: src.title || raw.title || [src.year, src.make, src.model, src.trim].filter(Boolean).join(" ").trim(),
      vin: String(src.vin || raw.vin || src.vin_code || "").trim().toUpperCase(),
      year: parseInt(src.year || raw.year || src.model_year, 10) || null,
      bid: bidCandidate > 0 ? bidCandidate : 0,
      engine: normalizeEngine(src.engine || raw.engine, src.fuel || src.fuel_type || raw.fuel_type),
      volume: src.volume ?? raw.volume ?? src.engine_volume ?? src.displacement ?? "",
      state: normalizeStateCode(
        src.state || raw.state || src.state_code || src.location_state,
        src.location || raw.location || src.yard || src.city
      ),
      images,
      image_url: src.image_url || raw.image_url || images[0] || "",
      details: Array.isArray(src.details) ? src.details : Array.isArray(raw.details) ? raw.details : [],
      primary_damage: src.primary_damage || raw.primary_damage || "",
      secondary_damage: src.secondary_damage || raw.secondary_damage || "",
      seller_type: src.seller_type || raw.seller_type || "",
      doc_type: src.doc_type || raw.doc_type || src.cert || "",
      found_in_archive: Boolean(raw.found_in_archive ?? src.found_in_archive),
    };
  }

  function fmt(amount) {
    return `${Math.round(amount).toLocaleString("uk-UA").replace(/\u00a0/g, " ")}$`;
  }

  function setStatus(text, isError = false) {
    if (!els.scanStatus) return;
    els.scanStatus.hidden = !text;
    els.scanStatus.textContent = text || "";
    els.scanStatus.style.color = isError ? "#b91c1c" : "";
  }

  function isVin(s) {
    return /^[A-HJ-NPR-Z0-9]{17}$/i.test((s || "").trim());
  }

  function normalizeVolume(v) {
    const n = parseNumber(v);
    if (!Number.isFinite(n) || n <= 0) return 0;
    return n > 20 ? Math.round(n / 100) / 10 : n;
  }

  function isValidUrl(u) {
    return typeof u === "string" && /^https?:\/\//i.test(u.trim());
  }

  function toProxiedUrl(url) {
    return `${PROXY_IMG_URL}?url=${encodeURIComponent(url.trim())}`;
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function resetMainPhoto() {
    els.lotPhotoBox?.querySelectorAll("img").forEach((n) => n.remove());
    if (els.lotPhotoPlaceholder) els.lotPhotoPlaceholder.hidden = false;
    hasRenderedPhotos = false;
  }

  function resolveWorkingImage(url, onReady) {
    const clean = url.trim();
    const tryUrl = (candidate, allowProxy) => {
      const tester = new Image();
      tester.referrerPolicy = "no-referrer";
      tester.onload = () => {
        if (tester.naturalWidth > 40 && tester.naturalHeight > 40) {
          onReady(candidate);
        } else if (allowProxy) {
          tryUrl(toProxiedUrl(clean), false);
        } else {
          onReady("");
        }
      };
      tester.onerror = () => {
        if (allowProxy) {
          tryUrl(toProxiedUrl(clean), false);
        } else {
          onReady("");
        }
      };
      tester.src = candidate;
    };
    tryUrl(clean, true);
  }

  function setMainDisplaySrc(workingSrc, token) {
    if (token !== scanToken || !workingSrc || !els.lotPhotoBox) return;
    els.lotPhotoBox.querySelectorAll("img").forEach((n) => n.remove());
    const img = document.createElement("img");
    img.className = "lot-main-img";
    img.alt = "Фото авто";
    img.referrerPolicy = "no-referrer";
    img.src = workingSrc;
    if (els.lotPhotoPlaceholder) els.lotPhotoPlaceholder.hidden = true;
    hasRenderedPhotos = true;
    els.lotPhotoBox.append(img);
  }

  function renderGallery(images, token = scanToken) {
    const unique = [...new Set((images || []).filter(isValidUrl))].slice(0, 14);
    if (!els.lotThumbs) return;
    els.lotThumbs.replaceChildren();
    els.lotThumbs.hidden = true;
    resetMainPhoto();

    if (!unique.length) return;

    let mainAssigned = false;
    const loadedEntries = [];

    unique.forEach((rawUrl) => {
      resolveWorkingImage(rawUrl, (workingSrc) => {
        if (token !== scanToken || !workingSrc) return;
        const idx = loadedEntries.length;
        loadedEntries.push(workingSrc);

        const thumb = document.createElement("img");
        thumb.alt = `Фото ${idx + 1}`;
        thumb.referrerPolicy = "no-referrer";
        thumb.src = workingSrc;
        if (!mainAssigned) {
          mainAssigned = true;
          thumb.classList.add("is-selected");
          setMainDisplaySrc(workingSrc, token);
        }
        thumb.addEventListener("click", () => {
          if (token !== scanToken) return;
          [...els.lotThumbs.children].forEach((n) => n.classList.remove("is-selected"));
          thumb.classList.add("is-selected");
          setMainDisplaySrc(workingSrc, token);
        });
        els.lotThumbs.append(thumb);
        els.lotThumbs.hidden = els.lotThumbs.children.length === 0;
      });
    });
  }

  async function fetchVinPhotos(vin, extraQuery = "") {
    const clean = (vin || "").trim().toUpperCase();
    if (!isVin(clean)) return [];
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), 14000);
    try {
      const qs = new URLSearchParams({ vin: clean });
      if (extraQuery.trim()) qs.set("q", extraQuery.trim());
      const r = await fetch(`${VIN_PHOTOS_URL}?${qs.toString()}`, { signal: ctrl.signal });
      if (!r.ok) return [];
      const data = await r.json();
      return Array.isArray(data?.images) ? data.images.filter(isValidUrl) : [];
    } catch {
      return [];
    } finally {
      clearTimeout(t);
    }
  }

  function initStaticUi() {
    const nowYear = new Date().getFullYear();
    if (els.stateSelect) {
      els.stateSelect.append(new Option(`США — базовий (${fmt(CFG.defaultDelivery)})`, ""));
      STATES.forEach(([code, name, price, region]) => {
        const suffix = region === "CA" ? ", Canada" : "";
        els.stateSelect.append(new Option(`${code} — ${name}${suffix} (${fmt(price)})`, code));
      });
    }
    if (els.yearInput) {
      els.yearInput.max = String(nowYear + 1);
      els.yearInput.value = String(nowYear + CFG.defaults.yearOffset);
    }
    if (els.volumeInput) els.volumeInput.value = CFG.defaults.volume.toFixed(1);
    if (els.deliveryKlaipedaInput) els.deliveryKlaipedaInput.value = String(CFG.defaultDelivery);
    if (els.storageInput) els.storageInput.value = String(CFG.defaults.storage);
    if (els.expeditionInput) els.expeditionInput.value = String(CFG.defaults.expedition);
    if (els.towKlaipedaLvivInput) els.towKlaipedaLvivInput.value = String(CFG.defaults.towKlaipedaLviv);
    if (els.lvivKharkivInput) els.lvivKharkivInput.value = String(CFG.defaults.lvivKharkiv);
    if (els.certInput) els.certInput.value = String(CFG.defaults.cert);
    if (els.pfInput) els.pfInput.value = String(CFG.defaults.pf);
    if (els.serviceInput) els.serviceInput.value = String(CFG.defaults.service);
    if (els.extraSurchargeInput) els.extraSurchargeInput.value = String(CFG.defaults.extra);

    document.querySelectorAll(".js-insurance").forEach((n) => (n.textContent = String(CFG.insurance)));
    document.querySelectorAll(".js-year").forEach((n) => (n.textContent = String(nowYear)));
  }

  function recalculate() {
    const nowYear = new Date().getFullYear();
    const year = Math.round(num(els.yearInput, nowYear + CFG.defaults.yearOffset));
    const bid = num(els.bidInput, 0);
    const state = els.stateSelect?.value || "";
    const engine = els.engineSelect?.value || "gasoline";
    const volume = num(els.volumeInput, 0);

    if (!manualAuctionFee && els.auctionFeeInput) els.auctionFeeInput.value = auctionFee(bid);
    const fee = num(els.auctionFeeInput, 0);

    if (!manualDelivery && els.deliveryKlaipedaInput) {
      els.deliveryKlaipedaInput.value = deliveryCost(state, selectedBodyType);
    }
    const delivery = num(els.deliveryKlaipedaInput, 0);

    const insurance = els.mandatoryInsuranceCheck?.checked ? CFG.insurance : 0;

    const auto = customs({ bid, auctionFee: fee, delivery, insurance, year, engine, volume, nowYear });
    if (!manualCustoms && els.customsInput) els.customsInput.value = auto.total;
    const customsTotal = num(els.customsInput, 0);

    const autoPf = typeof pensionFund === "function"
      ? pensionFund({ bid, auctionFee: fee, bodyType: selectedBodyType })
      : num(els.pfInput, CFG.defaults.pf);
    if (!manualPf && els.pfInput) {
      els.pfInput.value = bid > 0 ? autoPf : CFG.defaults.pf;
    }
    const pfTotal = num(els.pfInput, 0);

    const canadaTotal = typeof canadaFee === "function" ? canadaFee(state, bid, fee) : 0;

    const v = {
      bid,
      auctionFee: fee,
      delivery,
      insurance,
      storage: num(els.storageInput),
      expedition: num(els.expeditionInput),
      towKlaipedaLviv: num(els.towKlaipedaLvivInput),
      lvivKharkiv: num(els.lvivKharkivInput),
      customs: customsTotal,
      cert: num(els.certInput),
      pf: pfTotal,
      service: num(els.serviceInput),
      extra: num(els.extraSurchargeInput),
      canada: canadaTotal,
    };
    if (els.totalCostDisplay) els.totalCostDisplay.textContent = fmt(sumTotal(v));

    const fuelLabels = { gasoline: "Бензин", diesel: "Дизель", electric: "Електро" };
    if (els.metaVolume) els.metaVolume.textContent = volume > 0 ? `${volume.toFixed(1)} л` : "—";
    if (els.metaFuel) els.metaFuel.textContent = fuelLabels[engine] || engine;
    const st = STATE_MAP[state];
    if (els.metaLocation) els.metaLocation.textContent = st ? `${st.code} — ${st.name}` : "США (базовий тариф)";
    if (els.customsHint) {
      els.customsHint.textContent = auto.manual
        ? "Для електромобілів розмитнення вводиться вручну"
        : bid > 0
          ? `Мито ${fmt(auto.duty)} · акциз ${fmt(auto.excise)} · ПДВ ${fmt(auto.vat)}`
          : "Мито + акциз + ПДВ розраховуються автоматично після введення ставки";
    }

    lastBreakdown = [
      ["Ставка", v.bid],
      ["Збір аукціону", v.auctionFee],
      ["Доставка до Klaipėda", v.delivery],
      ["HST TAX (Канада)", v.canada],
      ["Страхування по фото з аукціону", v.insurance],
      ["Стоянка в Клайпеді", v.storage],
      ["Експедиція", v.expedition],
      ["Евакуатор Клайпеда — Львів", v.towKlaipedaLviv],
      ["Доставка Львів — Харків", v.lvivKharkiv],
      ["Розмитнення", v.customs],
      ["Сертифікація", v.cert],
      ["Пенсійний фонд", v.pf],
      ["Послуги компанії", v.service],
      ["Додаткові платежі", v.extra],
    ].filter(([label, value]) => value > 0 || ["Ставка", "Збір аукціону", "Доставка до Klaipėda", "Розмитнення"].includes(label));
    if (els.summaryBreakdown) {
      els.summaryBreakdown.textContent = lastBreakdown.map(([l, a]) => `${l}: ${fmt(a)}`).join(" · ");
    }
  }

  function parseLotUrl(rawUrl) {
    const normalized = normalizeLotUrl(rawUrl);
    const out = { lot_number: "", title: "", year: null, state: "" };
    let url;
    try { url = new URL(normalized); } catch { return out; }
    const path = url.pathname;
    out.lot_number = (
      path.match(/\/lot\/(\d+)/i) ||
      path.match(/\/VehicleDetail\/(\d+)/i) ||
      path.match(/\/(\d{6,10})(?:[-_/]|$)/) ||
      path.match(/(\d{7,10})/) ||
      []
    )[1] || "";

    const ignored = new Set(["lot", "vehicledetail", "catalog", "cars", "auto"]);
    const slug = path.split("/").filter((p) => p && !/^\d+(?:[-_][A-Za-z0-9]+|~\w+)?$/.test(p) && !ignored.has(p.toLowerCase())).pop() || "";
    const words = slug.replace(/\.html?$/i, "").split(/[-_]+/).filter(Boolean);
    const yi = words.findIndex((w) => /^(19|20)\d{2}$/.test(w));
    if (yi >= 0) out.year = parseInt(words[yi], 10);

    for (let i = words.length - 2; i > Math.max(yi, 0); i--) {
      if (STATE_MAP[words[i].toUpperCase()] && words[i].length === 2) {
        out.state = words[i].toUpperCase();
        break;
      }
    }
    const dropped = new Set(["clean", "salvage", "title", "certificate", "of", "destruction"]);
    const titleWords = yi >= 0 ? words.slice(yi) : words.filter((w) => !dropped.has(w.toLowerCase()));
    const cut = out.state ? titleWords.findIndex((w) => w.toUpperCase() === out.state) : -1;
    out.title = (cut > 0 ? titleWords.slice(0, cut) : titleWords).join(" ").toUpperCase();
    return out;
  }

  function renderDetails(details) {
    if (!els.lotDetails) return;
    els.lotDetails.replaceChildren();
    (details || []).forEach(({ label, value }) => {
      if (value === undefined || value === null || String(value).trim() === "") return;
      const row = el("div", "lot-meta__row");
      row.append(el("span", "", label), el("strong", "", String(value)));
      els.lotDetails.append(row);
    });
  }

  function renderWarnings(items) {
    if (!els.lotWarnings) return;
    els.lotWarnings.replaceChildren();
    items.forEach(({ level, title, text }) => {
      const box = el("div", `doc-box doc-box--${level}`);
      box.append(el("div", "doc-box__title", title), el("p", "", text));
      els.lotWarnings.append(box);
    });
  }

  function buildWarnings(d) {
    const w = [];
    const damage = `${d.primary_damage || ""} ${d.secondary_damage || ""}`;
    if (d.engine === "electric" || /water|flood/i.test(damage)) {
      w.push({ level: "danger", title: "Waterflood / Electro", text: "НЕ купувати без підтвердження компанії." });
    }
    if (d.seller_type && /dealer|дилер/i.test(d.seller_type)) {
      w.push({ level: "danger", title: "Продавець — Дилер", text: "Дилер не є надійною особою. Для уточнення інформації зверніться до робочого чату." });
    }
    if (/non-?repairable|destruction|junk|parts only/i.test(d.doc_type || "")) {
      w.push({ level: "danger", title: "Нестандартні документи", text: "Такі документи аукціону можуть потребувати додаткових витрат на оформлення та не завжди дозволяють експорт." });
    }
    return w;
  }

  function applyTempSurcharge(title) {
    const amount = tempSurcharge(title);
    if (!els.extraSurchargeInput) return;
    if (amount > 0) {
      els.extraSurchargeInput.value = amount;
      autoSurcharge = true;
    } else if (autoSurcharge) {
      els.extraSurchargeInput.value = 0;
      autoSurcharge = false;
    }
  }

  function applyLot(d, shouldRecalc = true, token = scanToken) {
    const title = d.title || [d.year, d.make, d.model].filter(Boolean).join(" ").toUpperCase();
    if (title && els.lotTitleDisplay) els.lotTitleDisplay.textContent = title;
    if (d.vin && isVin(d.vin) && els.vinInput) els.vinInput.value = d.vin.toUpperCase();
    if (d.year && els.yearInput) { els.yearInput.value = d.year; known.year = true; }
    if (d.bid > 0 && els.bidInput) {
      els.bidInput.value = d.bid;
      manualAuctionFee = false;
      manualCustoms = false;
      manualPf = false;
    }
    if (["gasoline", "diesel", "electric"].includes(d.engine) && els.engineSelect) {
      els.engineSelect.value = d.engine;
      known.fuel = true;
    }
    const vol = normalizeVolume(d.volume);
    if (vol > 0 && els.volumeInput) {
      els.volumeInput.value = vol.toFixed(1);
      known.volume = true;
    }
    if (d.state && STATE_MAP[d.state] && els.stateSelect) {
      els.stateSelect.value = d.state;
      manualDelivery = false;
    }
    if (Array.isArray(d.images) && d.images.length) renderGallery(d.images, token);
    else if (d.image_url) renderGallery([d.image_url], token);
    if (Array.isArray(d.details)) renderDetails(d.details);
    renderWarnings(buildWarnings(d));
    applyTempSurcharge(title);
    manualCustoms = false;
    manualPf = false;
    if (shouldRecalc) recalculate();
  }

  function resetLotView() {
    known.volume = false;
    known.fuel = false;
    known.year = false;
    if (els.vinInput) els.vinInput.value = "";
    if (els.lotTitleDisplay) els.lotTitleDisplay.textContent = "Ручний розрахунок автомобіля";
    if (els.bodyHint) els.bodyHint.hidden = true;
    renderGallery([]);
    renderDetails([]);
    renderWarnings([]);
    applyTempSurcharge("");
    manualDelivery = false;
    manualPf = false;
  }

  async function fetchRemote(url, notes) {
    if (!SCAN_API_URL) {
      notes.push("Бекенд не налаштовано — використано лише дані з посилання.");
      return null;
    }
    const ctrl = new AbortController();
    const hardTimeout = setTimeout(() => ctrl.abort(), 28000);
    const slowHint = setTimeout(() => setStatus("Сервер прокидається на Render — зачекайте кілька секунд…"), 2500);
    try {
      const resp = await fetch(SCAN_API_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
        signal: ctrl.signal,
      });
      if (!resp.ok) {
        let detail = `HTTP ${resp.status}`;
        try { detail = (await resp.json()).detail || detail; } catch {}
        throw new Error(detail);
      }
      return await resp.json();
    } catch (e) {
      notes.push(`Бекенд недоступний (${e.name === "AbortError" ? "таймаут" : e.message}) — використано дані з посилання.`);
      return null;
    } finally {
      clearTimeout(hardTimeout);
      clearTimeout(slowHint);
    }
  }

  async function decodeVin(vin) {
    const clean = (vin || "").trim().toUpperCase();
    if (!isVin(clean)) return null;
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), 6000);
    try {
      const r = await fetch(`https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/${encodeURIComponent(clean)}?format=json`, { signal: ctrl.signal });
      if (!r.ok) return null;
      const x = (await r.json()).Results?.[0];
      return x && x.Make ? x : null;
    } catch {
      return null;
    } finally {
      clearTimeout(t);
    }
  }

  function applyDecodedVin(x, shouldRecalc = true) {
    const vol = normalizeVolume(x.DisplacementL);
    if (vol > 0 && !known.volume && els.volumeInput) { els.volumeInput.value = vol.toFixed(1); known.volume = true; }
    const fuel = (x.FuelTypePrimary || "").toLowerCase();
    if (!known.fuel && fuel && els.engineSelect) {
      els.engineSelect.value = fuel.includes("diesel")
        ? "diesel"
        : fuel.includes("electric") && !/gasoline/i.test(x.FuelTypeSecondary || "")
          ? "electric"
          : "gasoline";
      known.fuel = true;
    }
    if (!known.year && x.ModelYear && els.yearInput) { els.yearInput.value = x.ModelYear; known.year = true; }

    const body = x.BodyClass || "";
    let hint = "";
    if (/pickup/i.test(body)) hint = "За VIN це пікап — перевірте габарити (Pickup +50% доставки).";
    else if (/motorcycle/i.test(body)) hint = "За VIN це мотоцикл — оберіть Motorcycle.";
    else if (/sport utility|crossover|suv|multi-purpose/i.test(body)) hint = "За VIN це SUV/кросовер — за потреби оберіть Crossover (+100$).";
    if (els.bodyHint) {
      els.bodyHint.hidden = !hint;
      els.bodyHint.textContent = hint;
    }

    if (els.lotTitleDisplay && (!els.lotTitleDisplay.textContent || els.lotTitleDisplay.textContent === "Ручний розрахунок автомобіля")) {
      els.lotTitleDisplay.textContent = [x.ModelYear, x.Make, x.Model, x.Trim].filter(Boolean).join(" ").toUpperCase();
    }
    const extra = [
      { label: "VIN-декодер: марка / модель", value: [x.Make, x.Model, x.Trim].filter(Boolean).join(" ") },
      { label: "Тип кузова (VIN)", value: body },
      { label: "Привід (VIN)", value: x.DriveType },
      { label: "Циліндрів (VIN)", value: x.EngineCylinders },
    ];
    const existing = els.lotDetails
      ? [...els.lotDetails.querySelectorAll(".lot-meta__row")].map((r) => ({
          label: r.children[0].textContent,
          value: r.children[1].textContent,
        }))
      : [];
    const labels = new Set(existing.map((e) => e.label));
    renderDetails([...existing, ...extra.filter((e) => !labels.has(e.label))]);
    if (shouldRecalc) recalculate();
  }

  async function maybeLoadVinPhotos(vin, token, decoded = null) {
    if (!isVin(vin) || hasRenderedPhotos) return;
    const extra = decoded ? [decoded.ModelYear, decoded.Make, decoded.Model].filter(Boolean).join(" ") : (els.lotTitleDisplay?.textContent || "");
    const photos = await fetchVinPhotos(vin, extra);
    if (token !== scanToken || hasRenderedPhotos || !photos.length) return;
    renderGallery(photos, token);
  }

  function classifyInput(raw) {
    const s = (raw || "").trim();
    if (isVin(s)) return { kind: "vin", vin: s.toUpperCase() };
    if (/^\d{7,10}$/.test(s)) return { kind: "url", url: `https://www.copart.com/lot/${s}` };
    if (/^https?:\/\//i.test(s)) return { kind: "url", url: normalizeLotUrl(s) };
    return { kind: "invalid" };
  }

  async function scanLot() {
    const input = classifyInput(els.lotUrlInput?.value || "");
    if (input.kind === "invalid") {
      setStatus("Вставте посилання на лот (http/https), номер лоту або 17-значний VIN.", true);
      return;
    }
    const token = ++scanToken;
    const notes = [];
    if (els.scanLotBtn) els.scanLotBtn.disabled = true;
    resetLotView();
    setStatus("Сканування лоту…");

    try {
      let data = {};
      if (input.kind === "url") {
        if (els.lotUrlInput && els.lotUrlInput.value.trim() !== input.url) {
          els.lotUrlInput.value = input.url;
        }
        data = parseLotUrl(input.url);
        applyLot(data, false, token);
        const remote = await fetchRemote(input.url, notes);
        if (token !== scanToken) return;
        if (remote) {
          const normalized = normalizeLotPayload(remote);
          const clean = Object.fromEntries(
            Object.entries(normalized).filter(([, v]) => v !== "" && v !== null && v !== 0 && !(Array.isArray(v) && !v.length))
          );
          data = { ...data, ...clean };
          applyLot(data, false, token);
          notes.unshift(remote.message || (remote.parsed_ok ? "Дані лоту підтягнуто автоматично." : "Аукціон не віддав повні дані — перевірте штат і ставку вручну."));
        }
      } else {
        data = { vin: input.vin };
        if (els.vinInput) els.vinInput.value = input.vin;
        applyLot(data, false, token);
      }

      const rawVin = String(data.vin || (els.vinInput?.value || "")).trim().toUpperCase();
      const vin = isVin(rawVin) ? rawVin : "";
      if (vin) {
        const decoded = await decodeVin(vin);
        if (token !== scanToken) return;
        if (decoded) {
          applyDecodedVin(decoded, false);
          notes.push("VIN розшифровано (NHTSA).");
        } else if (input.kind === "vin") {
          notes.push("VIN не розпізнано в базі NHTSA.");
        }
        await maybeLoadVinPhotos(vin, token, decoded);
        if (token !== scanToken) return;
      } else if (input.kind === "url") {
        notes.push(
          rawVin.includes("*")
            ? "Аукціон приховав частину VIN — введіть повний 17-значний код вручну."
            : "VIN не отримано — введіть його вручну для розшифровки."
        );
      }
      recalculate();
      setStatus(notes.join(" "));
    } finally {
      if (token === scanToken && els.scanLotBtn) els.scanLotBtn.disabled = false;
    }
  }

  function buildEstimateText() {
    const comment = els.commentInput?.value.trim() || "";
    const vin = els.vinInput?.value.trim() || "";
    return [
      els.lotTitleDisplay?.textContent || "",
      vin ? `VIN: ${vin}` : "",
      "",
      ...lastBreakdown.map(([l, a]) => `${l}: ${fmt(a)}`),
      comment ? `\nПримітка: ${comment}` : "",
      `\nЗагальна вартість: ${els.totalCostDisplay?.textContent || "0$"}`,
    ].filter((x, i, a) => x !== "" || (a[i - 1] !== "" && i > 0)).join("\n");
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.append(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    }
  }

  function flash(btn, text, original) {
    if (!btn) return;
    btn.textContent = text;
    setTimeout(() => (btn.textContent = original), 1500);
  }

  els.scanLotBtn?.addEventListener("click", scanLot);
  els.lotUrlInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); scanLot(); }
  });
  els.clearUrlBtn?.addEventListener("click", () => {
    if (els.lotUrlInput) els.lotUrlInput.value = "";
    setStatus("");
  });

  els.vinInput?.addEventListener("change", async () => {
    const raw = els.vinInput.value.trim();
    if (/^\d{7,10}$/.test(raw)) {
      if (els.lotUrlInput) els.lotUrlInput.value = raw;
      scanLot();
      return;
    }
    if (!isVin(raw)) return;
    const cleanVin = raw.toUpperCase();
    els.vinInput.value = cleanVin;
    const token = ++scanToken;
    setStatus("Розшифровка VIN…");
    const decoded = await decodeVin(cleanVin);
    if (token !== scanToken) return;
    if (decoded) {
      applyDecodedVin(decoded, true);
      await maybeLoadVinPhotos(cleanVin, token, decoded);
      if (token !== scanToken) return;
      setStatus("VIN розшифровано (NHTSA).");
    } else {
      await maybeLoadVinPhotos(cleanVin, token, null);
      if (token !== scanToken) return;
      setStatus("VIN не розпізнано в базі NHTSA.", true);
    }
  });

  els.bodyTypeGroup?.addEventListener("click", (e) => {
    const btn = e.target.closest(".body-btn");
    if (!btn) return;
    selectedBodyType = btn.dataset.body;
    document.querySelectorAll(".body-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
    if (selectedBodyType === "motorcycle") {
      if (els.expeditionInput) els.expeditionInput.value = "260";
      if (els.towKlaipedaLvivInput) els.towKlaipedaLvivInput.value = "550";
    } else {
      if (els.expeditionInput && els.expeditionInput.value === "260") {
        els.expeditionInput.value = String(CFG.defaults.expedition);
      }
      if (els.towKlaipedaLvivInput && els.towKlaipedaLvivInput.value === "550") {
        els.towKlaipedaLvivInput.value = String(CFG.defaults.towKlaipedaLviv);
      }
    }
    manualDelivery = false;
    manualPf = false;
    recalculate();
  });

  [
    els.mandatoryInsuranceCheck, els.storageInput, els.expeditionInput, els.towKlaipedaLvivInput,
    els.lvivKharkivInput, els.certInput, els.serviceInput,
  ].forEach((n) => {
    n?.addEventListener("input", recalculate);
    n?.addEventListener("change", recalculate);
  });

  els.pfInput?.addEventListener("input", () => {
    manualPf = true;
    recalculate();
  });

  [els.yearInput, els.engineSelect, els.volumeInput].forEach((n) => {
    const handler = () => {
      manualCustoms = false;
      manualPf = false;
      recalculate();
    };
    n?.addEventListener("input", handler);
    n?.addEventListener("change", handler);
  });
  els.engineSelect?.addEventListener("change", () => { known.fuel = true; });
  els.volumeInput?.addEventListener("input", () => { known.volume = true; });

  els.extraSurchargeInput?.addEventListener("input", () => { autoSurcharge = false; recalculate(); });
  els.stateSelect?.addEventListener("change", () => { manualDelivery = false; recalculate(); });

  els.bidInput?.addEventListener("input", () => {
    manualAuctionFee = false;
    manualCustoms = false;
    manualPf = false;
    recalculate();
  });
  els.auctionFeeInput?.addEventListener("input", () => {
    manualAuctionFee = true;
    manualCustoms = false;
    manualPf = false;
    recalculate();
  });
  els.deliveryKlaipedaInput?.addEventListener("input", () => {
    manualDelivery = true;
    manualCustoms = false;
    recalculate();
  });
  els.customsInput?.addEventListener("input", () => {
    manualCustoms = true;
    recalculate();
  });

  els.copyVinBtn?.addEventListener("click", async () => {
    const vin = els.vinInput?.value.trim() || "";
    if (!vin) return;
    if (await copyText(vin)) flash(els.copyVinBtn, "Скопійовано", "Копіювати VIN");
  });
  els.copyEstimateBtn?.addEventListener("click", async () => {
    if (await copyText(buildEstimateText())) flash(els.copyEstimateBtn, "Кошторис скопійовано", "Копіювати кошторис");
  });
  els.printPdfBtn?.addEventListener("click", () => window.print());

  initStaticUi();
  recalculate();
})();
