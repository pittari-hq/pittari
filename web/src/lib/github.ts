import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { api, type Listing } from "../api";

/** The trip to GitHub this tab is on: for which listing, and what was connected when it started. */
interface Trip {
  listingId: string;
  connected: number;
  /** The tab was opened for the trip, so it can close once the trip is over. */
  ownTab: boolean;
}

const KEY = "surrender_github_trip";

const connectedIn = (listing: Listing) =>
  listing.projects.filter((p) => p.connected).length;

function lastTrip(): Trip | null {
  try {
    return JSON.parse(sessionStorage.getItem(KEY) ?? "null") as Trip | null;
  } catch {
    return null;
  }
}

/**
 * Send the seller to GitHub in a tab of its own. GitHub sends nobody back after a change to an
 * account that already has the app, so the page they left has to still be there.
 */
export function useOpenGitHub() {
  const navigate = useNavigate();
  return (listing: Listing) => {
    const path = `/github/start/${listing.id}`;
    // A page of this app goes first: a browser blocks a tab opened after waiting for GitHub's link.
    if (!window.open(`${path}?tab=new`, "_blank")) navigate(path);
  };
}

/** Take this tab on to GitHub to choose repos. The mock's "GitHub" is a page of this app. */
export function useGitHubRedirect() {
  const navigate = useNavigate();
  return async (listing: Listing, ownTab = lastTrip()?.ownTab ?? false) => {
    const { url } = await api.getGitHubInstallUrl(listing.id);
    const connected = connectedIn(listing);
    const trip: Trip = { listingId: listing.id, connected, ownTab };
    sessionStorage.setItem(KEY, JSON.stringify(trip));
    if (url.startsWith("/")) navigate(url, { replace: true });
    else window.location.replace(url);
  };
}

/** The trip is over: close the tab if it was opened for it. The caller still shows a page, in case the browser won't. */
export function endTrip(): void {
  const ownTab = lastTrip()?.ownTab;
  sessionStorage.removeItem(KEY);
  if (ownTab) window.close();
}

/** Runs `refresh` when the seller comes back to this page, since repos change on GitHub in another tab. */
export function useOnReturn(refresh: () => void): void {
  useEffect(() => {
    // The browser's back button can also bring the page back as it was left.
    const back = (e: PageTransitionEvent) => e.persisted && refresh();
    window.addEventListener("focus", refresh);
    window.addEventListener("pageshow", back);
    return () => {
      window.removeEventListener("focus", refresh);
      window.removeEventListener("pageshow", back);
    };
  }, [refresh]);
}

/** True when the seller came back from GitHub with no more repos connected than they left with. */
export function nothingNew(listing: Listing): boolean {
  const trip = lastTrip();
  return (
    trip?.listingId === listing.id && connectedIn(listing) <= trip.connected
  );
}
