/** Task definitions in DynamoDB, in the same table as accounts and uploads. An item's `id` says what it is. */
import { ConditionalCheckFailedException, DynamoDBClient, TransactionCanceledException } from "@aws-sdk/client-dynamodb";
import { DynamoDBDocumentClient, GetCommand, PutCommand, TransactWriteCommand, UpdateCommand } from "@aws-sdk/lib-dynamodb";
import type { CardStorage, StoredCard, TaskCard } from "./cards.ts";

/** DynamoDB deletes an item some time after the second in its `expiresAt`. */
const seconds = (at: Date) => Math.floor(at.getTime() / 1000);

const claimKey = (tokenHash: string) => `cardclaim#${tokenHash}`;
const cardKey = (cardId: string) => `card#${cardId}`;
const requestsKey = (cardId: string) => `cardrequests#${cardId}`;

/** `cards` and `requests` are spelled this way in every write, in case DynamoDB ever reserves the words. */
const NAMES = { "#card": "card", "#cards": "cards", "#requests": "requests", "#ids": "ids" };
const names = (...used: (keyof typeof NAMES)[]) => Object.fromEntries(used.map((name) => [name, NAMES[name]]));

/** Which writes of a transaction were refused by their own condition. None when it failed some other way. */
function refusedAt(err: unknown): number[] {
  if (!(err instanceof TransactionCanceledException)) return [];
  return (err.CancellationReasons ?? []).flatMap((reason, i) => (reason.Code === "ConditionalCheckFailed" ? [i] : []));
}

interface ClaimItem {
  cardIds: string[];
  cards: TaskCard[];
  createdAt: string;
  expiresAt: number;
  ownerId?: string;
}

/** A deleted card leaves an empty item behind until DynamoDB clears it, so `card` and `ownerId` can be missing. */
interface CardItem {
  card?: TaskCard;
  ownerId?: string;
  uploadedAt: string;
  requestCount?: number;
}

