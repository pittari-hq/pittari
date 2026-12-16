import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { api } from "../api";
import { MockBackend } from "../api/mockBackend";
import { AppRoutes } from "../App";
import { cliPath } from "../lib/routes";

const PASSWORD = "correct-horse-battery";
/** A link as `pittari upload` prints it, made up. */
const CODE = "cli_Zk3vQ9made-up_code1234";

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

const signedIn = () =>
  screen.findByRole("heading", { name: "Uploads allowed" });

/** The question asked once someone is signed in. Nothing is approved until they press Allow. */
async function allow() {
  expect(
    await screen.findByRole("heading", {
      name: "Allow uploads from your terminal?",
    }),
  ).toBeInTheDocument();
  expect(
    screen.getByText("Code in your terminal: ZK3-VQ9"),
  ).toBeInTheDocument();
  expect(api.approveCliSignIn).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Allow" }));
}

describe("signing in from the CLI", () => {
  const backend = new MockBackend();

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    // Still the demo's own answer, unless a test gives another. Watched to see when it is asked.
    vi.spyOn(api, "approveCliSignIn");
  });
  afterEach(() => vi.restoreAllMocks());

  it("asks someone who is signed out to sign in, and approves nothing yet", async () => {
    renderAt(cliPath(CODE));
    expect(
      await screen.findByRole("heading", { name: "Sign in to upload" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Continue with Google" }),
    ).toBeInTheDocument();
    // One heading and the form: nothing that explains the page.
    expect(screen.getAllByRole("heading")).toHaveLength(1);
    expect(screen.queryByText("Go back to your terminal.")).toBeNull();
    expect(api.approveCliSignIn).not.toHaveBeenCalled();
  });

  it("approves once they sign in and press Allow", async () => {
    await backend.register({
      username: "sam-rivera",
      email: "sam@example.com",
      password: PASSWORD,
    });
    await backend.logout();

    renderAt(cliPath(CODE));
    await screen.findByRole("heading", { name: "Sign in to upload" });
    type("Email", "sam@example.com");
    type("Password", PASSWORD);
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await allow();

    expect(await signedIn()).toBeInTheDocument();
    expect(screen.getByText("Go back to your terminal.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Email")).toBeNull();
    // The heading and its one line are all there is: nothing more to press.
    expect(
      screen.queryByRole("button", { name: /allow|approve|continue|sign in/i }),
    ).toBeNull();
    expect(api.approveCliSignIn).toHaveBeenCalledTimes(1);
    expect(api.approveCliSignIn).toHaveBeenCalledWith(CODE);
  });

  it("refuses a wrong password in the form, and approves nothing", async () => {
    await backend.register({
      username: "sam-rivera",
      email: "sam@example.com",
      password: PASSWORD,
    });
    await backend.logout();

    renderAt(cliPath(CODE));
    await screen.findByRole("heading", { name: "Sign in to upload" });
    type("Email", "sam@example.com");
    type("Password", "not-the-password");
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Check your email and password, then try again.",
    );
    expect(
      screen.getByRole("heading", { name: "Sign in to upload" }),
    ).toBeInTheDocument();
    expect(api.approveCliSignIn).not.toHaveBeenCalled();
  });

  it("lets a new account allow it the moment it is made, before any of its first steps", async () => {
    renderAt(cliPath(CODE));
    await screen.findByRole("heading", { name: "Sign in to upload" });
    fireEvent.click(
      screen.getByRole("button", { name: "New to Pittari? Create an account" }),
    );
    type("Username", "dev-patel");
    type("Email", "dev@example.com");
    type("Password", PASSWORD);
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    await allow();

    expect(await signedIn()).toBeInTheDocument();
    expect(api.approveCliSignIn).toHaveBeenCalledTimes(1);
    // It stays here: how it works and the agreements wait until they open the site.
    const user = (await backend.getCurrentUser())!;
    expect(user.username).toBe("dev-patel");
    expect(user.tutorialCompletedAt).toBeNull();
    expect(
      screen.queryByRole("heading", { name: "How Pittari works" }),
    ).toBeNull();
  });

  it("asks on the way back from Google, for an account with no username yet", async () => {
    // What "Continue with Google" on the page leaves behind before it goes to Google.
    sessionStorage.setItem("pittari_after_sign_in", cliPath(CODE));
    renderAt("/auth/google/callback?code=demo");
    await allow();

    expect(await signedIn()).toBeInTheDocument();
    expect(api.approveCliSignIn).toHaveBeenCalledTimes(1);
    expect(api.approveCliSignIn).toHaveBeenCalledWith(CODE);
    expect((await backend.getCurrentUser())!.username).toBeNull();
  });

  it("approves nothing on load for someone who is already signed in, and once when they press Allow", async () => {
    await backend.register({
      username: "sam-rivera",
      email: "sam@example.com",
      password: PASSWORD,
    });

    renderAt(cliPath(CODE));
    await allow();
    expect(await signedIn()).toBeInTheDocument();
    expect(screen.getByText("Go back to your terminal.")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Sign in to upload" }),
    ).toBeNull();
    await waitFor(() => expect(api.approveCliSignIn).toHaveBeenCalledTimes(1));
  });

  it("says a link that can't be one doesn't work, without asking anyone to sign in", async () => {
    renderAt("/cli/clm_an_old_upload_link");
    expect(
      await screen.findByRole("heading", { name: "This link doesn't work" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Run this again to get a new link."),
    ).toBeInTheDocument();
    expect(screen.getByText("pittari upload")).toBeInTheDocument();
    expect(screen.queryByLabelText("Email")).toBeNull();
    expect(api.approveCliSignIn).not.toHaveBeenCalled();
  });

  it("says a link the server refuses doesn't work, and how to get a new one", async () => {
    await backend.register({
      username: "sam-rivera",
      email: "sam@example.com",
      password: PASSWORD,
    });
    // Expired, never made, or used with another account: the server answers 404 or 409.
    vi.mocked(api.approveCliSignIn).mockResolvedValue(null);

    renderAt(cliPath(CODE));
    fireEvent.click(await screen.findByRole("button", { name: "Allow" }));
    expect(
      await screen.findByRole("heading", { name: "This link doesn't work" }),
    ).toBeInTheDocument();
    expect(screen.getByText("pittari upload")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Uploads allowed" }),
    ).toBeNull();
  });

  it("offers another try when the server can't be reached", async () => {
    await backend.register({
      username: "sam-rivera",
      email: "sam@example.com",
      password: PASSWORD,
    });
    vi.mocked(api.approveCliSignIn).mockRejectedValueOnce(
      new Error("Something went wrong. Try again."),
    );

    renderAt(cliPath(CODE));
    fireEvent.click(await screen.findByRole("button", { name: "Allow" }));
    expect(
      await screen.findByRole("heading", { name: "Couldn't allow uploads" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Something went wrong. Try again."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await signedIn()).toBeInTheDocument();
    expect(api.approveCliSignIn).toHaveBeenCalledTimes(2);
  });
});

describe("the demo's stand-in for approving a CLI sign-in", () => {
  beforeEach(() => localStorage.clear());

  it("needs someone signed in, and takes only a link that could be one", async () => {
    const backend = new MockBackend();
    await expect(backend.approveCliSignIn(CODE)).rejects.toThrow(
      "Sign in first.",
    );
    await backend.register({
      username: "sam-rivera",
      email: "sam@example.com",
      password: PASSWORD,
    });
    expect(await backend.approveCliSignIn(CODE)).toEqual({
      name: "sam-rivera",
    });
    expect(await backend.approveCliSignIn("cli_x")).toBeNull();
    expect(await backend.approveCliSignIn("ccl_made_up_claim")).toBeNull();
  });
});
