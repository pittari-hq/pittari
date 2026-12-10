import type {
  Bounty,
  DeletionReceipt,
  GitHubInstallResult,
  Listing,
  SurrenderApi,
  PolicyAcceptance,
  QuoteRequest,
  User,
} from "./types";

const TOKEN_STORAGE_KEY = "surrender_aws_access_token";

export class AwsHttpBackend implements SurrenderApi {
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

  async register(input: {
    name: string;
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
    this.setToken(null);
  }

  async getGoogleSignInUrl(): Promise<{ url: string }> {
    return this.request<{ url: string }>("/v1/auth/google/url", {
      method: "POST",
    });
  }

  async completeGoogleSignIn(result: {
    code: string;
    state: string | null;
  }): Promise<User> {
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

  async getClaimListing(claimToken: string): Promise<Listing> {
    return this.request<Listing>(`/v1/claim/${encodeURIComponent(claimToken)}`);
  }

  async attachClaimToCurrentUser(claimToken: string): Promise<Listing> {
    return this.request<Listing>(
      `/v1/claim/${encodeURIComponent(claimToken)}/attach`,
      {
        method: "POST",
      },
    );
  }

  async getListing(listingId: string): Promise<Listing> {
    return this.request<Listing>(
      `/v1/listings/${encodeURIComponent(listingId)}`,
    );
  }

  async listMyListings(): Promise<Listing[]> {
    return this.request<Listing[]>("/v1/listings");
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

  async getGitHubInstallUrl(listingId: string): Promise<{ url: string }> {
    return this.request<{ url: string }>(
      `/v1/listings/${encodeURIComponent(listingId)}/github/install-url`,
      { method: "POST" },
    );
  }

  async completeGitHubInstall(result: GitHubInstallResult): Promise<Listing> {
    return this.request<Listing>("/v1/github/installations", {
      method: "POST",
      body: JSON.stringify(result),
    });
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

  async setTaskListed(
    listingId: string,
    taskId: string,
    listed: boolean,
  ): Promise<Listing> {
    return this.request<Listing>(
      `/v1/listings/${encodeURIComponent(listingId)}/tasks/${encodeURIComponent(taskId)}`,
      {
        method: "PATCH",
        body: JSON.stringify({ listed }),
      },
    );
  }

  async deleteProject(projectId: string): Promise<DeletionReceipt> {
    return this.request<DeletionReceipt>(
      `/v1/projects/${encodeURIComponent(projectId)}`,
      { method: "DELETE" },
    );
  }

  async deleteAccount(): Promise<DeletionReceipt> {
    const receipt = await this.request<DeletionReceipt>("/v1/account", {
      method: "DELETE",
    });
    this.setToken(null);
    return receipt;
  }

  async listBounties(): Promise<Bounty[]> {
    return this.request<Bounty[]>("/v1/bounties");
  }

  async getBounty(bountyId: string): Promise<Bounty> {
    return this.request<Bounty>(`/v1/bounties/${encodeURIComponent(bountyId)}`);
  }

  async submitBountyTask(bountyId: string, taskId: string): Promise<Bounty> {
    return this.request<Bounty>(
      `/v1/bounties/${encodeURIComponent(bountyId)}/submission`,
      { method: "PUT", body: JSON.stringify({ taskId }) },
    );
  }

  async withdrawBountySubmission(bountyId: string): Promise<Bounty> {
    return this.request<Bounty>(
      `/v1/bounties/${encodeURIComponent(bountyId)}/submission`,
      { method: "DELETE" },
    );
  }
}
