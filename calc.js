(function (root) {
  "use strict";

  const PRICING = {
    insurance: 450,
    defaultDelivery: 1600,
    auctionFee: { min: 240, percent: 0.085 },
    duty: 0.10,
    vat: 0.20,
    eurToUsd: 1.0,
    customsRoundTo: 10,
    defaults: {
      yearOffset: -4,
      volume: 2.0,
      storage: 20,
      expedition: 320,
      towKlaipedaLviv: 710,
      lvivKharkiv: 600,
      cert: 160,
      pf: 79,
      service: 500,
      extra: 0,
    },
  };

  const STATES = [
    ["NJ", "New Jersey", 1450, "US"], ["NY", "New York", 1480, "US"], ["PA", "Pennsylvania", 1520, "US"],
    ["CT", "Connecticut", 1500, "US"], ["MA", "Massachusetts", 1540, "US"], ["MD", "Maryland", 1500, "US"],
    ["DE", "Delaware", 1490, "US"], ["VA", "Virginia", 1530, "US"], ["NC", "North Carolina", 1560, "US"],
    ["SC", "South Carolina", 1550, "US"], ["GA", "Georgia", 1600, "US"], ["FL", "Florida", 1540, "US"],
    ["OH", "Ohio", 1620, "US"], ["MI", "Michigan", 1660, "US"], ["IN", "Indiana", 1650, "US"],
    ["IL", "Illinois", 1680, "US"], ["WI", "Wisconsin", 1720, "US"], ["MN", "Minnesota", 1780, "US"],
    ["TN", "Tennessee", 1630, "US"], ["KY", "Kentucky", 1630, "US"], ["AL", "Alabama", 1600, "US"],
    ["MS", "Mississippi", 1640, "US"], ["LA", "Louisiana", 1650, "US"], ["TX", "Texas", 1620, "US"],
    ["OK", "Oklahoma", 1720, "US"], ["AR", "Arkansas", 1690, "US"], ["MO", "Missouri", 1720, "US"],
    ["IA", "Iowa", 1750, "US"], ["KS", "Kansas", 1780, "US"], ["NE", "Nebraska", 1820, "US"],
    ["CO", "Colorado", 1880, "US"], ["UT", "Utah", 1920, "US"], ["AZ", "Arizona", 1820, "US"],
    ["NV", "Nevada", 1800, "US"], ["CA", "California", 1760, "US"], ["OR", "Oregon", 1890, "US"],
    ["WA", "Washington", 1880, "US"], ["ID", "Idaho", 1950, "US"], ["MT", "Montana", 2050, "US"],
    ["WY", "Wyoming", 2000, "US"], ["NM", "New Mexico", 1860, "US"], ["ND", "North Dakota", 1980, "US"],
    ["SD", "South Dakota", 1940, "US"], ["AK", "Alaska", 2650, "US"], ["HI", "Hawaii", 2550, "US"],
    ["ON", "Ontario", 1750, "CA"], ["QC", "Quebec", 1780, "CA"], ["BC", "British Columbia", 2050, "CA"],
    ["AB", "Alberta", 2020, "CA"], ["MB", "Manitoba", 1920, "CA"], ["NS", "Nova Scotia", 1850, "CA"],
  ];

  const STATE_MAP = Object.fromEntries(
    STATES.map(([code, name, price, region]) => [code, { code, name, price, region }])
  );

  const BODY_CONFIG = {
    standard: { mult: 1.0, addon: 0 },
    motorcycle: { mult: 0.75, addon: 0 },
    crossover: { mult: 1.0, addon: 100 },
    pickup: { mult: 1.5, addon: 0 },
    non_standard: { mult: 2.0, addon: 0 },
  };

  const TEMP_SURCHARGES = [{ test: /SANTA\s*FE/i, amount: 200 }];

  function auctionFee(bid) {
    if (!(bid > 0)) return 0;
    const f = PRICING.auctionFee;
    return Math.max(f.min, Math.round(bid * f.percent));
  }

  function deliveryCost(stateCode, bodyType) {
    const base = STATE_MAP[stateCode] ? STATE_MAP[stateCode].price : PRICING.defaultDelivery;
    const cfg = BODY_CONFIG[bodyType] || BODY_CONFIG.standard;
    return Math.round(base * cfg.mult) + cfg.addon;
  }

  function customs({ bid, auctionFee: fee, delivery, insurance, year, engine, volume, nowYear }) {
    const empty = { total: 0, duty: 0, excise: 0, vat: 0, manual: false };
    if (!(bid > 0)) return empty;
    if (engine === "electric") return { ...empty, manual: true };

    const value = bid + fee + delivery + insurance;
    const duty = value * PRICING.duty;
    const age = Math.max(1, Math.min(15, (nowYear || new Date().getFullYear()) - year - 1));
    const vol = Math.max(0, volume);
    const rate = engine === "diesel" ? (vol > 3.5 ? 150 : 75) : vol > 3.0 ? 100 : 50;
    const excise = rate * vol * age * PRICING.eurToUsd;
    const vat = (value + duty + excise) * PRICING.vat;
    const step = PRICING.customsRoundTo;
    const total = Math.round((duty + excise + vat) / step) * step;
    return {
      total,
      duty: Math.round(duty),
      excise: Math.round(excise),
      vat: Math.round(vat),
      manual: false,
    };
  }

  function tempSurcharge(title) {
    const hit = TEMP_SURCHARGES.find((r) => r.test.test(title || ""));
    return hit ? hit.amount : 0;
  }

  function sumTotal(v) {
    return (
      v.bid + v.auctionFee + v.delivery + v.insurance + v.storage + v.expedition +
      v.towKlaipedaLviv + v.lvivKharkiv + v.customs + v.cert + v.pf + v.service + v.extra
    );
  }

  const api = { PRICING, STATES, STATE_MAP, BODY_CONFIG, auctionFee, deliveryCost, customs, tempSurcharge, sumTotal };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.AutoShineCalc = api;
})(typeof window !== "undefined" ? window : globalThis);
