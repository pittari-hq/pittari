/** The task-definition side of the DynamoDB table in memory. It changes the same accounts the account API reads. */
import type { UserRecord } from "../src/accounts.ts";
import type { CardClaim, CardStorage, StoredCard } from "../src/cards.ts";

export function cardMemory(users: Map<string, UserRecord>) {
  const claims = new Map<string, CardClaim>();
  const cards = new Map<string, StoredCard>();
  const storage: CardStorage = {
    saveClaim: async (claim) => void claims.set(claim.tokenHash, claim),
    findClaim: async (tokenHash) => claims.get(tokenHash) ?? null,
    async attach(claim, userId, at, room) {
      const user = users.get(userId)!;
      const others = claim.cards.some((c) => cards.has(c.id) && cards.get(c.id)!.ownerId !== userId);
      if (claims.get(claim.tokenHash)!.ownerId || others) return "taken";
      if ((user.cards?.size ?? 0) > room) return "full";
      claims.set(claim.tokenHash, { ...claim, ownerId: userId, cards: [] });
      for (const c of claim.cards) {
        const requestCount = cards.get(c.id)?.requestCount ?? 0;
        cards.set(c.id, { card: c, ownerId: userId, uploadedAt: at.toISOString(), requestCount });
      }
      users.set(userId, { ...user, cards: new Set([...(user.cards ?? []), ...claim.cardIds]) });
      return "attached";
    },
    getCard: async (id) => cards.get(id) ?? null,
    getCards: async (ids) => ids.flatMap((id) => cards.get(id) ?? []),
    async deleteCard(id, userId) {
      if (cards.get(id)?.ownerId !== userId) return false;
      cards.delete(id);
      const user = users.get(userId)!;
      users.set(userId, { ...user, cards: new Set([...(user.cards ?? [])].filter((held) => held !== id)) });
      return true;
    },
    async setVerified(card, userId) {
      const held = cards.get(card.id);
      if (held?.ownerId !== userId || held.card.fingerprint !== card.fingerprint) return false;
      cards.set(card.id, { ...held, card });
      return true;
    },
    async clearVerified(id, userId) {
      const held = cards.get(id);
      if (held?.ownerId === userId) cards.set(id, { ...held, card: { ...held.card, verified: false } });
    },
  };
  return { storage, claims, cards };
}
