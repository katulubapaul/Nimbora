/** Tiny helpers for server-rendered SVG charts (no chart library, no client JavaScript). */

/** SVG polyline points in a 100×30 box, or null when there is nothing to draw. */
export function sparkline(values: number[]): string | null {
  const finite = values.filter((v) => Number.isFinite(v));
  if (finite.length === 0) return null;
  if (finite.length === 1) return `0,15 100,15`;
  const min = Math.min(0, ...finite);
  const max = Math.max(...finite);
  const span = max - min || 1;
  return finite
    .map((v, i) => `${((i / (finite.length - 1)) * 100).toFixed(2)},${(28 - ((v - min) / span) * 26).toFixed(2)}`)
    .join(" ");
}

export function formatBytes(bytes: number | null): string {
  if (bytes === null || !Number.isFinite(bytes)) return "—";
  const units = ["B", "KiB", "MiB", "GiB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

export function formatValue(value: number, unit: string): string {
  if (unit === "Percent") return `${value.toFixed(1)} %`;
  if (unit === "Seconds") return value < 1 ? `${Math.round(value * 1000)} ms` : `${value.toFixed(2)} s`;
  if (unit === "Count") return Number.isInteger(value) ? String(value) : value.toFixed(1);
  return String(value);
}

export function formatMoney(amount: number, currency: string): string {
  try {
    return new Intl.NumberFormat("en", { style: "currency", currency }).format(amount);
  } catch {
    return `${amount.toFixed(2)} ${currency}`;
  }
}
