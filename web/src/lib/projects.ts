import type { Listing, Project } from "../api";

/** The same repo or folder, seen in two uploads. A repo is its remote, wherever it is checked out. */
export function sameProject(a: Project, b: Project): boolean {
  return a.id === b.id || (a.remote !== null && a.remote === b.remote);
}

/** Newest upload first. */
export function newestFirst(listings: Listing[]): Listing[] {
  return [...listings].sort((a, b) => b.createdAt.localeCompare(a.createdAt));
}

/**
 * Every project in the seller's uploads, once each, connected ones first. Two uploads can
 * hold the same project and the same sessions, so its counts come from the newest, not a sum.
 */
export function myProjects(listings: Listing[]): Project[] {
  const mine: Project[] = [];
  for (const project of newestFirst(listings).flatMap((l) => l.projects)) {
    const known = mine.find((p) => sameProject(p, project));
    if (known) known.connected ||= project.connected;
    else mine.push({ ...project });
  }
  const rank = (p: Project) => (p.connected ? 0 : p.onGitHub ? 1 : 2);
  return mine.sort((a, b) => rank(a) - rank(b));
}
