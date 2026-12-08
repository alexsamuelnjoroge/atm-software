import { useEffect, useState, type FormEvent } from "react";
import { api, AuthError, type FleetSummary } from "../api";

interface Props {
  message?: string;
  onSignIn: (token: string, summary: FleetSummary) => void;
}

// Development convenience only: VITE_DEV_ADMIN_TOKEN signs in automatically
// when running `npm run dev`. It is never included in production builds.
const DEV_TOKEN = import.meta.env.DEV ? (import.meta.env.VITE_DEV_ADMIN_TOKEN as string | undefined) : undefined;

export function Login({ message, onSignIn }: Props) {
  const [token, setToken] = useState(DEV_TOKEN ?? "");
  const [error, setError] = useState(message);
  const [busy, setBusy] = useState(false);

  const signIn = async (value: string) => {
    setBusy(true);
    setError(undefined);
    try {
      onSignIn(value, await api.summary(value));
    } catch (e) {
      setError(e instanceof AuthError ? "That access token isn't valid." : "Couldn't reach the platform. Is the backend running?");
      setBusy(false);
    }
  };

  useEffect(() => {
    if (DEV_TOKEN && !message) void signIn(DEV_TOKEN);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (token.trim()) void signIn(token.trim());
  };

  return (
    <main className="login">
      <form className="card login-card" onSubmit={submit}>
        <h1>ATM Fleet</h1>
        <p className="muted">Sign in with your operator access token.</p>
        <label htmlFor="token">Access token</label>
        <input
          id="token"
          type="password"
          autoComplete="current-password"
          value={token}
          onChange={(e) => setToken(e.target.value)}
          autoFocus
        />
        {error && (
          <p className="error small" role="alert">
            {error}
          </p>
        )}
        <button className="button primary" type="submit" disabled={busy || !token.trim()}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </main>
  );
}
