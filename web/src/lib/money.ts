import type { EstimateRange } from "../api";

const usd = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});

export function formatUsd(amount: number): string {
  return usd.format(amount);
}

/** "$75 - $270". An estimate is always shown as a range, even when both ends are the same. */
export function formatUsdRange({ lowUsd, highUsd }: EstimateRange): string {
  return `${formatUsd(lowUsd)} - ${formatUsd(highUsd)}`;
}

/** What several estimates come to together: the low ends added up, and the high ends. */
export function sumEstimates(estimates: EstimateRange[]): EstimateRange {
  return estimates.reduce(
    (total, e) => ({
      lowUsd: total.lowUsd + e.lowUsd,
      highUsd: total.highUsd + e.highUsd,
    }),
    { lowUsd: 0, highUsd: 0 },
  );
}
