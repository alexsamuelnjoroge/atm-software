import { createContext, useCallback, useContext, useEffect, useRef, useState, type DependencyList, type RefObject } from "react";
import { AuthError, type Role, type User } from "./api";

interface AuthState {
  user: User | null;
  /** Ends the local session, e.g. when the server says it has expired. */
  signOut: (message?: string) => void;
}

export const AuthContext = createContext<AuthState>({ user: null, signOut: () => {} });

const RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2 };

/** Mirrors the API's role check, to hide what the user can't do. */
export function hasRole(user: User | null, role: Role): boolean {
  return !!user && RANK[user.role] >= RANK[role];
}

export function useAuth() {
  return useContext(AuthContext);
}

interface PollState<T> {
  data?: T;
  error?: string;
  loading: boolean;
}

/** Loads data now and every `intervalMs`, ignoring responses from stale requests. */
export function usePolling<T>(load: () => Promise<T>, deps: DependencyList, intervalMs = 30_000) {
  const { signOut } = useAuth();
  const [state, setState] = useState<PollState<T>>({ loading: true });
  const loadRef = useRef(load);
  loadRef.current = load;
  const generation = useRef(0);

  const run = useCallback(async () => {
    const mine = generation.current;
    try {
      const data = await loadRef.current();
      if (mine === generation.current) setState({ data, loading: false });
    } catch (e) {
      if (e instanceof AuthError) return signOut(e.message);
      if (mine === generation.current) {
        setState((s) => ({ ...s, error: e instanceof Error ? e.message : String(e), loading: false }));
      }
    }
  }, [signOut]);

  useEffect(() => {
    generation.current += 1;
    setState({ loading: true });
    void run();
    const id = window.setInterval(run, intervalMs);
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, run, intervalMs]);

  return { ...state, refresh: run };
}

/** Width of an element, kept up to date as it resizes. */
export function useWidth(ref: RefObject<HTMLElement>, fallback = 640): number {
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(240, Math.floor(entry.contentRect.width))));
    observer.observe(el);
    return () => observer.disconnect();
  }, [ref]);
  return width;
}
