import { servedCard } from "./taskCard";
import type {
  AdminQueue,
  AdminSale,
  Bounty,
  BuyerRequest,
  CardClaim,
  CardRequestInput,
  DeletionReceipt,
  MyCard,
  PolicyAcceptance,
  PublicCard,
  PublicProfile,
  QuoteRequest,
  PittariApi,
  SellerRequest,
  TaskCard,
  User,
} from "./types";

const TOKEN_STORAGE_KEY = "pittari_aws_access_token";
/** The Google sign-in this tab started. One started anywhere else is refused when it comes back. */
const GOOGLE_STATE_KEY = "pittari_google_state";

/** A refusal from the server, with its status so a caller can tell an expired link from a failure. */
class HttpError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export class AwsHttpBackend implements PittariApi {
  private baseUrl: string;

  constructor(baseUrl: string) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
  }

  private getToken(): string | null {
    return localStorage.getItem(TOKEN_STORAGE_KEY);
  }

  private setToken(token: string | null): void {
    if (token) localStorage.setItem(TOKEN_STORAGE_KEY, token);
    else localStorage.removeItem(TOKEN_STORAGE_KEY);
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers: Record<string, string> = {
      Accept: "application/json",
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...(init.headers as Record<string, string> | undefined),
    };
    const token = this.getToken();
    if (token) headers.Authorization = `Bearer ${token}`;

    const res = await fetch(`${this.baseUrl}${path}`, { ...init, headers });
    if (!res.ok) {
      let msg = `Request failed (${res.status})`;
      try {
        const err = (await res.json()) as { error?: string; message?: string };
        msg = err.error || err.message || msg;
      } catch {
        // ignore JSON parse error
      }
      throw new HttpError(msg, res.status);
    }
    // Some calls answer with no body at all.
    const text = await res.text();
    return (text ? JSON.parse(text) : undefined) as T;
  }

  async getCurrentUser(): Promise<User | null> {
    if (!this.getToken()) return null;
    try {
      return await this.request<User>("/v1/auth/me");
    } catch {
      return null;
    }
  }

  async checkUsername(username: string): Promise<{ available: boolean }> {
    return this.request<{ available: boolean }>(
      `/v1/usernames/${encodeURIComponent(username)}`,
    );
  }

  async setUsername(username: string): Promise<User> {
    return this.request<User>("/v1/account/username", {
      method: "POST",
      body: JSON.stringify({ username }),
    });
  }

  async register(input: {
    username: string;
    email: string;
    password: string;
  }): Promise<User> {
    const data = await this.request<{ user: User; accessToken: string }>(
      "/v1/auth/register",
      {
        method: "POST",
        body: JSON.stringify(input),
      },
    );
    this.setToken(data.accessToken);
    return data.user;
  }

  async login(input: { email: string; password: string }): Promise<User> {
    const data = await this.request<{ user: User; accessToken: string }>(
      "/v1/auth/login",
      {
        method: "POST",
        body: JSON.stringify(input),
      },
    );
    this.setToken(data.accessToken);
    return data.user;
  }

  async logout(): Promise<void> {
    // Signs out on the server too. Offline, this browser still forgets the session.
    await this.request("/v1/auth/logout", { method: "POST" }).catch(() => {});
    this.setToken(null);
  }

  async getGoogleSignInUrl(): Promise<{ url: string }> {
    const { url } = await this.request<{ url: string }>("/v1/auth/google/url", {
      method: "POST",
    });
    sessionStorage.setItem(
      GOOGLE_STATE_KEY,
      new URL(url).searchParams.get("state") ?? "",
    );
    return { url };
  }

  async completeGoogleSignIn(result: {
    code: string;
    state: string | null;
  }): Promise<User> {
    const started = sessionStorage.getItem(GOOGLE_STATE_KEY);
    sessionStorage.removeItem(GOOGLE_STATE_KEY);
    // Otherwise a link could quietly sign someone in to another person's account.
    if (!started || started !== result.state)
      throw new Error("This sign-in started somewhere else.");
    const data = await this.request<{ user: User; accessToken: string }>(
      "/v1/auth/google",
      {
        method: "POST",
        body: JSON.stringify(result),
      },
    );
    this.setToken(data.accessToken);
    return data.user;
  }

  async getCardClaim(claimToken: string): Promise<CardClaim | null> {
    try {
      const claim = await this.request<CardClaim & { claimed?: boolean }>(
        `/v1/card-claims/${encodeURIComponent(claimToken)}`,
      );
      // A server from before links expired still answers for a used link, and marks it claimed.
      return claim.claimed ? null : { cards: claim.cards };
    } catch (err) {
      // Used, older than 7 days, or never made: the server words all three as expired.
      if (
        err instanceof HttpError &&
        (err.status === 404 || err.status === 410)
      )
        return null;
      throw err;
    }
  }

  async attachCardClaim(claimToken: string): Promise<TaskCard[]> {
    const { cards } = await this.request<{ cards: TaskCard[] }>(
      `/v1/card-claims/${encodeURIComponent(claimToken)}/attach`,
      { method: "POST" },
    );
    return cards;
  }

  /** The answer, or null when the server says there is nothing at this address. */
  private async found<T>(path: string, init?: RequestInit): Promise<T | null> {
    try {
      return await this.request<T>(path, init);
    } catch (err) {
      if (err instanceof HttpError && err.status === 404) return null;
      throw err;
    }
  }

  async listMyCards(): Promise<MyCard[]> {
    return (await this.request<MyCard[]>("/v1/cards")).map(servedCard);
  }

  async deleteCard(cardId: string): Promise<void> {
    await this.request(`/v1/cards/${encodeURIComponent(cardId)}`, {
      method: "DELETE",
    });
  }

  async listCardRequests(cardId: string): Promise<SellerRequest[]> {
    return this.request<SellerRequest[]>(
      `/v1/cards/${encodeURIComponent(cardId)}/requests`,
    );
  }

  async acceptRequest(requestId: string): Promise<SellerRequest> {
    return this.request<SellerRequest>(
      `/v1/requests/${encodeURIComponent(requestId)}/accept`,
      { method: "POST" },
    );
  }

  async declineRequest(requestId: string): Promise<SellerRequest> {
    return this.request<SellerRequest>(
      `/v1/requests/${encodeURIComponent(requestId)}/decline`,
      { method: "POST" },
    );
  }

  async getPublicCard(cardId: string): Promise<PublicCard> {
    const found = await this.request<PublicCard>(
      `/v1/public/cards/${encodeURIComponent(cardId)}`,
    );
    return { ...found, card: servedCard(found.card) };
  }

  async getPublicProfile(profileId: string): Promise<PublicProfile> {
    const profile = await this.request<PublicProfile>(
      `/v1/public/profiles/${encodeURIComponent(profileId)}`,
    );
    return { ...profile, cards: profile.cards.map(servedCard) };
  }

  async getBuyerRequest(token: string): Promise<BuyerRequest | null> {
    return this.found<BuyerRequest>(
      `/v1/public/requests/${encodeURIComponent(token)}`,
    );
  }

  async confirmBuyerRequest(token: string): Promise<BuyerRequest | null> {
    return this.found<BuyerRequest>(
      `/v1/public/requests/${encodeURIComponent(token)}/confirm`,
      { method: "POST" },
    );
  }

  async startCheckout(token: string): Promise<{ url: string }> {
    return this.request<{ url: string }>(
      `/v1/public/requests/${encodeURIComponent(token)}/checkout`,
      { method: "POST" },
    );
  }

  async confirmEmail(token: string): Promise<void> {
    await this.request("/v1/auth/confirm-email", {
      method: "POST",
      body: JSON.stringify({ token }),
    });
  }

  async approveCliSignIn(code: string): Promise<{ name: string } | null> {
    try {
      return await this.request<{ name: string }>(
        `/v1/cli/sign-ins/${encodeURIComponent(code)}/approve`,
        { method: "POST" },
      );
    } catch (err) {
      // Never made or older than 10 minutes (404), or used with another account (409).
      if (
        err instanceof HttpError &&
        (err.status === 404 || err.status === 409)
      )
        return null;
      throw err;
    }
  }

  async sendEmailConfirmation(): Promise<User> {
    return this.request<User>("/v1/account/email-confirmation", {
      method: "POST",
    });
  }

  async requestDataDeletion(): Promise<User> {
    return this.request<User>("/v1/account/deletion-requests", {
      method: "POST",
    });
  }

  async sendCardRequest(
    cardId: string,
    input: CardRequestInput,
  ): Promise<void> {
    await this.request(
      `/v1/public/cards/${encodeURIComponent(cardId)}/requests`,
      { method: "POST", body: JSON.stringify(input) },
    );
  }

  async completeTutorial(): Promise<User> {
    return this.request<User>("/v1/account/tutorial/complete", {
      method: "POST",
    });
  }

  async acceptPolicies(
    input: Omit<PolicyAcceptance, "acceptedAt">,
  ): Promise<User> {
    return this.request<User>("/v1/account/policies/accept", {
      method: "POST",
      body: JSON.stringify(input),
    });
  }

  async requestQuote(input: QuoteRequest): Promise<User> {
    return this.request<User>("/v1/account/quote-request", {
      method: "POST",
      body: JSON.stringify(input),
    });
  }

  async deleteAccount(): Promise<DeletionReceipt> {
    const receipt = await this.request<DeletionReceipt>("/v1/account", {
      method: "DELETE",
    });
    this.setToken(null);
    return receipt;
  }

  // The server has no bounty endpoints yet: bounties work on the mock backend only.
  async listBounties(): Promise<Bounty[]> {
    return this.request<Bounty[]>("/v1/bounties");
  }

  async getBounty(bountyId: string): Promise<Bounty> {
    return this.request<Bounty>(`/v1/bounties/${encodeURIComponent(bountyId)}`);
  }

  async submitBountyCard(bountyId: string, cardId: string): Promise<Bounty> {
    return this.request<Bounty>(
      `/v1/bounties/${encodeURIComponent(bountyId)}/submission`,
      { method: "PUT", body: JSON.stringify({ cardId }) },
    );
  }

  async withdrawBountySubmission(bountyId: string): Promise<Bounty> {
    return this.request<Bounty>(
      `/v1/bounties/${encodeURIComponent(bountyId)}/submission`,
      { method: "DELETE" },
    );
  }

  async getAdminQueue(): Promise<AdminQueue | null> {
    return this.found<AdminQueue>("/v1/admin/queue");
  }

  async markSaleDelivered(requestId: string): Promise<AdminSale> {
    return this.request<AdminSale>(
      `/v1/admin/requests/${encodeURIComponent(requestId)}/delivered`,
      { method: "POST" },
    );
  }

  async markSalePaidOut(requestId: string): Promise<AdminSale> {
    return this.request<AdminSale>(
      `/v1/admin/requests/${encodeURIComponent(requestId)}/paid-out`,
      { method: "POST" },
    );
  }

  async finishDataDeletion(userId: string): Promise<void> {
    await this.request(
      `/v1/admin/deletions/${encodeURIComponent(userId)}/done`,
      { method: "POST" },
    );
  }
}
