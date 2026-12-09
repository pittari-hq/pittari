import type {
  BuyerInquiry,
  Listing,
  PittariApi,
  PolicyAcceptance,
  PublicBuyerListing,
  RepoAccessMethod,
  User,
} from "./types";

const TOKEN_STORAGE_KEY = "pittari_aws_access_token";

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
      throw new Error(msg);
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  }

  async getCurrentUser(): Promise<User | null> {
    if (!this.getToken()) return null;
    try {
      return await this.request<User>("/v1/auth/me");
    } catch {
      return null;
    }
  }

  async register(input: { name: string; email: string; password: string }): Promise<User> {
    const data = await this.request<{ user: User; accessToken: string }>("/v1/auth/register", {
      method: "POST",
      body: JSON.stringify(input),
    });
    this.setToken(data.accessToken);
    return data.user;
  }

  async login(input: { email: string; password: string }): Promise<User> {
    const data = await this.request<{ user: User; accessToken: string }>("/v1/auth/login", {
      method: "POST",
      body: JSON.stringify(input),
    });
    this.setToken(data.accessToken);
    return data.user;
  }

  async logout(): Promise<void> {
    this.setToken(null);
  }

  async getClaimListing(claimToken: string): Promise<Listing> {
    return this.request<Listing>(`/v1/claim/${encodeURIComponent(claimToken)}`);
  }

  async attachClaimToCurrentUser(claimToken: string): Promise<Listing> {
    return this.request<Listing>(`/v1/claim/${encodeURIComponent(claimToken)}/attach`, {
      method: "POST",
    });
  }

  async getListing(listingId: string): Promise<Listing> {
    return this.request<Listing>(`/v1/listings/${encodeURIComponent(listingId)}`);
  }

  async listMyListings(): Promise<Listing[]> {
    return this.request<Listing[]>("/v1/listings");
  }

  async acceptPolicies(
    listingId: string,
    input: Omit<PolicyAcceptance, "acceptedAt">,
  ): Promise<Listing> {
    return this.request<Listing>(`/v1/listings/${encodeURIComponent(listingId)}/policies/accept`, {
      method: "POST",
      body: JSON.stringify(input),
    });
  }

  async completeTutorial(listingId: string): Promise<Listing> {
    return this.request<Listing>(
      `/v1/listings/${encodeURIComponent(listingId)}/tutorial/complete`,
      { method: "POST" },
    );
  }

  async grantRepoAccess(
    listingId: string,
    repoFingerprint: string,
    method: RepoAccessMethod,
  ): Promise<Listing> {
    return this.request<Listing>(
      `/v1/listings/${encodeURIComponent(listingId)}/repos/${encodeURIComponent(repoFingerprint)}/grant`,
      { method: "POST", body: JSON.stringify({ method }) },
    );
  }

  async completeCliRepoPush(listingId: string, repoFingerprint: string): Promise<Listing> {
    return this.request<Listing>(
      `/v1/listings/${encodeURIComponent(listingId)}/repos/${encodeURIComponent(repoFingerprint)}/bundle-complete`,
      { method: "POST", body: JSON.stringify({}) },
    );
  }

  async excludeRepo(listingId: string, repoFingerprint: string): Promise<Listing> {
    return this.request<Listing>(
      `/v1/listings/${encodeURIComponent(listingId)}/repos/${encodeURIComponent(repoFingerprint)}/revoke`,
      { method: "POST" },
    );
  }

  async revokeRepoAccess(listingId: string, repoFingerprint: string): Promise<Listing> {
    return this.excludeRepo(listingId, repoFingerprint);
  }

  async startProcessing(listingId: string): Promise<Listing> {
    return this.request<Listing>(
      `/v1/listings/${encodeURIComponent(listingId)}/start-processing`,
      { method: "POST" },
    );
  }

  async simulateProcessingComplete(listingId: string): Promise<Listing> {
    return this.getListing(listingId);
  }

  async setBuyerLinkPermission(listingId: string, allow: boolean): Promise<Listing> {
    return this.request<Listing>(`/v1/listings/${encodeURIComponent(listingId)}/sharing`, {
      method: "PATCH",
      body: JSON.stringify({ allowBuyerLink: allow }),
    });
  }

  async deleteListingPermanently(
    listingId: string,
  ): Promise<{ deletedAt: string; receiptId: string }> {
    return this.request<{ deletedAt: string; receiptId: string }>(
      `/v1/listings/${encodeURIComponent(listingId)}`,
      { method: "DELETE" },
    );
  }

  async getPublicBuyerListing(buyerSlug: string): Promise<PublicBuyerListing | null> {
    try {
      return await this.request<PublicBuyerListing>(`/v1/buyer/${encodeURIComponent(buyerSlug)}`);
    } catch {
      return null;
    }
  }

  async submitBuyerInquiry(
    buyerSlug: string,
    input: { organization: string; contactEmail: string; offerNote: string },
  ): Promise<BuyerInquiry> {
    return this.request<BuyerInquiry>(`/v1/buyer/${encodeURIComponent(buyerSlug)}/inquiries`, {
      method: "POST",
      body: JSON.stringify(input),
    });
  }
}