export function cardStorage(options: { table: string; dynamo?: DynamoDBClient }): CardStorage {
  const TableName = options.table;
  const db = DynamoDBDocumentClient.from(options.dynamo ?? new DynamoDBClient());

  async function get<T>(id: string): Promise<T | null> {
    const { Item } = await db.send(new GetCommand({ TableName, Key: { id }, ConsistentRead: true }));
    return (Item as T | undefined) ?? null;
  }

  async function getCard(id: string): Promise<StoredCard | null> {
    const item = await get<CardItem>(cardKey(id));
    if (!item?.card || !item.ownerId) return null;
    return { card: item.card, ownerId: item.ownerId, uploadedAt: item.uploadedAt, requestCount: item.requestCount ?? 0 };
  }

  return {
    async saveClaim({ tokenHash, cardIds, cards, createdAt, expiresAt }) {
      await db.send(
        new PutCommand({
          TableName,
          Item: { id: claimKey(tokenHash), cardIds, cards, createdAt, expiresAt: seconds(expiresAt) },
          ConditionExpression: "attribute_not_exists(id)",
        }),
      );
    },

    async findClaim(tokenHash) {
      const item = await get<ClaimItem>(claimKey(tokenHash));
      if (!item) return null;
      const { cardIds, cards, createdAt, ownerId } = item;
      return { tokenHash, cardIds, cards, createdAt, expiresAt: new Date(item.expiresAt * 1000), ...(ownerId && { ownerId }) };
    },

    async attach(claim, userId, at, room) {
      const mine = { ":user": userId };
      try {
        // All or nothing: a claim can't end up half with one account and half with another.
        await db.send(
          new TransactWriteCommand({
            TransactItems: [
              {
                Update: {
                  TableName,
                  Key: { id: claimKey(claim.tokenHash) },
                  // The cards move to items of their own, so deleting one later leaves no copy here.
                  UpdateExpression: "SET ownerId = :user, #cards = :none",
                  ConditionExpression: "attribute_exists(id) AND attribute_not_exists(ownerId)",
                  ExpressionAttributeNames: names("#cards"),
                  ExpressionAttributeValues: { ...mine, ":none": [] },
                },
              },
              ...claim.cards.map((card) => ({
                Update: {
                  TableName,
                  Key: { id: cardKey(card.id) },
                  // A card this account already holds is replaced, and keeps its requests.
                  UpdateExpression:
                    "SET #card = :card, ownerId = :user, uploadedAt = :at, requestCount = if_not_exists(requestCount, :zero) REMOVE expiresAt",
                  ConditionExpression: "attribute_not_exists(ownerId) OR ownerId = :user",
                  ExpressionAttributeNames: names("#card"),
                  ExpressionAttributeValues: { ...mine, ":card": card, ":at": at.toISOString(), ":zero": 0 },
                },
              })),
              {
                Update: {
                  TableName,
                  Key: { id: userId },
                  UpdateExpression: "ADD #cards :ids",
                  ConditionExpression: "attribute_exists(id) AND (attribute_not_exists(#cards) OR size(#cards) <= :room)",
                  ExpressionAttributeNames: names("#cards"),
                  ExpressionAttributeValues: { ":ids": new Set(claim.cardIds), ":room": room },
                },
              },
            ],
          }),
        );
        return "attached";
      } catch (err) {
        const refused = refusedAt(err);
        if (!refused.length) throw err;
        // The account's own write comes last. Any other refusal means someone else holds a part of this.
        return refused.some((i) => i <= claim.cards.length) ? "taken" : "full";
      }
    },

    getCard,

    async getCards(ids) {
      const found = await Promise.all(ids.map(getCard));
      return found.filter((card) => card !== null);
    },

    async deleteCard(id, userId, at) {
      // The server has no permission to delete. It empties both items at once, and DynamoDB clears them away.
      const gone = { ":now": seconds(at) };
      try {
        await db.send(
          new TransactWriteCommand({
            TransactItems: [
              {
                Update: {
                  TableName,
                  Key: { id: cardKey(id) },
                  UpdateExpression: "SET expiresAt = :now REMOVE #card, ownerId, uploadedAt, requestCount",
                  ConditionExpression: "ownerId = :user",
                  ExpressionAttributeNames: names("#card"),
                  ExpressionAttributeValues: { ...gone, ":user": userId },
                },
              },
              {
                Update: {
                  TableName,
                  Key: { id: requestsKey(id) },
                  UpdateExpression: "SET expiresAt = :now REMOVE #requests, #ids",
                  ExpressionAttributeNames: names("#requests", "#ids"),
                  ExpressionAttributeValues: gone,
                },
              },
              {
                Update: {
                  TableName,
                  Key: { id: userId },
                  UpdateExpression: "DELETE #cards :ids",
                  ConditionExpression: "attribute_exists(id)",
                  ExpressionAttributeNames: names("#cards"),
                  ExpressionAttributeValues: { ":ids": new Set([id]) },
                },
              },
            ],
          }),
        );
        return true;
      } catch (err) {
        if (refusedAt(err).length) return false;
        throw err;
      }
    },

    async setVerified(card, userId) {
      try {
        await db.send(
          new UpdateCommand({
            TableName,
            Key: { id: cardKey(card.id) },
            UpdateExpression: "SET #card = :card",
            // Only the session that was checked: a task sent again since then is a different one.
            ConditionExpression: "ownerId = :user AND #card.fingerprint = :fingerprint",
            ExpressionAttributeNames: names("#card"),
            ExpressionAttributeValues: { ":card": card, ":user": userId, ":fingerprint": card.fingerprint },
          }),
        );
        return true;
      } catch (err) {
        if (err instanceof ConditionalCheckFailedException) return false;
        throw err;
      }
    },

    async clearVerified(id, userId) {
      try {
        await db.send(
          new UpdateCommand({
            TableName,
            Key: { id: cardKey(id) },
            UpdateExpression: "SET #card.verified = :no",
            ConditionExpression: "ownerId = :user AND attribute_exists(#card)",
            ExpressionAttributeNames: names("#card"),
            ExpressionAttributeValues: { ":no": false, ":user": userId },
          }),
        );
      } catch (err) {
        if (!(err instanceof ConditionalCheckFailedException)) throw err;
      }
    },
  };
}
