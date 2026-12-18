const MANDATORY_INSURANCE_AMOUNT = 450;

// Если сайт и server.py на одном домене (локально) — оставь "/api/scan-lot"
// Если сайт на GitHub Pages — впиши URL своего server.py на Render:
// const SCAN_API_URL = "https://твой-сервис.onrender.com/api/scan-lot";
const SCAN_API_URL = "/api/scan-lot";

const STATE_BASE_DELIVERY = {
  "": 1650,
  NJ: 1450, NY: 1480, PA: 1520, GA: 1520, FL: 1540,
  NC: 1560, TX: 1620, OH: 1620, IL: 1680, CA: 1760,
  AZ: 1820, CO: 1880, WA: 1880, ON: 1750, QC: 1780, BC: 2050,
};

const BODY_CONFIG = {
  standard: { mult: 1.0, addon: 0 },
  motorcycle: { mult: 0.75, addon: 0 },
  crossover: { mult: 1.0, addon: 100 },
  pickup: { mult: 1.5, addon: 0 },
  non_standard: { mult: 2.0, addon: 0 },
};

const els = {
  lotUrlInput: document.getElementById("lotUrlInput"),
  clearUrlBtn: document.getElementById("clearUrlBtn"),
  scanLotBtn: document.getElementById("scanLotBtn"),
  scanStatus: document.getElementById("scanStatus"),
  lotPhotoImg: document.getElementById("lotPhotoImg"),
  lotPhotoPlaceholder: document.getElementById("lotPhotoPlaceholder"),
  lotTitleDisplay: document.getElementById("lotTitleDisplay"),
  vinInput: document.getElementById("vinInput"),
  copyVinBtn: document.getElementById("copyVinBtn"),
  copyEstimateBtn: document.getElementById("copyEstimateBtn"),
  printPdfBtn: document.getElementById("printPdfBtn"),
  yearInput: document.getElementById("yearInput"),
  bidInput: document.getElementById("bidInput"),
  stateSelect: document.getElementById("stateSelect"),
  engineSelect: document.getElementById("engineSelect"),
  volumeInput: document.getElementById("volumeInput"),
  auctionFeeInput: document.getElementById("auctionFeeInput"),
  deliveryKlaipedaInput: document.getElementById("deliveryKlaipedaInput"),
  bodyTypeGroup: document.getElementById("bodyTypeGroup"),
  mandatoryInsuranceCheck: document.getElementById("mandatoryInsuranceCheck"),
  storageInput: document.getElementById("storageInput"),
  expeditionInput: document.getElementById("expeditionInput"),
  towKlaipedaLvivInput: document.getElementById("towKlaipedaLvivInput"),
  lvivKharkivInput: document.getElementById("lvivKharkivInput"),
  customsInput: document.getElementById("customsInput"),
  customsHint: document.getElementById("customsHint"),
  certInput: document.getElementById("certInput"),
  pfInput: document.getElementById("pfInput"),
  serviceInput: document.getElementById("serviceInput"),
  extraSurchargeInput: document.getElementById("extraSurchargeInput"),
  commentInput: document.getElementById("commentInput"),
  totalCostDisplay: document.getElementById("totalCostDisplay"),
  summaryBreakdown: document.getElementById("summaryBreakdown"),
  metaVolume: document.getElementById("metaVolume"),
  metaFuel: document.getElementById("metaFuel"),
  metaLocation: document.getElementById("metaLocation"),
};

let selectedBodyType = "standard";
let manualAuctionFee = false;
let manualDelivery = false;
let manualCustoms = false;

function num(input, fallback = 0) {
  const v = parseFloat(input?.value);
  return Number.isFinite(v) && v >= 0 ? v : fallback;
}

function fmt(amount) {
  return `${Math.round(amount).toLocaleString("uk-UA").replace(/\u00a0/g, " ")}$`;
}

function calcAutoCustoms(bid, auctionFee, year, engine, volume) {
  if (bid <= 0 || engine === "electric") return { total: 0, duty: 0, excise: 0, vat: 0 };

  const customsValue = bid + auctionFee + 400;
  const duty = Math.round(customsValue * 0.1);
  const age = Math.max(1, Math.min(15, 2026 - year));
  const vol = Math.max(1.0, volume);
  let baseRate = 50;
  if (engine === "diesel") {
    baseRate = volume > 3.5 ? 150 : 75;
  } else {
    baseRate = volume > 3.0 ? 100 : 50;
  }
  const excise = Math.round(baseRate * vol * age);
  const vat = Math.round((customsValue + duty + excise) * 0.2);
  return { total: duty + excise + vat, duty, excise, vat };
}

