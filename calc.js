(() => {
  "use strict";

  const PRICING = {
    insurance: 450,
    defaultDelivery: 1600,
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
    bodyMultipliers: {
      standard: 1,
      motorcycle: 0.75,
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

  // Тарифы доставки до Клайпеды по географии штатов США и провинций Канады (ориентир 2026)
  const STATES = [
    ["AL", "Alabama", 1600, "US"],
    ["AK", "Alaska", 2270, "US"],
    ["AZ", "Arizona", 1760, "US"],
    ["AR", "Arkansas", 1600, "US"],
    ["CA", "California", 1760, "US"],
    ["CO", "Colorado", 1760, "US"],
    ["CT", "Connecticut", 1550, "US"],
    ["DE", "Delaware", 1550, "US"],
    ["FL", "Florida", 1550, "US"],
    ["GA", "Georgia", 1600, "US"],
    ["HI", "Hawaii", 2270, "US"],
    ["ID", "Idaho", 1850, "US"],
    ["IL", "Illinois", 1600, "US"],
    ["IN", "Indiana", 1600, "US"],
    ["IA", "Iowa", 1650, "US"],
    ["KS", "Kansas", 1650, "US"],
    ["KY", "Kentucky", 1600, "US"],
    ["LA", "Louisiana", 1600, "US"],
    ["ME", "Maine", 1600, "US"],
    ["MD", "Maryland", 1550, "US"],
    ["MA", "Massachusetts", 1550, "US"],
    ["MI", "Michigan", 1650, "US"],
    ["MN", "Minnesota", 1650, "US"],
    ["MS", "Mississippi", 1600, "US"],
    ["MO", "Missouri", 1650, "US"],
    ["MT", "Montana", 1850, "US"],
    ["NE", "Nebraska", 1650, "US"],
    ["NV", "Nevada", 1760, "US"],
    ["NH", "New Hampshire", 1550, "US"],
    ["NJ", "New Jersey", 1550, "US"],
    ["NM", "New Mexico", 1760, "US"],
    ["NY", "New York", 1550, "US"],
    ["NC", "North Carolina", 1550, "US"],
    ["ND", "North Dakota", 1750, "US"],
    ["OH", "Ohio", 1600, "US"],
    ["OK", "Oklahoma", 1650, "US"],
    ["OR", "Oregon", 1850, "US"],
    ["PA", "Pennsylvania", 1550, "US"],
    ["RI", "Rhode Island", 1550, "US"],
    ["SC", "South Carolina", 1550, "US"],
    ["SD", "South Dakota", 1750, "US"],
    ["TN", "Tennessee", 1600, "US"],
    ["TX", "Texas", 1600, "US"],
    ["UT", "Utah", 1800, "US"],
    ["VT", "Vermont", 1600, "US"],
    ["VA", "Virginia", 1550, "US"],
    ["WA", "Washington", 1850, "US"],
    ["WV", "West Virginia", 1600, "US"],
    ["WI", "Wisconsin", 1650, "US"],
    ["WY", "Wyoming", 1800, "US"],
    ["DC", "District of Columbia", 1550, "US"],
    ["ON", "Ontario", 1850, "CA"],
    ["QC", "Quebec", 1850, "CA"],
    ["BC", "British Columbia", 2100, "CA"],
    ["AB", "Alberta", 2050, "CA"],
    ["MB", "Manitoba", 1950, "CA"],
    ["NS", "Nova Scotia", 1900, "CA"],
    ["SK", "Saskatchewan", 2000, "CA"],
    ["NB", "New Brunswick", 1900, "CA"],
    ["NL", "Newfoundland", 2100, "CA"],
    ["PE", "Prince Edward Island", 1950, "CA"],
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
    if (b < 10000) return 1250;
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
    tempSurcharge,
    sumTotal,
  };
})();
