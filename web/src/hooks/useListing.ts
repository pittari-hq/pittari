import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, type Listing } from "../api";
import { useAuth } from "../context/AuthContext";
import {
  onboardingPath,
  pathFor,
  stageOf,
  type Stage,
  SIGN_IN,
  START_PATH,
} from "../lib/routes";

/**
 * Loads a listing for the page showing `stage`, and keeps people on a step they
 * can actually be on: signed out goes to sign in, a missing listing goes home,
 * an account that has not accepted the agreements goes to do that first, and
 * any other step goes to wherever the listing really is.
 */
export function useListing(id: string, stage: Stage) {
  const navigate = useNavigate();
  const { user, loading: authLoading } = useAuth();
  const [listing, setListing] = useState<Listing | null>(null);

  useEffect(() => {
    if (authLoading) return;
    if (!user) {
      navigate(START_PATH, { replace: true, state: SIGN_IN });
      return;
    }
    let active = true;
    api
      .getListing(id)
      .then((loaded) => {
        if (!active) return;
        const reached = stageOf(loaded);
        // Someone who ran the CLI before setting up still sees how it works and the agreements first.
        const first = reached === "repos" ? onboardingPath(user) : null;
        if (first) {
          navigate(first, { replace: true });
          return;
        }
        if (loaded.status === "unclaimed" || stage !== reached) {
          navigate(pathFor(loaded), { replace: true });
          return;
        }
        setListing(loaded);
      })
      .catch(() => {
        if (active) navigate("/", { replace: true });
      });
    return () => {
      active = false;
    };
  }, [id, stage, user, authLoading, navigate]);

  return [listing, setListing] as const;
}
