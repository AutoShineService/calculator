(() => {
  "use strict";

  const PRICING = {
    insurance: 450,
    defaultDelivery: 1600,
    // Ориентир курса USD/UAH (декабрь 2026) и прожиточного минимума с 01.01.2026 (3328 грн)
    usdToUah: 45.23,
    minWage2026: 3328,
    defaults: {
      yearOffset: -4,
      volume: 2.0,
      storage: 20,
      expedition: 320,
      towKlaipedaLviv: 710,
      lvivKharkiv: 0,
      cert: 160,
      pf: 79,
      service: 0,
      extra: 0,
    },
    // Чем дальше штат от портов отправки (Восток дешевле, Центр/Запад и удалённые штаты дороже)
    stateDelivery: {
      // Восточное побережье / ближайшие к портам
      NJ: 1520, NY: 1540, PA: 1550, MD: 1550, DE: 1550, VA: 1560, CT: 1560, MA: 1580,
      RI: 1580, NH: 1600, VT: 1620, ME: 1650, NC: 1580, SC: 1580, GA: 1620, FL: 1600, DC: 1550,
      // Юг и Средний Запад / центр
      AL: 1660, MS: 1680, TN: 1680, KY: 1680, OH: 1660, IN: 1680, MI: 1720, IL: 1700,
      WI: 1740, MN: 1780, IA: 1760, MO: 1740, AR: 1720, LA: 1700, TX: 1720, OK: 1780, KS: 1800,
      // Равнины / горные штаты
      NE: 1840, SD: 1880, ND: 1920, MT: 2050, WY: 2020, CO: 1980, NM: 1960, UT: 2020, ID: 2060,
      // Западное побережье
      AZ: 2080, NV: 2120, CA: 2285, OR: 2180, WA: 2220,
      // Удалённые штаты
      AK: 2550, HI: 2550,
      // Канада
      ON: 1880, QC: 1880, NB: 1920, NS: 1950, PE: 2000, MB: 1980, SK: 2040, AB: 2120, BC: 2260, NL: 2250,
    },
    bodyMultipliers: {
      standard: 1,
      motorcycle: 0.8,
      crossover: 1,
      pickup: 1.5,
      non_standard: 2,
    },
    bodyFlatAdd: {
      standard: 0,
      motorcycle: 0,
      crossover: 100,
      pickup: 0,
      non_standard: 0,
    },
    tempSurcharges: [
      { pattern: /hyundai\s+santa\s*fe/i, amount: 200 },
    ],
  };

  const STATES = [
    ["AL", "Alabama", PRICING.stateDelivery.AL, "US"],
    ["AK", "Alaska", PRICING.stateDelivery.AK, "US"],
    ["AZ", "Arizona", PRICING.stateDelivery.AZ, "US"],
    ["AR", "Arkansas", PRICING.stateDelivery.AR, "US"],
    ["CA", "California", PRICING.stateDelivery.CA, "US"],
    ["CO", "Colorado", PRICING.stateDelivery.CO, "US"],
    ["CT", "Connecticut", PRICING.stateDelivery.CT, "US"],
    ["DE", "Delaware", PRICING.stateDelivery.DE, "US"],
    ["FL", "Florida", PRICING.stateDelivery.FL, "US"],
    ["GA", "Georgia", PRICING.stateDelivery.GA, "US"],
    ["HI", "Hawaii", PRICING.stateDelivery.HI, "US"],
    ["ID", "Idaho", PRICING.stateDelivery.ID, "US"],
    ["IL", "Illinois", PRICING.stateDelivery.IL, "US"],
    ["IN", "Indiana", PRICING.stateDelivery.IN, "US"],
    ["IA", "Iowa", PRICING.stateDelivery.IA, "US"],
    ["KS", "Kansas", PRICING.stateDelivery.KS, "US"],
    ["KY", "Kentucky", PRICING.stateDelivery.KY, "US"],
    ["LA", "Louisiana", PRICING.stateDelivery.LA, "US"],
    ["ME", "Maine", PRICING.stateDelivery.ME, "US"],
    ["MD", "Maryland", PRICING.stateDelivery.MD, "US"],
    ["MA", "Massachusetts", PRICING.stateDelivery.MA, "US"],
    ["MI", "Michigan", PRICING.stateDelivery.MI, "US"],
    ["MN", "Minnesota", PRICING.stateDelivery.MN, "US"],
    ["MS", "Mississippi", PRICING.stateDelivery.MS, "US"],
    ["MO", "Missouri", PRICING.stateDelivery.MO, "US"],
    ["MT", "Montana", PRICING.stateDelivery.MT, "US"],
    ["NE", "Nebraska", PRICING.stateDelivery.NE, "US"],
    ["NV", "Nevada", PRICING.stateDelivery.NV, "US"],
    ["NH", "New Hampshire", PRICING.stateDelivery.NH, "US"],
    ["NJ", "New Jersey", PRICING.stateDelivery.NJ, "US"],
    ["NM", "New Mexico", PRICING.stateDelivery.NM, "US"],
    ["NY", "New York", PRICING.stateDelivery.NY, "US"],
    ["NC", "North Carolina", PRICING.stateDelivery.NC, "US"],
    ["ND", "North Dakota", PRICING.stateDelivery.ND, "US"],
    ["OH", "Ohio", PRICING.stateDelivery.OH, "US"],
    ["OK", "Oklahoma", PRICING.stateDelivery.OK, "US"],
    ["OR", "Oregon", PRICING.stateDelivery.OR, "US"],
    ["PA", "Pennsylvania", PRICING.stateDelivery.PA, "US"],
    ["RI", "Rhode Island", PRICING.stateDelivery.RI, "US"],
    ["SC", "South Carolina", PRICING.stateDelivery.SC, "US"],
    ["SD", "South Dakota", PRICING.stateDelivery.SD, "US"],
    ["TN", "Tennessee", PRICING.stateDelivery.TN, "US"],
    ["TX", "Texas", PRICING.stateDelivery.TX, "US"],
    ["UT", "Utah", PRICING.stateDelivery.UT, "US"],
    ["VT", "Vermont", PRICING.stateDelivery.VT, "US"],
    ["VA", "Virginia", PRICING.stateDelivery.VA, "US"],
    ["WA", "Washington", PRICING.stateDelivery.WA, "US"],
    ["WV", "West Virginia", PRICING.stateDelivery.WV, "US"],
    ["WI", "Wisconsin", PRICING.stateDelivery.WI, "US"],
    ["WY", "Wyoming", PRICING.stateDelivery.WY, "US"],
    ["DC", "District of Columbia", PRICING.stateDelivery.DC, "US"],
    ["ON", "Ontario", PRICING.stateDelivery.ON, "CA"],
    ["QC", "Quebec", PRICING.stateDelivery.QC, "CA"],
    ["BC", "British Columbia", PRICING.stateDelivery.BC, "CA"],
    ["AB", "Alberta", PRICING.stateDelivery.AB, "CA"],
    ["MB", "Manitoba", PRICING.stateDelivery.MB, "CA"],
    ["NS", "Nova Scotia", PRICING.stateDelivery.NS, "CA"],
    ["SK", "Saskatchewan", PRICING.stateDelivery.SK, "CA"],
    ["NB", "New Brunswick", PRICING.stateDelivery.NB, "CA"],
    ["NL", "Newfoundland", PRICING.stateDelivery.NL, "CA"],
    ["PE", "Prince Edward Island", PRICING.stateDelivery.PE, "CA"],
  ];

  const STATE_MAP = Object.fromEntries(
    STATES.map(([code, name, price, region]) => [code, { code, name, price, region }])
  );

  function auctionFee(bid) {
    const b = Math.max(0, Number(bid) || 0);
    if (b <= 0) return 0;
    if (b < 500) return 240;
    if (b < 1000) return 325;
    if (b < 1500) return 425;
    if (b < 2000) return 500;
    if (b < 2500) return 575;
    if (b < 3000) return 650;
    if (b < 4000) return 750;
    if (b < 5000) return 850;
    if (b < 6000) return 950;
    if (b < 8000) return 1100;
    if (b < 10000) return 1075;
    return Math.round(b * 0.12);
  }

  function deliveryCost(stateCode, bodyType = "standard") {
    const base = STATE_MAP[stateCode]?.price ?? PRICING.defaultDelivery;
    const mult = PRICING.bodyMultipliers[bodyType] ?? 1;
    const flat = PRICING.bodyFlatAdd[bodyType] ?? 0;
    return Math.round(base * mult + flat);
  }

  function customs({ bid, auctionFee: fee, delivery, insurance, year, engine, volume, nowYear = new Date().getFullYear() }) {
    const b = Math.max(0, Number(bid) || 0);
    if (engine === "electric") {
      return { duty: 0, excise: 0, vat: 0, total: 0, manual: true };
    }
    if (b <= 0) {
      return { duty: 0, excise: 0, vat: 0, total: 0, manual: false };
    }
    const age = Math.max(1, Math.min(15, nowYear - (Number(year) || nowYear)));
    const vol = Math.max(0.5, Number(volume) || 2.0);
    const baseRate = engine === "diesel"
      ? (vol > 3.5 ? 150 : 75)
      : (vol > 3.0 ? 100 : 50);
    const duty = Math.round(b * 0.1);
    const excise = Math.round(baseRate * vol * age);
    const vat = Math.round((b + (Number(fee) || 0) + (Number(delivery) || 0) + (Number(insurance) || 0) + duty + excise) * 0.2);
    return { duty, excise, vat, total: duty + excise + vat, manual: false };
  }

  // Расчёт сбора в Пенсионный фонд при первой регистрации в Украине (2026)
  function pensionFund({ bid, customsTotal, engine, usdToUah = PRICING.usdToUah, minWage = PRICING.minWage2026 }) {
    const b = Math.max(0, Number(bid) || 0);
    if (b <= 0 || engine === "electric") return 0;
    const baseUsd = b + Math.max(0, Number(customsTotal) || 0);
    const valueUah = baseUsd * (Number(usdToUah) || 45.23);
    const mw = Number(minWage) || 3328;
    const rate = valueUah <= 165 * mw ? 0.03 : (valueUah <= 290 * mw ? 0.04 : 0.05);
    return Math.max(79, Math.round(baseUsd * rate));
  }

  function tempSurcharge(title) {
    const text = String(title || "");
    return PRICING.tempSurcharges.reduce((sum, item) => (item.pattern.test(text) ? sum + item.amount : sum), 0);
  }

  function sumTotal(v) {
    const keys = [
      "bid", "auctionFee", "delivery", "insurance", "storage",
      "expedition", "towKlaipedaLviv", "lvivKharkiv", "customs",
      "cert", "pf", "service", "extra",
    ];
    return keys.reduce((acc, k) => acc + Math.max(0, Number(v[k]) || 0), 0);
  }

  window.AutoShineCalc = {
    PRICING,
    STATES,
    STATE_MAP,
    auctionFee,
    deliveryCost,
    customs,
    pensionFund,
    tempSurcharge,
    sumTotal,
  };
})();
