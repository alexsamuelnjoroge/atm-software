import { useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import { dateTime } from "../format";
import { useAuth } from "../hooks";

const ROLE_HELP = {
  viewer: "You can see the fleet, forecasts, alerts and the cash plan.",
  operator: "You can see everything and run alert checks.",
  admin: "You can do everything, including registering ATMs and managing users.",
};

export function Account() {
  const { user } = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string }>();

  if (!user) return null;

  const mismatch = repeat.length > 0 && next !== repeat;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setResult(undefined);
    try {
      await api.changePassword(current, next);
      setResult({ ok: true, text: "Password changed. Your other sessions have been signed out." });
      setCurrent("");
      setNext("");
      setRepeat("");
    } catch (err) {
      setResult({ ok: false, text: err instanceof ApiError ? err.message : "Couldn't change the password." });
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Your account</h1>
          <p className="muted">{user.email}</p>
        </div>
      </header>
      <section className="split even">
        <div className="card">
          <h2>Details</h2>
          <dl className="details">
            <dt>Name</dt>
            <dd>{user.name}</dd>
            <dt>Role</dt>
            <dd>
              {user.role[0].toUpperCase() + user.role.slice(1)}
              <div className="muted small">{ROLE_HELP[user.role]}</div>
            </dd>
            <dt>Phone for SMS alerts</dt>
            <dd>{user.phone ?? <span className="muted">Not set. Ask an admin to add it.</span>}</dd>
            <dt>Last sign-in</dt>
            <dd>{user.last_login_at ? dateTime(user.last_login_at) : "—"}</dd>
          </dl>
        </div>
        <form className="card form" onSubmit={(e) => void submit(e)}>
          <h2>Change password</h2>
          <label>
            Current password
            <input
              type="password"
              autoComplete="current-password"
              value={current}
              onChange={(e) => setCurrent(e.target.value)}
              required
            />
          </label>
          <label>
            New password
            <input
              type="password"
              autoComplete="new-password"
              minLength={12}
              value={next}
              onChange={(e) => setNext(e.target.value)}
              required
            />
            <span className="muted small">At least 12 characters. A few unrelated words work well.</span>
          </label>
          <label>
            Repeat new password
            <input
              type="password"
              autoComplete="new-password"
              value={repeat}
              onChange={(e) => setRepeat(e.target.value)}
              aria-invalid={mismatch}
              required
            />
            {mismatch && <span className="error small">The passwords don't match.</span>}
          </label>
          {result && (
            <p className={result.ok ? "small" : "error small"} role={result.ok ? "status" : "alert"}>
              {result.text}
            </p>
          )}
          <div>
            <button
              className="button primary"
              type="submit"
              disabled={busy || !current || next.length < 12 || next !== repeat}
            >
              {busy ? "Saving…" : "Change password"}
            </button>
          </div>
        </form>
      </section>
    </>
  );
}
