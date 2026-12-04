import assert from "node:assert/strict";
import test from "node:test";
import { displayReportDay, formatDate, money, num, parseReportDay } from "../app/i18n";

test("counts and money use ASCII digits with stable decimal and grouping", () => {
  assert.equal(num(1234567), "1,234,567");
  assert.equal(money(1234.5), "1,234.50");
  assert.equal(money(-12.5), "-12.50");
  assert.equal(num(), "0");
  assert.equal(money(), "0.00");
});

test("Thai and English report dates are Gregorian day/month/year in ASCII", () => {
  for (const language of ["th", "en"] as const) {
    assert.equal(formatDate("2026-09-17", language), "17/09/2026");
    assert.equal(formatDate("2024-02-29", language), "29/02/2024");
    assert.equal(formatDate("2026-09-17T09:45:00", language), "17/09/2026, 09:45");
    const empty = language === "th" ? "ยังไม่มีข้อมูล" : "No data yet";
    assert.equal(formatDate(null, language), empty);
    assert.equal(formatDate("2026-02-31", language), empty);
    assert.equal(formatDate("invalid", language), empty);
  }
});

test("billing days do not move to the previous day west of UTC", () => {
  const previousZone = process.env.TZ;
  try {
    process.env.TZ = "America/Los_Angeles";
    assert.equal(formatDate("2026-01-01", "th"), "01/01/2026");
  } finally {
    if (previousZone === undefined) delete process.env.TZ;
    else process.env.TZ = previousZone;
  }
});

test("typed dates and calendar selections round trip without relying on browser locale", () => {
  for (const [iso, display] of [["2028-02-29", "29/02/2028"], ["2026-12-04", "04/12/2026"]]) {
    assert.equal(displayReportDay(iso), display);
    assert.equal(parseReportDay(display), iso);
  }
  for (const invalid of ["02/29/2028", "29/02/2026", "04/12/0000", "๐๔/๑๒/๒๐๒๖", "", "2026-12-04"]) {
    assert.equal(parseReportDay(invalid), "");
  }
});
