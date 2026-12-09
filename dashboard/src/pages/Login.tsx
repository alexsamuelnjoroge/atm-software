import { useState, type FormEvent } from "react";
import { api, ApiError, AuthError } from "../api";

interface Props {
  message?: string;
  onSignIn: () => void;
}

export function Login({ message, onSignIn }: Props) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(message);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await api.login(email.trim(), password);
      onSignIn();
    } catch (err) {
      setError(
        err instanceof AuthError || err instanceof ApiError
          ? err.message
          : "Couldn't reach the platform. Is the backend running?",
      );
      setPassword("");
      setBusy(false);
    }
  };

  return (
    <main className="login">
      <form className="card login-card form" onSubmit={(e) => void submit(e)}>
        <h1>ATM Fleet</h1>
        <p className="muted">Sign in to monitor your ATM network.</p>
        <label>
          Email
          <input
            type="email"
            autoComplete="username"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            autoFocus
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </label>
        {error && (
          <p className="error small" role="alert">
            {error}
          </p>
        )}
        <button className="button primary" type="submit" disabled={busy || !email.trim() || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <p className="muted small">Forgotten your password? Ask an admin to reset it.</p>
      </form>
    </main>
  );
}
