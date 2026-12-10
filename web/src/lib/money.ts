import type { EstimateRange } from "../api";

const usd = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});

export function formatUsd(amount: number): string {
  return usd.format(amount);
}

/** "$80 - $420". An estimate is always shown as its range. */
export function formatUsdRange({ lowUsd, highUsd }: EstimateRange): string {
  return lowUsd === highUsd
    ? formatUsd(highUsd)
    : `${formatUsd(lowUsd)} - ${formatUsd(highUsd)}`;
}

export function addRanges(ranges: EstimateRange[]): EstimateRange {
  return ranges.reduce(
    (sum, r) => ({
      lowUsd: sum.lowUsd + r.lowUsd,
      highUsd: sum.highUsd + r.highUsd,
    }),
    { lowUsd: 0, highUsd: 0 },
  );
}

/** 11_400_000 -> "11.4M", 820_000 -> "820K" */
export function formatTokens(tokens: number): string {
  if (tokens >= 1_000_000) return `${(tokens / 1_000_000).toFixed(1)}M`;
  if (tokens >= 1_000) return `${Math.round(tokens / 1_000)}K`;
  return String(tokens);
}
