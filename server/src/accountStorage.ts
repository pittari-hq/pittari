/** Accounts in DynamoDB, in the same table as the upload records. An item's `id` says what it is. */
import { ConditionalCheckFailedException, DynamoDBClient, TransactionCanceledException } from "@aws-sdk/client-dynamodb";
import {
  DynamoDBDocumentClient,
  GetCommand,
  PutCommand,
  TransactWriteCommand,
  UpdateCommand,
  type UpdateCommandInput,
} from "@aws-sdk/lib-dynamodb";
import type { AccountStorage, Session, UserRecord } from "./accounts.ts";
import type { CliSignIn } from "./cliSignIn.ts";
import type { GoogleTrip } from "./google.ts";
import { hash } from "./http.ts";
import type { UploadRecord } from "./uploads.ts";

/** DynamoDB deletes an item some time after the second in its `expiresAt`, so the time is checked here too. */
const seconds = (at: Date) => Math.floor(at.getTime() / 1000);

const emailKey = (email: string) => `email#${email}`;
const googleKey = (sub: string) => `google#${sub}`;
const profileKey = (profileId: string) => `profile#${profileId}`;
const usernameKey = (username: string) => `username#${username}`;
const sessionKey = (tokenHash: string) => `session#${tokenHash}`;
const tripKey = (stateHash: string) => `trip#${stateHash}`;
export const claimKey = (claimTokenHash: string) => `claim#${claimTokenHash}`;
const confirmationKey = (tokenHash: string) => `emailconfirm#${tokenHash}`;
const queueKey = (queue: string) => `queue#${queue}`;
const cliSignInKey = (codeHash: string) => `clisignin#${codeHash}`;
const cliTokenKey = (tokenHash: string) => `clitoken#${tokenHash}`;

/** True when the write was refused by one of its own conditions, and not by a fault. */
function refused(err: unknown): boolean {
  if (err instanceof ConditionalCheckFailedException) return true;
  return (
    err instanceof TransactionCanceledException &&
    (err.CancellationReasons ?? []).some((r) => r.Code === "ConditionalCheckFailed")
  );
}

