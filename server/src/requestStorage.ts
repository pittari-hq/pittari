/** Buyers' requests in DynamoDB, in the same table as everything else. An item's `id` says what it is. */
import { ConditionalCheckFailedException, DynamoDBClient, TransactionCanceledException } from "@aws-sdk/client-dynamodb";
import { DynamoDBDocumentClient, GetCommand, TransactWriteCommand, UpdateCommand } from "@aws-sdk/lib-dynamodb";
import { hash } from "./http.ts";
import type { BuyRequest, OldRequest, RequestStorage } from "./requests.ts";

/** DynamoDB deletes an item some time after the second in its `expiresAt`. */
const seconds = (at: Date) => Math.floor(at.getTime() / 1000);

const requestKey = (id: string) => `request#${id}`;
/** Hashed, so the key of an item never holds something that works as a link. */
const tokenKey = (token: string) => `requesttoken#${hash(token)}`;
const cardKey = (cardId: string) => `card#${cardId}`;
const listKey = (cardId: string) => `cardrequests#${cardId}`;

/** What a request is stored as: itself, minus the id the key already holds. A dropped one has no buyer. */
type Item = Partial<BuyRequest>;

export function requestStorage(options: { table: string; dynamo?: DynamoDBClient }): RequestStorage {
  const TableName = options.table;
  const db = DynamoDBDocumentClient.from(options.dynamo ?? new DynamoDBClient(), {
    marshallOptions: { removeUndefinedValues: true },
  });

  async function read<T>(id: string): Promise<T | null> {
    const { Item } = await db.send(new GetCommand({ TableName, Key: { id }, ConsistentRead: true }));
    return (Item as T | undefined) ?? null;
  }

  const whole = (id: string, item: Item | null | undefined): BuyRequest | null =>
    item?.buyer ? ({ ...item, id } as BuyRequest) : null;

  const get = async (id: string) => whole(id, await read<Item>(requestKey(id)));

  return {
    async create(request, expiresAt) {
      const { id, ...rest } = request;
      const expires = seconds(expiresAt);
      await db.send(
        new TransactWriteCommand({
          TransactItems: [
            {
              Put: {
                TableName,
                Item: { ...rest, id: requestKey(id), expiresAt: expires },
                ConditionExpression: "attribute_not_exists(id)",
              },
            },
            { Put: { TableName, Item: { id: tokenKey(request.buyerToken), requestId: id, expiresAt: expires } } },
          ],
        }),
      );
    },

    get,

    async findByToken(token) {
      const pointer = await read<{ requestId: string }>(tokenKey(token));
      const request = pointer && (await get(pointer.requestId));
      // The key is a hash of the token, so this only guards against two tokens that hash alike.
      return request?.buyerToken === token ? request : null;
    },

    async confirm(request, at, most) {
      try {
        // All or nothing, and counted on the task in the same step, so two at once can't both slip under the cap.
        await db.send(
          new TransactWriteCommand({
            TransactItems: [
              {
                Update: {
                  TableName,
                  Key: { id: requestKey(request.id) },
                  UpdateExpression: "SET confirmedAt = :at REMOVE expiresAt",
                  ConditionExpression: "attribute_exists(#buyer) AND attribute_not_exists(confirmedAt)",
                  ExpressionAttributeNames: { "#buyer": "buyer" },
                  ExpressionAttributeValues: { ":at": at.toISOString() },
                },
              },
              {
                Update: {
                  TableName,
                  Key: { id: cardKey(request.cardId) },
                  UpdateExpression: "ADD requestCount :one",
                  ConditionExpression: "ownerId = :owner AND (attribute_not_exists(requestCount) OR requestCount < :most)",
                  ExpressionAttributeValues: { ":one": 1, ":most": most, ":owner": request.ownerId },
                },
              },
              {
                Update: {
                  TableName,
                  Key: { id: listKey(request.cardId) },
                  // A task that was deleted and claimed again starts a new list, which must not expire.
                  UpdateExpression: "SET #ids = list_append(if_not_exists(#ids, :none), :new) REMOVE expiresAt",
                  ExpressionAttributeNames: { "#ids": "ids" },
                  ExpressionAttributeValues: { ":none": [], ":new": [request.id] },
                },
              },
              {
                Update: {
                  TableName,
                  Key: { id: tokenKey(request.buyerToken) },
                  UpdateExpression: "REMOVE expiresAt",
                  ConditionExpression: "attribute_exists(id)",
                },
              },
            ],
          }),
        );
        return "confirmed";
      } catch (err) {
        if (!(err instanceof TransactionCanceledException)) throw err;
        const refused = (err.CancellationReasons ?? []).map((reason) => reason.Code === "ConditionalCheckFailed");
        if (!refused.some(Boolean)) throw err;
        return refused[0] ? "already" : "full";
      }
    },

    async forCard(cardId) {
      const item = await read<{ ids?: string[]; requests?: OldRequest[] }>(listKey(cardId));
      return { ids: item?.ids ?? [], old: item?.requests ?? [] };
    },

    async change(id, fields, rule = {}) {
      const set = Object.entries(fields).filter(([, value]) => value !== undefined);
      const names: Record<string, string> = { "#buyer": "buyer" };
      const values: Record<string, unknown> = {};
      const name = (field: string) => ((names[`#${field}`] = field), `#${field}`);
      set.forEach(([field, value]) => (values[`:${field}`] = value));
      try {
        const { Attributes } = await db.send(
          new UpdateCommand({
            TableName,
            Key: { id: requestKey(id) },
            UpdateExpression: `SET ${set.map(([field]) => `${name(field)} = :${field}`).join(", ")}`,
            ConditionExpression: [
              "attribute_exists(#buyer)",
              ...(rule.given ?? []).map((field) => `attribute_exists(${name(field)})`),
              ...(rule.unless ?? []).map((field) => `attribute_not_exists(${name(field)})`),
            ].join(" AND "),
            ExpressionAttributeNames: names,
            ExpressionAttributeValues: values,
            ReturnValues: "ALL_NEW",
          }),
        );
        return whole(id, Attributes as Item);
      } catch (err) {
        if (err instanceof ConditionalCheckFailedException) return null;
        throw err;
      }
    },

    async drop(request, at) {
      // The server has no permission to delete. It empties both items, and DynamoDB clears them away.
      const gone = { ":now": seconds(at) };
      await db.send(
        new TransactWriteCommand({
          TransactItems: [
            {
              Update: {
                TableName,
                Key: { id: requestKey(request.id) },
                // Spelled this way in case DynamoDB ever reserves one of the words.
                UpdateExpression: "SET expiresAt = :now REMOVE #buyer, #message, #criteria, #token, #checks",
                ExpressionAttributeNames: {
                  "#buyer": "buyer",
                  "#message": "message",
                  "#criteria": "criteria",
                  "#token": "buyerToken",
                  "#checks": "checks",
                },
                ExpressionAttributeValues: gone,
              },
            },
            {
              Update: {
                TableName,
                Key: { id: tokenKey(request.buyerToken) },
                UpdateExpression: "SET expiresAt = :now REMOVE requestId",
                ExpressionAttributeValues: gone,
              },
            },
          ],
        }),
      );
    },
  };
}