function recalculate() {
  const year = Math.round(num(els.yearInput, 2021));
  const bid = num(els.bidInput, 0);
  const state = els.stateSelect.value;
  const engine = els.engineSelect.value;
  const volume = num(els.volumeInput, 2.0);

  if (!manualAuctionFee) {
    els.auctionFeeInput.value = bid > 0 ? Math.max(450, Math.round(bid * 0.085)) : 0;
  }
  const auctionFee = num(els.auctionFeeInput, 0);

  const bodyCfg = BODY_CONFIG[selectedBodyType] || BODY_CONFIG.standard;
  if (!manualDelivery) {
    const baseDelivery = STATE_BASE_DELIVERY[state] ?? 1650;
    els.deliveryKlaipedaInput.value = Math.round(baseDelivery * bodyCfg.mult) + bodyCfg.addon;
  }
  const deliveryKlaipeda = num(els.deliveryKlaipedaInput, 0);

  const autoCustoms = calcAutoCustoms(bid, auctionFee, year, engine, volume);
  if (!manualCustoms) {
    els.customsInput.value = autoCustoms.total;
  }
  const customsTotal = num(els.customsInput, 0);

  const mandatoryInsurance = els.mandatoryInsuranceCheck.checked ? MANDATORY_INSURANCE_AMOUNT : 0;
  const storage = num(els.storageInput, 0);
  const expedition = num(els.expeditionInput, 0);
  const towKlaipedaLviv = num(els.towKlaipedaLvivInput, 0);
  const lvivKharkiv = num(els.lvivKharkivInput, 0);
  const cert = num(els.certInput, 0);
  const pf = num(els.pfInput, 0);
  const service = num(els.serviceInput, 0);
  const extraSurcharge = num(els.extraSurchargeInput, 0);

  const total =
    bid +
    auctionFee +
    deliveryKlaipeda +
    mandatoryInsurance +
    storage +
    expedition +
    towKlaipedaLviv +
    lvivKharkiv +
    customsTotal +
    cert +
    pf +
    service +
    extraSurcharge;

  els.totalCostDisplay.textContent = fmt(total);

  const fuelLabels = { gasoline: "Бензин", diesel: "Дизель", electric: "Електро" };
  els.metaVolume.textContent = `${volume.toFixed(1)} л`;
  els.metaFuel.textContent = fuelLabels[engine] || engine;
  const selectedOpt = els.stateSelect.options[els.stateSelect.selectedIndex];
  els.metaLocation.textContent = selectedOpt ? selectedOpt.text.split(" (")[0] : "США";
  els.customsHint.textContent = `Мито ${fmt(autoCustoms.duty)} · акциз ${fmt(autoCustoms.excise)} · ПДВ ${fmt(autoCustoms.vat)}`;

  const parts = [
    `Ставка: ${fmt(bid)}`,
    `Аукціон: ${fmt(auctionFee)}`,
    `Доставка до Klaipėda: ${fmt(deliveryKlaipeda)}`,
    `Обов'язкове страхування: ${fmt(mandatoryInsurance)}`,
    `Евакуатор Клайпеда — Львів: ${fmt(towKlaipedaLviv)}`,
    `Доставка Львів — Харків: ${fmt(lvivKharkiv)}`,
    `Розмитнення: ${fmt(customsTotal)}`,
    `Сертифікація + ПФ + Послуги: ${fmt(cert + pf + service)}`,
  ];
  if (storage > 0) parts.push(`Стоянка в Клайпеді: ${fmt(storage)}`);
  if (expedition > 0) parts.push(`Експедиція: ${fmt(expedition)}`);
  if (extraSurcharge > 0) parts.push(`Додаткові платежі: ${fmt(extraSurcharge)}`);

  els.summaryBreakdown.textContent = parts.join(" · ");
}

