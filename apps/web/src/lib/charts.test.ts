import { describe, expect, it } from "vitest";

import { formatBytes, formatMoney, formatValue, sparkline } from "./charts";

describe("sparkline", () => {
  it("draws nothing without data and a flat line for one point", () => {
    expect(sparkline([])).toBeNull();
    expect(sparkline([5])).toBe("0,15 100,15");
  });

  it("scales from zero to the maximum across the width", () => {
    expect(sparkline([0, 10, 5])).toBe("0.00,28.00 50.00,2.00 100.00,15.00");
  });

  it("ignores values that are not finite", () => {
    expect(sparkline([Number.NaN, 1, 1])).toBe("0.00,2.00 100.00,2.00");
  });
});

describe("formatting", () => {
  it("formats bytes and units", () => {
    expect(formatBytes(null)).toBe("—");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(52 * 1024 * 1024)).toBe("52.0 MiB");
    expect(formatValue(12.345, "Percent")).toBe("12.3 %");
    expect(formatValue(0.0421, "Seconds")).toBe("42 ms");
    expect(formatValue(3, "Count")).toBe("3");
  });
});

describe("formatMoney", () => {
  it("uses the currency and survives unknown codes", () => {
    expect(formatMoney(12.5, "USD")).toBe("$12.50");
    expect(formatMoney(3, "EUR")).toBe("€3.00");
    expect(formatMoney(3, "??")).toBe("3.00 ??");
  });
});

describe("formatMoney", () => {
  it("uses the currency and survives unknown codes", () => {
    expect(formatMoney(12.5, "USD")).toBe("$12.50");
    expect(formatMoney(3, "EUR")).toBe("€3.00");
    expect(formatMoney(3, "??")).toBe("3.00 ??");
  });
});
