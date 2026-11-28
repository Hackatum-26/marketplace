import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, setAccessToken } from "./api";
import { t } from "./i18n";
import type { Me } from "./types";

interface ClientConfig {
  supabase_url: string;
  supabase_publishable_key: string;
}

/** What a new org tells us at sign-up. The database turns it into the
 * org, its membership and the token claims (migration 0004). */
export interface SignUpProfile {
  role: "dealer" | "charity";
  orgName: string;
  countryCode: string;
}

interface Session {
  ready: boolean;
  me: Me | null;
  /** Sign-in is only possible when the server reports a Supabase project. */
  canSignIn: boolean;
  signIn(email: string, password: string): Promise<void>;
  signUp(email: string, password: string, profile: SignUpProfile): Promise<void>;
  continueAsDemo(): Promise<void>;
  signOut(): Promise<void>;
}

const SessionContext = createContext<Session | null>(null);

// Remembers "continue as demo charity" across reloads in this tab only.
const DEMO_KEY = "doel.demo";

export function SessionProvider({ children }: { children: ReactNode }) {
  const [supabase, setSupabase] = useState<SupabaseClient | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [ready, setReady] = useState(false);

  const loadMe = useCallback(async (token: string | null) => {
    setAccessToken(token);
    setMe(await api<Me>("/v1/me"));
  }, []);

  useEffect(() => {
    let unsubscribe = () => {};
    (async () => {
      try {
        let signedIn = false;
        const config = await api<ClientConfig>("/v1/config");
        if (config.supabase_url && config.supabase_publishable_key) {
          const client = createClient(config.supabase_url, config.supabase_publishable_key);
          setSupabase(client);
          const { data } = await client.auth.getSession();
          if (data.session) {
            await loadMe(data.session.access_token);
            signedIn = true;
          }
          // Keeps the API token current as Supabase refreshes it.
          const sub = client.auth.onAuthStateChange((_event, session) => {
            setAccessToken(session?.access_token ?? null);
          });
          unsubscribe = () => sub.data.subscription.unsubscribe();
        }
        // A real session always wins over the demo flag.
        if (!signedIn && sessionStorage.getItem(DEMO_KEY)) {
          await loadMe(null);
        }
      } catch {
        setMe(null);
      } finally {
        setReady(true);
      }
    })();
    return () => unsubscribe();
  }, [loadMe]);

  const value = useMemo<Session>(
    () => ({
      ready,
      me,
      canSignIn: supabase !== null,
      async signIn(email, password) {
        if (!supabase) throw new Error("sign-in is not configured");
        const { data, error } = await supabase.auth.signInWithPassword({ email, password });
        if (error) throw error;
        sessionStorage.removeItem(DEMO_KEY);
        await loadMe(data.session.access_token);
      },
      async signUp(email, password, profile) {
        if (!supabase) throw new Error(t("onboarding.signup_unavailable"));
        const { data, error } = await supabase.auth.signUp({
          email,
          password,
          // User metadata is client-controlled: the database only reads these
          // three fields, allow-lists the role and always creates a new org.
          options: {
            data: {
              signup_role: profile.role,
              org_name: profile.orgName,
              country_code: profile.countryCode,
            },
          },
        });
        if (error) {
          if (/signups? not allowed/i.test(error.message)) throw new Error(t("onboarding.signups_closed"));
          if (/already registered|already exists/i.test(error.message)) throw new Error(t("onboarding.email_taken"));
          if (/database error/i.test(error.message)) throw new Error(t("onboarding.rejected"));
          throw error;
        }
        // No session means the project still requires email confirmation.
        if (!data.session) throw new Error(t("onboarding.confirm_email"));
        sessionStorage.removeItem(DEMO_KEY);
        await loadMe(data.session.access_token);
      },
      async continueAsDemo() {
        sessionStorage.setItem(DEMO_KEY, "1");
        await loadMe(null);
      },
      async signOut() {
        sessionStorage.removeItem(DEMO_KEY);
        if (supabase) await supabase.auth.signOut();
        setAccessToken(null);
        setMe(null);
      },
    }),
    [ready, me, supabase, loadMe],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession must be used inside <SessionProvider>");
  return session;
}
