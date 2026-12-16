import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, type PublicProfile } from "../api";
import { CardList } from "../components/CardList";
import { AppShell } from "../components/Shell";
import { Loading } from "../components/ui";

/** A person's username and task definitions, for anyone with the link. */
export function ProfilePage() {
  const { profileId = "" } = useParams();
  const [profile, setProfile] = useState<PublicProfile | null | undefined>(
    undefined,
  );

  useEffect(() => {
    let active = true;
    setProfile(undefined);
    api
      .getPublicProfile(profileId)
      .then((loaded) => active && setProfile(loaded))
      .catch(() => active && setProfile(null));
    return () => {
      active = false;
    };
  }, [profileId]);

  if (profile === undefined) {
    return (
      <AppShell>
        <Loading />
      </AppShell>
    );
  }

  return (
    <AppShell>
      {profile ? (
        <>
          <h1 className="font-display text-[28px] font-semibold tracking-[-0.01em]">
            {profile.username}
          </h1>
          <div className="mt-8">
            {profile.cards.length > 0 ? (
              <CardList cards={profile.cards} linked />
            ) : (
              <p className="rounded-xl border border-dashed border-line px-4 py-6 text-center text-sm text-dim">
                No task definitions yet
              </p>
            )}
          </div>
        </>
      ) : (
        <h1 className="pt-16 text-center font-display text-[26px] font-semibold">
          Profile not found
        </h1>
      )}
    </AppShell>
  );
}