async function scanLotUrl() {
  const rawUrl = els.lotUrlInput.value.trim();
  if (!rawUrl) return;

  els.scanStatus.hidden = false;
  els.scanStatus.textContent = "Сканування лоту...";

  try {
    const resp = await fetch(SCAN_API_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: rawUrl }),
    });

    if (resp.ok) {
      const data = await resp.json();

      if (data.title) els.lotTitleDisplay.textContent = data.title;
      if (data.vin) els.vinInput.value = data.vin;
      if (data.year) els.yearInput.value = data.year;
      if (data.bid) {
        els.bidInput.value = data.bid;
        manualAuctionFee = false;
        manualCustoms = false;
      }
      if (data.engine) els.engineSelect.value = data.engine;
      if (data.volume) els.volumeInput.value = data.volume;
      if (data.state && STATE_BASE_DELIVERY[data.state] !== undefined) {
        els.stateSelect.value = data.state;
        manualDelivery = false;
      }

      if (data.image_url) {
        els.lotPhotoImg.src = data.image_url;
        els.lotPhotoImg.hidden = false;
        els.lotPhotoPlaceholder.hidden = true;
      }

      if ((data.title || "").toUpperCase().includes("SANTA FE")) {
        els.extraSurchargeInput.value = 200;
      }

      els.scanStatus.textContent = data.message || "Дані лоту оновлено.";
      recalculate();
      return;
    }
  } catch {
    // fallback к разбору URL ниже, если бэкенд не запущен
  }

  // Fallback (разбор самой ссылки)
  try {
    const parsed = new URL(rawUrl);
    const parts = parsed.pathname.split("/").filter(Boolean);
    const lotMatch = rawUrl.match(/(\d{7,10})/);
    const lotNum = lotMatch ? lotMatch[1] : "";

    const ignored = new Set(["lot", "vehicledetail", "catalog", "cars", "auto"]);
    const slugPart =
      parts.find((p) => !/^\d+$/.test(p) && !ignored.has(p.toLowerCase())) ||
      parts[parts.length - 1] ||
      "";
    const cleanTitle = slugPart
      .replace(/\.html?$/i, "")
      .replace(/[-_]+/g, " ")
      .replace(/\s+\d{4,10}$/, "")
      .trim()
      .toUpperCase();

    const yearMatch = cleanTitle.match(/\b(199\d|20\d{2})\b/);
    if (yearMatch) els.yearInput.value = yearMatch[1];

    const titleText = cleanTitle || (lotNum ? `Лот #${lotNum}` : "Лот з аукціону");
    els.lotTitleDisplay.textContent = titleText;

    if (titleText.includes("SANTA FE")) {
      els.extraSurchargeInput.value = 200;
    }

    const stateMatch = rawUrl.match(/(?:^|[-_/])(NJ|NY|PA|GA|FL|NC|TX|OH|IL|CA|AZ|CO|WA|ON|QC|BC)(?:[-_/]|$)/i);
    if (stateMatch) {
      const code = stateMatch[1].toUpperCase();
      if (STATE_BASE_DELIVERY[code] !== undefined) {
        els.stateSelect.value = code;
        manualDelivery = false;
      }
    }

    els.scanStatus.textContent = "Бекенд /api/scan-lot недоступний — підставлено тільки дані з посилання.";
    recalculate();
  } catch {
    els.scanStatus.textContent = "Перевірте формат посилання на лот.";
  }
}

els.scanLotBtn.addEventListener("click", scanLotUrl);
els.lotUrlInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    scanLotUrl();
  }
});
els.clearUrlBtn.addEventListener("click", () => {
  els.lotUrlInput.value = "";
  els.scanStatus.hidden = true;
});

els.bodyTypeGroup.addEventListener("click", (e) => {
  const btn = e.target.closest(".body-btn");
  if (!btn) return;
  selectedBodyType = btn.dataset.body;
  document.querySelectorAll(".body-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
  manualDelivery = false;
  recalculate();
});

[
  els.yearInput,
  els.engineSelect,
  els.volumeInput,
  els.mandatoryInsuranceCheck,
  els.storageInput,
  els.expeditionInput,
  els.towKlaipedaLvivInput,
  els.lvivKharkivInput,
  els.certInput,
  els.pfInput,
  els.serviceInput,
  els.extraSurchargeInput,
].forEach((el) => {
  el.addEventListener("input", recalculate);
  el.addEventListener("change", recalculate);
});

els.stateSelect.addEventListener("change", () => {
  manualDelivery = false;
  recalculate();
});

els.bidInput.addEventListener("input", () => {
  manualAuctionFee = false;
  manualCustoms = false;
  recalculate();
});

els.auctionFeeInput.addEventListener("input", () => {
  manualAuctionFee = true;
  manualCustoms = false;
  recalculate();
});

els.deliveryKlaipedaInput.addEventListener("input", () => {
  manualDelivery = true;
  recalculate();
});

els.customsInput.addEventListener("input", () => {
  manualCustoms = true;
  recalculate();
});

els.copyVinBtn.addEventListener("click", async () => {
  const vin = els.vinInput.value.trim();
  if (!vin) return;
  await navigator.clipboard?.writeText(vin);
  els.copyVinBtn.textContent = "Скопійовано";
  setTimeout(() => {
    els.copyVinBtn.textContent = "Копіювати VIN";
  }, 1400);
});

els.copyEstimateBtn.addEventListener("click", async () => {
  const title = els.lotTitleDisplay.textContent;
  const comment = els.commentInput.value.trim();
  const text = [
    title,
    els.summaryBreakdown.textContent,
    comment ? `Примітка: ${comment}` : "",
    `Загальна вартість: ${els.totalCostDisplay.textContent}`,
  ]
    .filter(Boolean)
    .join("\n");
  await navigator.clipboard?.writeText(text);
  els.copyEstimateBtn.textContent = "Кошторис скопійовано";
  setTimeout(() => {
    els.copyEstimateBtn.textContent = "Копіювати кошторис";
  }, 1500);
});

els.printPdfBtn.addEventListener("click", () => window.print());

recalculate();
