/** The account side of the DynamoDB table, in memory, for the tests of every API that needs someone signed in. */
import type { AccountStorage, Session, UserRecord } from "../src/accounts.ts";
import type { GoogleTrip } from "../src/google.ts";
import type { UploadRecord } from "../src/uploads.ts";

export function memory() {
  const users = new Map<string, UserRecord>();
  const sessions = new Map<string, Session>();
  const trips = new Map<string, GoogleTrip & { expiresAt: Date }>();
  const uploads = new Map<string, UploadRecord>();
  const tries = new Map<string, number>();
  const confirmations = new Map<string, { userId: string; expiresAt: Date }>();
  const queues = new Map<string, Set<string>>();
  const find = (match: (u: UserRecord) => boolean) => [...users.values()].find(match) ?? null;
  const change = (id: string, over: Partial<UserRecord>) => {
    const next = { ...users.get(id)!, ...over };
    users.set(id, next);
    return next;
  };
  const storage: AccountStorage = {
    async allow(key, limit, now) {
      const id = `${Math.floor(now.getTime() / limit.windowMs)} ${key}`;
      tries.set(id, (tries.get(id) ?? 0) + 1);
      return tries.get(id)! <= limit.tries;
    },
    async createUser(user) {
      if (user.username && find((u) => u.username === user.username)) return "username-taken";
      if (find((u) => u.email === user.email || (!!user.googleSub && u.googleSub === user.googleSub))) {
        return "account-exists";
      }
      users.set(user.id, user);
      return "created";
    },
    findByUsername: async (username) => find((u) => u.username === username),
    async setUsername(id, username) {
      if (users.get(id)!.username || find((u) => u.username === username)) return null;
      return change(id, { username });
    },
    getUser: async (id) => users.get(id) ?? null,
    findByEmail: async (email) => find((u) => u.email === email),
    findByGoogle: async (sub) => find((u) => u.googleSub === sub),
    findByProfile: async (profileId) => find((u) => u.profileId === profileId),
    addProfile: async (id, profileId) => change(id, { profileId: users.get(id)!.profileId ?? profileId }),
    switchToGoogle: async (u, sub) =>
      change(u.id, { googleSub: sub, passwordHash: undefined, sessionVersion: u.sessionVersion + 1 }),
    completeTutorial: async (id, at) =>
      change(id, { tutorialCompletedAt: users.get(id)!.tutorialCompletedAt ?? at.toISOString() }),
    acceptPolicies: async (id, policiesAccepted) => change(id, { policiesAccepted }),
    saveSession: async (key, session) => void sessions.set(key, session),
    getSession: async (key) => sessions.get(key) ?? null,
    async endSession(key, now) {
      const session = sessions.get(key);
      if (session) sessions.set(key, { ...session, expiresAt: now });
    },
    saveGoogleTrip: async (key, trip, expiresAt) => void trips.set(key, { ...trip, expiresAt }),
    async takeGoogleTrip(key, now) {
      const trip = trips.get(key);
      trips.delete(key);
      return trip && trip.expiresAt > now ? trip : null;
    },
    findClaim: async (key) => [...uploads.values()].find((u) => u.claimTokenHash === key) ?? null,
    getUploads: async (ids) => ids.flatMap((id) => uploads.get(id) ?? []),
    async claim(uploadId, userId) {
      const upload = uploads.get(uploadId)!;
      if (upload.ownerId && upload.ownerId !== userId) return false;
      uploads.set(uploadId, { ...upload, ownerId: userId });
      change(userId, { uploads: new Set([...(users.get(userId)!.uploads ?? []), uploadId]) });
      return true;
    },
    saveEmailConfirmation: async (key, userId, expiresAt) => void confirmations.set(key, { userId, expiresAt }),
    async takeEmailConfirmation(key, now) {
      const link = confirmations.get(key);
      confirmations.delete(key);
      return link && link.expiresAt > now ? link.userId : null;
    },
    confirmEmail: async (id, at) =>
      change(id, { emailConfirmedAt: users.get(id)!.emailConfirmedAt ?? at.toISOString() }),
    async requestDeletion(id, at) {
      const user = users.get(id)!;
      if (user.deletionRequestedAt && !user.deletionDoneAt) return user;
      return change(id, { deletionRequestedAt: at.toISOString(), deletionDoneAt: undefined });
    },
    finishDeletion: async (id, at) => change(id, { deletionDoneAt: at.toISOString(), uploads: undefined }),
    deleteUser: async (user) => void users.delete(user.id),
    queueAdd: async (queue, id) => void queues.set(queue, new Set([...(queues.get(queue) ?? []), id])),
    queueRemove: async (queue, id) => void queues.get(queue)?.delete(id),
    queueList: async (queue) => [...(queues.get(queue) ?? [])].sort(),
  };
  return { storage, users, sessions, uploads, queues };
}
