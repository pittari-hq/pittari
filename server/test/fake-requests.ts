/** Buyers' requests in memory, counted on the same cards the card API reads. */
import type { StoredCard } from "../src/cards.ts";
import type { BuyRequest, OldRequest, RequestStorage } from "../src/requests.ts";

export function requestMemory(cards: Map<string, StoredCard>) {
  const requests = new Map<string, BuyRequest>();
  const lists = new Map<string, string[]>();
  const old = new Map<string, OldRequest[]>();
  const storage: RequestStorage = {
    async create(request, expiresAt) {
      requests.set(request.id, { ...request, expiresAt: Math.floor(expiresAt.getTime() / 1000) });
    },
    get: async (id) => requests.get(id) ?? null,
    findByToken: async (token) => [...requests.values()].find((r) => r.buyerToken === token) ?? null,
    async confirm(request, at, most) {
      const held = requests.get(request.id);
      if (!held || held.confirmedAt) return "already";
      const card = cards.get(request.cardId);
      if (!card || card.ownerId !== request.ownerId || card.requestCount >= most) return "full";
      cards.set(request.cardId, { ...card, requestCount: card.requestCount + 1 });
      const { expiresAt: _, ...kept } = held;
      requests.set(request.id, { ...kept, confirmedAt: at.toISOString() });
      lists.set(request.cardId, [...(lists.get(request.cardId) ?? []), request.id]);
      return "confirmed";
    },
    forCard: async (cardId) => ({ ids: lists.get(cardId) ?? [], old: old.get(cardId) ?? [] }),
    async change(id, fields, rule = {}) {
      const held = requests.get(id);
      const allowed =
        held &&
        (rule.given ?? []).every((field) => held[field] !== undefined) &&
        (rule.unless ?? []).every((field) => held[field] === undefined);
      if (!allowed) return null;
      const next = { ...held, ...fields };
      requests.set(id, next);
      return next;
    },
    drop: async (request) => void requests.delete(request.id),
  };
  return { storage, requests, lists, old };
}
