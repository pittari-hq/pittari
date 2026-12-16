/** S3 and the upload records in memory. The records are the ones the account API claims. */
import type { Storage, StoredPart, UploadRecord } from "../src/uploads.ts";

export function uploadMemory(records: Map<string, UploadRecord>) {
  const parts = new Map<string, StoredPart[]>();
  const retired: string[] = [];
  const storage: Storage = {
    reserve: async () => true,
    startBundle: async () => "s3-upload",
    saveManifest: async () => {},
    createRecord: async (r) => void records.set(r.id, r),
    getRecord: async (id) => records.get(id) ?? null,
    markJoining: async (id) => void records.set(id, { ...records.get(id)!, status: "completing" }),
    markComplete: async ({ id }, at) =>
      void records.set(id, { ...records.get(id)!, status: "complete", completedAt: at.toISOString() }),
    partUrl: async (r, n) => `https://s3.test/${r.id}/${n}`,
    listParts: async (r) => parts.get(r.id) ?? [],
    joinParts: async () => {},
    async retire(r, replacedBy, at) {
      retired.push(r.id);
      records.set(r.id, { ...records.get(r.id)!, replacedBy, replacedAt: at.toISOString() });
    },
    saveVerification: async (id, verification) => void records.set(id, { ...records.get(id)!, verification }),
  };
  return { storage, parts, retired };
}
