/** Where uploads are kept: bundles and manifests in S3, one small record per upload in DynamoDB. */
import { createHash } from "node:crypto";
import { ConditionalCheckFailedException, DynamoDBClient } from "@aws-sdk/client-dynamodb";
import {
  CompleteMultipartUploadCommand,
  CreateMultipartUploadCommand,
  DeleteObjectTaggingCommand,
  ListPartsCommand,
  NoSuchUpload,
  PutObjectCommand,
  PutObjectTaggingCommand,
  S3Client,
  UploadPartCommand,
} from "@aws-sdk/client-s3";
import {
  DynamoDBDocumentClient,
  GetCommand,
  PutCommand,
  TransactWriteCommand,
  UpdateCommand,
} from "@aws-sdk/lib-dynamodb";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";
import { claimKey } from "./accountStorage.ts";
import { type Storage, type StoredPart, UPLOAD_TTL_MS, type UploadRecord } from "./uploads.ts";

/** The CLI asks for a new address when one runs out, so this only has to outlast a slow batch. */
const PART_URL_SECONDS = 60 * 60;
const DAY_MS = 24 * 60 * 60 * 1000;
const COUNTER_TTL_MS = 2 * DAY_MS;
/** A day after the upload itself expires, so a late finish still finds its record. */
const RECORD_TTL_MS = UPLOAD_TTL_MS + DAY_MS;
/** A rule on the bucket deletes anything that still carries this tag after 8 days. */
const UNFINISHED_TAG = "state=unfinished";
/** And anything with this one after a day. */
const REPLACED_TAG = { Key: "state", Value: "replaced" };
/** The record goes too, once the files have. */
const REPLACED_RECORD_TTL_MS = 2 * DAY_MS;

/** DynamoDB deletes an item some time after the second in its `expiresAt`. */
const expiry = (from: number, ttlMs: number) => Math.floor((from + ttlMs) / 1000);

export interface AwsStorageOptions {
  bucket: string;
  table: string;
  dailyBytesPerNetwork: number;
  dailyBytesTotal: number;
  s3?: S3Client;
  dynamo?: DynamoDBClient;
}

/** The CLI sends plain bytes, so S3 must not expect the checksum the SDK would add by default. */
export const S3_DEFAULTS = { requestChecksumCalculation: "WHEN_REQUIRED" } as const;

export const bundleKey = (uploadId: string) => `uploads/${uploadId}/bundle.tar.zst`;
export const manifestKey = (uploadId: string) => `uploads/${uploadId}/manifest.json`;