export function accountStorage(options: { table: string; dynamo?: DynamoDBClient }): AccountStorage {
  const TableName = options.table;
  const db = DynamoDBDocumentClient.from(options.dynamo ?? new DynamoDBClient(), {
    marshallOptions: { removeUndefinedValues: true },
  });

  async function get<T>(id: string): Promise<T | null> {
    const { Item } = await db.send(new GetCommand({ TableName, Key: { id }, ConsistentRead: true }));
    return (Item as T | undefined) ?? null;
  }

  /** A deleted account leaves an empty item behind until DynamoDB clears it. */
  async function getUser(id: string): Promise<UserRecord | null> {
    const user = await get<UserRecord>(id);
    return user?.email ? user : null;
  }

  /** Email addresses and Google accounts each have an item that names their account. */
  async function follow(id: string): Promise<UserRecord | null> {
    const pointer = await get<{ userId?: string }>(id);
    return pointer?.userId ? getUser(pointer.userId) : null;
  }

  async function updateUser(userId: string, change: Partial<UpdateCommandInput>): Promise<UserRecord> {
    const { Attributes } = await db.send(
      new UpdateCommand({
        TableName,
        Key: { id: userId },
        ConditionExpression: "attribute_exists(id)",
        ReturnValues: "ALL_NEW",
        ...change,
      }),
    );
    return Attributes as UserRecord;
  }

  // A deleted account's pointers are emptied, not removed, so an empty one may be taken again.
  const pointTo = (id: string, userId: string) => ({
    Put: { TableName, Item: { id, userId }, ConditionExpression: "attribute_not_exists(userId)" },
  });

  // A web session and a CLI's token are the same fields under different ids, so one is never read as the other.
  async function saveToken(id: string, { userId, version, expiresAt }: Session): Promise<void> {
    await db.send(new PutCommand({ TableName, Item: { id, userId, version, expiresAt: seconds(expiresAt) } }));
  }

  async function getToken(id: string): Promise<Session | null> {
    const item = await get<{ userId: string; version: number; expiresAt: number }>(id);
    return item && { userId: item.userId, version: item.version, expiresAt: new Date(item.expiresAt * 1000) };
  }

  async function endToken(id: string, now: Date): Promise<void> {
    try {
      // The server has no permission to delete, so it ends the token and DynamoDB clears it away.
      await db.send(
        new UpdateCommand({
          TableName,
          Key: { id },
          UpdateExpression: "SET expiresAt = :now",
          ConditionExpression: "attribute_exists(id)",
          ExpressionAttributeValues: { ":now": seconds(now) },
        }),
      );
    } catch (err) {
      if (!refused(err)) throw err;
    }
  }

  return {
    async allow(key, { tries, windowMs }, now) {
      const window = Math.floor(now.getTime() / windowMs);
      try {
        await db.send(
          new UpdateCommand({
            TableName,
            // Hashed, so the table never holds an IP address.
            Key: { id: `tries#${hash(`${window} ${key}`)}` },
            UpdateExpression: "ADD tries :one SET expiresAt = :expires",
            ConditionExpression: "attribute_not_exists(tries) OR tries < :most",
            ExpressionAttributeValues: {
              ":one": 1,
              ":most": tries,
              ":expires": seconds(new Date((window + 1) * windowMs)),
            },
          }),
        );
        return true;
      } catch (err) {
        if (refused(err)) return false;
        throw err;
      }
    },

    async createUser(user) {
      // The username's item comes first, so a refusal can be told apart from the others.
      const TransactItems = [
        ...(user.username ? [pointTo(usernameKey(user.username), user.id)] : []),
        { Put: { TableName, Item: user, ConditionExpression: "attribute_not_exists(id)" } },
        pointTo(emailKey(user.email), user.id),
        ...(user.googleSub ? [pointTo(googleKey(user.googleSub), user.id)] : []),
        ...(user.profileId ? [pointTo(profileKey(user.profileId), user.id)] : []),
      ];
      try {
        // All or nothing: two sign-ups with one email, or with one username, can't both succeed.
        await db.send(new TransactWriteCommand({ TransactItems }));
        return "created";
      } catch (err) {
        if (!refused(err)) throw err;
        const first = (err as TransactionCanceledException).CancellationReasons?.[0];
        return user.username && first?.Code === "ConditionalCheckFailed" ? "username-taken" : "account-exists";
      }
    },

    findByUsername: (username) => follow(usernameKey(username)),

    async setUsername(userId, username) {
      try {
        await db.send(
          new TransactWriteCommand({
            TransactItems: [
              {
                Update: {
                  TableName,
                  Key: { id: userId },
                  UpdateExpression: "SET username = :username",
                  ConditionExpression: "attribute_exists(id) AND attribute_not_exists(username)",
                  ExpressionAttributeValues: { ":username": username },
                },
              },
              pointTo(usernameKey(username), userId),
            ],
          }),
        );
      } catch (err) {
        if (refused(err)) return null;
        throw err;
      }
      return getUser(userId);
    },

    getUser,
    findByEmail: (email) => follow(emailKey(email)),
    findByGoogle: (sub) => follow(googleKey(sub)),
    findByProfile: (profileId) => follow(profileKey(profileId)),

    async addProfile(userId, profileId) {
      try {
        await db.send(
          new TransactWriteCommand({
            TransactItems: [
              {
                Update: {
                  TableName,
                  Key: { id: userId },
                  UpdateExpression: "SET profileId = :profile",
                  ConditionExpression: "attribute_exists(id) AND attribute_not_exists(profileId)",
                  ExpressionAttributeValues: { ":profile": profileId },
                },
              },
              pointTo(profileKey(profileId), userId),
            ],
          }),
        );
      } catch (err) {
        // Another request gave it one a moment ago, and that one stays.
        if (!refused(err)) throw err;
      }
      return (await getUser(userId))!;
    },

    async switchToGoogle(user, sub) {
      await db.send(
        new TransactWriteCommand({
          TransactItems: [
            {
              Update: {
                TableName,
                Key: { id: user.id },
                UpdateExpression: "SET googleSub = :sub ADD sessionVersion :one REMOVE passwordHash",
                ConditionExpression: "attribute_exists(id) AND attribute_not_exists(googleSub)",
                ExpressionAttributeValues: { ":sub": sub, ":one": 1 },
              },
            },
            pointTo(googleKey(sub), user.id),
          ],
        }),
      );
      return (await getUser(user.id))!;
    },

    completeTutorial: (userId, at) =>
      updateUser(userId, {
        UpdateExpression: "SET tutorialCompletedAt = if_not_exists(tutorialCompletedAt, :at)",
        ExpressionAttributeValues: { ":at": at.toISOString() },
      }),

    acceptPolicies: (userId, acceptance) =>
      updateUser(userId, {
        UpdateExpression: "SET policiesAccepted = :accepted",
        ExpressionAttributeValues: { ":accepted": acceptance },
      }),

    saveSession: (tokenHash, session) => saveToken(sessionKey(tokenHash), session),
    getSession: (tokenHash) => getToken(sessionKey(tokenHash)),
    endSession: (tokenHash, now) => endToken(sessionKey(tokenHash), now),

    async saveGoogleTrip(stateHash, trip, expiresAt) {
      await db.send(
        new PutCommand({ TableName, Item: { id: tripKey(stateHash), ...trip, expiresAt: seconds(expiresAt) } }),
      );
    },

    async takeGoogleTrip(stateHash, now) {
      try {
        const { Attributes } = await db.send(
          new UpdateCommand({
            TableName,
            Key: { id: tripKey(stateHash) },
            UpdateExpression: "SET used = :yes",
            ConditionExpression: "attribute_exists(id) AND attribute_not_exists(used) AND expiresAt > :now",
            ExpressionAttributeValues: { ":yes": true, ":now": seconds(now) },
            ReturnValues: "ALL_NEW",
          }),
        );
        const { verifier, nonce } = Attributes as GoogleTrip;
        return { verifier, nonce };
      } catch (err) {
        if (refused(err)) return null;
        throw err;
      }
    },

    async findClaim(claimTokenHash) {
      const pointer = await get<{ uploadId: string }>(claimKey(claimTokenHash));
      return pointer && get<UploadRecord>(pointer.uploadId);
    },

    async getUploads(ids) {
      const found = await Promise.all(ids.map((id) => get<UploadRecord>(id)));
      return found.filter((u) => u !== null);
    },

    async claim(uploadId, userId) {
      try {
        await db.send(
          new TransactWriteCommand({
            TransactItems: [
              {
                Update: {
                  TableName,
                  Key: { id: uploadId },
                  UpdateExpression: "SET ownerId = :user",
                  ConditionExpression: "attribute_exists(id) AND (attribute_not_exists(ownerId) OR ownerId = :user)",
                  ExpressionAttributeValues: { ":user": userId },
                },
              },
              {
                Update: {
                  TableName,
                  Key: { id: userId },
                  UpdateExpression: "ADD uploads :upload",
                  ConditionExpression: "attribute_exists(id)",
                  ExpressionAttributeValues: { ":upload": new Set([uploadId]) },
                },
              },
            ],
          }),
        );
        return true;
      } catch (err) {
        if (refused(err)) return false;
        throw err;
      }
    },

    async saveEmailConfirmation(tokenHash, userId, expiresAt) {
      await db.send(
        new PutCommand({ TableName, Item: { id: confirmationKey(tokenHash), userId, expiresAt: seconds(expiresAt) } }),
      );
    },

    async takeEmailConfirmation(tokenHash, now) {
      try {
        const { Attributes } = await db.send(
          new UpdateCommand({
            TableName,
            Key: { id: confirmationKey(tokenHash) },
            UpdateExpression: "SET used = :yes",
            ConditionExpression: "attribute_exists(id) AND attribute_not_exists(used) AND expiresAt > :now",
            ExpressionAttributeValues: { ":yes": true, ":now": seconds(now) },
            ReturnValues: "ALL_NEW",
          }),
        );
        return (Attributes as { userId: string }).userId;
      } catch (err) {
        if (refused(err)) return null;
        throw err;
      }
    },

    confirmEmail: (userId, at) =>
      updateUser(userId, {
        UpdateExpression: "SET emailConfirmedAt = if_not_exists(emailConfirmedAt, :at)",
        ExpressionAttributeValues: { ":at": at.toISOString() },
      }),

    async requestDeletion(userId, at) {
      try {
        return await updateUser(userId, {
          UpdateExpression: "SET deletionRequestedAt = :at REMOVE deletionDoneAt",
          // An open request keeps its date, which is what the 30 days are counted from.
          ConditionExpression:
            "attribute_exists(id) AND (attribute_not_exists(deletionRequestedAt) OR attribute_exists(deletionDoneAt))",
          ExpressionAttributeValues: { ":at": at.toISOString() },
        });
      } catch (err) {
        if (!refused(err)) throw err;
        return (await getUser(userId))!;
      }
    },

    finishDeletion: (userId, at) =>
      updateUser(userId, {
        UpdateExpression: "SET deletionDoneAt = :at REMOVE uploads",
        ExpressionAttributeValues: { ":at": at.toISOString() },
      }),

    async deleteUser(user, at) {
      const expiresAt = seconds(at);
      // The server has no permission to delete, so each item is replaced by an empty one that expires now.
      const empty = (id: string) => ({ Put: { TableName, Item: { id, expiresAt } } });
      await db.send(
        new TransactWriteCommand({
          TransactItems: [
            empty(user.id),
            empty(emailKey(user.email)),
            ...(user.username ? [empty(usernameKey(user.username))] : []),
            ...(user.googleSub ? [empty(googleKey(user.googleSub))] : []),
            ...(user.profileId ? [empty(profileKey(user.profileId))] : []),
          ],
        }),
      );
    },

    async queueAdd(queue, id) {
      await db.send(
        new UpdateCommand({
          TableName,
          Key: { id: queueKey(queue) },
          UpdateExpression: "ADD ids :id",
          ExpressionAttributeValues: { ":id": new Set([id]) },
        }),
      );
    },

    async queueRemove(queue, id) {
      await db.send(
        new UpdateCommand({
          TableName,
          Key: { id: queueKey(queue) },
          UpdateExpression: "DELETE ids :id",
          ExpressionAttributeValues: { ":id": new Set([id]) },
        }),
      );
    },

    async queueList(queue) {
      const item = await get<{ ids?: Set<string> }>(queueKey(queue));
      return [...(item?.ids ?? [])].sort();
    },

    async saveCliSignIn(codeHash, secretHash, expiresAt) {
      await db.send(
        new PutCommand({ TableName, Item: { id: cliSignInKey(codeHash), secretHash, expiresAt: seconds(expiresAt) } }),
      );
    },

    async getCliSignIn(codeHash, now) {
      const item = await get<CliSignIn & { expiresAt: number }>(cliSignInKey(codeHash));
      if (!item || item.expiresAt <= seconds(now)) return null;
      return { secretHash: item.secretHash, userId: item.userId, used: item.used };
    },

    async approveCliSignIn(codeHash, userId, now) {
      try {
        await db.send(
          new UpdateCommand({
            TableName,
            Key: { id: cliSignInKey(codeHash) },
            UpdateExpression: "SET userId = :user",
            ConditionExpression:
              "attribute_exists(id) AND expiresAt > :now AND (attribute_not_exists(userId) OR userId = :user)",
            ExpressionAttributeValues: { ":user": userId, ":now": seconds(now) },
          }),
        );
        return true;
      } catch (err) {
        if (refused(err)) return false;
        throw err;
      }
    },

    async takeCliSignIn(codeHash, now) {
      try {
        const { Attributes } = await db.send(
          new UpdateCommand({
            TableName,
            Key: { id: cliSignInKey(codeHash) },
            UpdateExpression: "SET used = :yes",
            ConditionExpression: "attribute_exists(userId) AND attribute_not_exists(used) AND expiresAt > :now",
            ExpressionAttributeValues: { ":yes": true, ":now": seconds(now) },
            ReturnValues: "ALL_NEW",
          }),
        );
        return (Attributes as { userId: string }).userId;
      } catch (err) {
        if (refused(err)) return null;
        throw err;
      }
    },

    saveCliToken: (tokenHash, session) => saveToken(cliTokenKey(tokenHash), session),
    getCliToken: (tokenHash) => getToken(cliTokenKey(tokenHash)),
    endCliToken: (tokenHash, now) => endToken(cliTokenKey(tokenHash), now),
  };
}
