import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from "react";
import { api, type User } from "../api";

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  refreshUser: () => Promise<void>;
  register: (input: {
    username: string;
    email: string;
    password: string;
  }) => Promise<User>;
  login: (input: { email: string; password: string }) => Promise<User>;
  /** Leaves for Google. `returnTo` is the page to land on once signed in. */
  signInWithGoogle: (returnTo: string) => Promise<void>;
  /** Called on the way back from Google. Returns the page to land on. */
  completeGoogleSignIn: (result: {
    code: string;
    state: string | null;
  }) => Promise<string>;
  logout: () => Promise<void>;
}

const RETURN_TO_KEY = "pittari_after_sign_in";

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  const refreshUser = useCallback(async () => {
    try {
      const u = await api.getCurrentUser();
      setUser(u);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshUser();
  }, [refreshUser]);

  const register = useCallback(
    async (input: { username: string; email: string; password: string }) => {
      const u = await api.register(input);
      setUser(u);
      return u;
    },
    [],
  );

  const login = useCallback(
    async (input: { email: string; password: string }) => {
      const u = await api.login(input);
      setUser(u);
      return u;
    },
    [],
  );

  const signInWithGoogle = useCallback(async (returnTo: string) => {
    const { url } = await api.getGoogleSignInUrl();
    sessionStorage.setItem(RETURN_TO_KEY, returnTo);
    window.location.assign(url);
  }, []);

  const completeGoogleSignIn = useCallback(
    async (result: { code: string; state: string | null }) => {
      setUser(await api.completeGoogleSignIn(result));
      const returnTo = sessionStorage.getItem(RETURN_TO_KEY);
      sessionStorage.removeItem(RETURN_TO_KEY);
      // Only ever a page of this app: a path, never another site.
      return returnTo && /^\/(?!\/)/.test(returnTo) ? returnTo : "/";
    },
    [],
  );

  const logout = useCallback(async () => {
    await api.logout();
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        refreshUser,
        register,
        login,
        signInWithGoogle,
        completeGoogleSignIn,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