export function awsStorage(options: AwsStorageOptions): Storage {
  const { bucket: Bucket, table: TableName } = options;
  const s3 = options.s3 ?? new S3Client(S3_DEFAULTS);
  const db = DynamoDBDocumentClient.from(options.dynamo ?? new DynamoDBClient(), {
    marshallOptions: { removeUndefinedValues: true },
  });

  /** Adds to a counter in one step, so two uploads at once can't both slip under the limit. */
  async function count(id: string, bytes: number, limit: number, now: Date): Promise<boolean> {
    if (bytes > limit) return false;
    try {
      await db.send(
        new UpdateCommand({
          TableName,
          Key: { id },
          UpdateExpression: "ADD #used :bytes SET #expires = :expires",
          ConditionExpression: "attribute_not_exists(#used) OR #used <= :room",
          ExpressionAttributeNames: { "#used": "usedBytes", "#expires": "expiresAt" },
          ExpressionAttributeValues: {
            ":bytes": bytes,
            ":room": limit - bytes,
            ":expires": expiry(now.getTime(), COUNTER_TTL_MS),
          },
        }),
      );
      return true;
    } catch (err) {
      if (err instanceof ConditionalCheckFailedException) return false;
      throw err;
    }
  }

  return {
    async reserve(network, bytes, now) {
      const day = now.toISOString().slice(0, 10);
      // The address itself is never stored, and the counter is deleted after two days.
      const who = createHash("sha256").update(`${day} ${network}`).digest("hex");
      return (
        (await count(`limit#${day}#${who}`, bytes, options.dailyBytesPerNetwork, now)) &&
        (await count(`limit#${day}#total`, bytes, options.dailyBytesTotal, now))
      );
    },

    async startBundle(uploadId, bundleSha256) {
      const { UploadId } = await s3.send(
        new CreateMultipartUploadCommand({
          Bucket,
          Key: bundleKey(uploadId),
          ContentType: "application/zstd",
          Metadata: { sha256: bundleSha256 },
        }),
      );
      if (!UploadId) throw new Error("S3 returned no upload id");
      return UploadId;
    },

    async saveManifest(uploadId, manifest) {
      await s3.send(
        new PutObjectCommand({
          Bucket,
          Key: manifestKey(uploadId),
          ContentType: "application/json",
          Tagging: UNFINISHED_TAG,
          Body: JSON.stringify(manifest),
        }),
      );
    },

    async createRecord(record) {
      await db.send(
        new PutCommand({
          TableName,
          Item: { ...record, expiresAt: expiry(Date.parse(record.createdAt), RECORD_TTL_MS) },
          ConditionExpression: "attribute_not_exists(id)",
        }),
      );
    },

    async getRecord(uploadId) {
      const { Item } = await db.send(new GetCommand({ TableName, Key: { id: uploadId }, ConsistentRead: true }));
      return (Item as UploadRecord | undefined) ?? null;
    },

    async markJoining(uploadId) {
      await db.send(
        new UpdateCommand({
          TableName,
          Key: { id: uploadId },
          UpdateExpression: "SET #status = :completing",
          // A slow retry must not take a finished upload back a step.
          ConditionExpression: "attribute_exists(id) AND #status <> :complete",
          ExpressionAttributeNames: { "#status": "status" },
          ExpressionAttributeValues: { ":completing": "completing", ":complete": "complete" },
        }),
      );
    },

    async retire(record, replacedBy, at) {
      for (const Key of [bundleKey(record.id), manifestKey(record.id)]) {
        await s3.send(new PutObjectTaggingCommand({ Bucket, Key, Tagging: { TagSet: [REPLACED_TAG] } }));
      }
      await db.send(
        new UpdateCommand({
          TableName,
          Key: { id: record.id },
          UpdateExpression: "SET replacedBy = :by, replacedAt = :at, expiresAt = :gone",
          ConditionExpression: "attribute_exists(id)",
          ExpressionAttributeValues: {
            ":by": replacedBy,
            ":at": at.toISOString(),
            ":gone": expiry(at.getTime(), REPLACED_RECORD_TTL_MS),
          },
        }),
      );
    },

    async markComplete(record, at) {
      await s3.send(new DeleteObjectTaggingCommand({ Bucket, Key: manifestKey(record.id) }));
      await db.send(
        new TransactWriteCommand({
          TransactItems: [
            {
              Update: {
                TableName,
                Key: { id: record.id },
                UpdateExpression: "SET #status = :complete, completedAt = :at REMOVE expiresAt",
                ConditionExpression: "attribute_exists(id)",
                ExpressionAttributeNames: { "#status": "status" },
                ExpressionAttributeValues: { ":complete": "complete", ":at": at.toISOString() },
              },
            },
            // What the claim link looks up. It only exists once the upload is whole.
            { Put: { TableName, Item: { id: claimKey(record.claimTokenHash), uploadId: record.id } } },
          ],
        }),
      );
    },

    async saveVerification(uploadId, verification) {
      await db.send(
        new UpdateCommand({
          TableName,
          Key: { id: uploadId },
          UpdateExpression: "SET verification = :verification",
          ConditionExpression: "attribute_exists(id)",
          ExpressionAttributeValues: { ":verification": verification },
        }),
      );
    },

    partUrl(record, partNumber, sizeBytes) {
      return getSignedUrl(
        s3,
        new UploadPartCommand({
          Bucket,
          Key: bundleKey(record.id),
          UploadId: record.s3UploadId,
          PartNumber: partNumber,
          ContentLength: sizeBytes,
        }),
        // Signing the length makes S3 refuse anything longer or shorter than what was declared.
        { expiresIn: PART_URL_SECONDS, signableHeaders: new Set(["host", "content-length"]) },
      );
    },

    async listParts(record) {
      const parts: StoredPart[] = [];
      try {
        // The SDK's own paginator ignores IsTruncated here and never stops.
        let marker: string | undefined;
        do {
          const page = await s3.send(
            new ListPartsCommand({
              Bucket,
              Key: bundleKey(record.id),
              UploadId: record.s3UploadId,
              PartNumberMarker: marker,
            }),
          );
          for (const p of page.Parts ?? []) {
            parts.push({ partNumber: p.PartNumber!, etag: p.ETag!, sizeBytes: p.Size! });
          }
          marker = page.IsTruncated ? page.NextPartNumberMarker : undefined;
        } while (marker);
      } catch (err) {
        if (err instanceof NoSuchUpload || (err as Error).name === "NoSuchUpload") return null;
        throw err;
      }
      return parts;
    },

    async joinParts(record, parts) {
      await s3.send(
        new CompleteMultipartUploadCommand({
          Bucket,
          Key: bundleKey(record.id),
          UploadId: record.s3UploadId,
          MultipartUpload: { Parts: parts.map((p) => ({ PartNumber: p.partNumber, ETag: p.etag })) },
        }),
      );
    },
  };
}
