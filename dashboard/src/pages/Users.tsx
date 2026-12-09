import { useState, type FormEvent } from "react";
import { api, ApiError, type AuditEvent, type NewUser, type Role, type User, type UserChanges } from "../api";
import { StatusBadge } from "../components/StatusBadge";
import { dateTime, timeAgo } from "../format";
import { useAuth, usePolling } from "../hooks";
import { PageState } from "./Overview";

const ROLES: { value: Role; label: string }[] = [
  { value: "viewer", label: "Viewer" },
  { value: "operator", label: "Operator" },
  { value: "admin", label: "Admin" },
];

const ACTION_LABEL: Record<string, string> = {
  "auth.login": "Signed in",
  "auth.login_failed": "Failed sign-in",
  "auth.logout": "Signed out",
  "auth.password_changed": "Changed own password",
  "user.created": "Added user",
  "user.updated": "Changed user",
  "atm.registered": "Registered ATM",
};

function describeDetail(e: AuditEvent): string {
  const d = e.detail;
  const parts: string[] = [];
  for (const [key, value] of Object.entries(d)) {
    if (key === "role" && value && typeof value === "object") {
      const { from, to } = value as { from: string; to: string };
      parts.push(`role ${from} → ${to}`);
    } else if (key === "role") parts.push(`role ${String(value)}`);
    else if (key === "disabled") parts.push(value ? "disabled" : "enabled");
    else if (key === "password") parts.push("password reset");
    else if (key === "unlocked") parts.push("unlocked");
    else if (key === "phone") parts.push(`phone ${String(value)}`);
    else if (key === "name") parts.push(`name “${String(value)}”`);
  }
  return parts.join(", ");
}

const isLocked = (u: User) => !!u.locked_until && Date.parse(u.locked_until) > Date.now();

function AccountState({ user }: { user: User }) {
  if (user.disabled) return <span className="muted">Disabled</span>;
  if (isLocked(user)) return <StatusBadge health="warning" label="Locked" />;
  return <span>Active</span>;
}

const EMPTY: NewUser = { email: "", name: "", role: "viewer", phone: "", password: "" };

function AddUserForm({ onDone }: { onDone: (message: string) => void }) {
  const [draft, setDraft] = useState<NewUser>(EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const set = (changes: Partial<NewUser>) => setDraft((d) => ({ ...d, ...changes }));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      const user = await api.createUser({ ...draft, phone: draft.phone?.trim() || null });
      setDraft(EMPTY);
      onDone(`Added ${user.name}. Share the temporary password with them securely and ask them to change it.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't add the user.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card form" onSubmit={(e) => void submit(e)}>
      <h2>Add a user</h2>
      <div className="form-grid">
        <label>
          Name
          <input value={draft.name} onChange={(e) => set({ name: e.target.value })} required maxLength={120} />
        </label>
        <label>
          Email
          <input type="email" value={draft.email} onChange={(e) => set({ email: e.target.value })} required />
        </label>
        <label>
          Role
          <select value={draft.role} onChange={(e) => set({ role: e.target.value as Role })}>
            {ROLES.map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Phone for SMS alerts <span className="muted small">(optional)</span>
          <input
            type="tel"
            placeholder="+254712345678"
            pattern="\+[1-9][0-9]{6,14}"
            value={draft.phone ?? ""}
            onChange={(e) => set({ phone: e.target.value })}
          />
        </label>
        <label>
          Temporary password
          <input
            type="password"
            autoComplete="new-password"
            minLength={12}
            value={draft.password}
            onChange={(e) => set({ password: e.target.value })}
            required
          />
          <span className="muted small">At least 12 characters.</span>
        </label>
      </div>
      {error && (
        <p className="error small" role="alert">
          {error}
        </p>
      )}
      <div>
        <button className="button primary" type="submit" disabled={busy}>
          {busy ? "Adding…" : "Add user"}
        </button>
      </div>
    </form>
  );
}

function ResetPassword({ user, onSave, onCancel }: { user: User; onSave: (pw: string) => void; onCancel: () => void }) {
  const [password, setPassword] = useState("");
  return (
    <form
      className="inline-form"
      onSubmit={(e) => {
        e.preventDefault();
        onSave(password);
      }}
    >
      <label>
        <span className="visually-hidden">New password for {user.name}</span>
        <input
          type="password"
          autoComplete="new-password"
          placeholder="New password"
          minLength={12}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoFocus
          required
        />
      </label>
      <button className="button primary" type="submit" disabled={password.length < 12}>
        Set
      </button>
      <button className="button ghost" type="button" onClick={onCancel}>
        Cancel
      </button>
    </form>
  );
}

export function Users() {
  const { user: me } = useAuth();
  const { data, error, loading, refresh } = usePolling(
    async () => {
      const [users, events] = await Promise.all([api.users(), api.audit(50)]);
      return { users, events };
    },
    [],
    60_000,
  );
  const [adding, setAdding] = useState(false);
  const [resetting, setResetting] = useState<number | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string }>();

  if (!data) return <PageState loading={loading} error={error} />;

  const change = async (user: User, changes: UserChanges, success: string) => {
    setNotice(undefined);
    try {
      await api.updateUser(user.id, changes);
      setNotice({ ok: true, text: success });
      setResetting(null);
      await refresh();
    } catch (err) {
      setNotice({ ok: false, text: err instanceof ApiError ? err.message : "Couldn't save the change." });
    }
  };

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Users</h1>
          <p className="muted">Who can sign in, and what they can do.</p>
        </div>
        <button className="button" onClick={() => setAdding((a) => !a)} aria-expanded={adding}>
          {adding ? "Close" : "Add user"}
        </button>
      </header>

      {notice && (
        <p className={notice.ok ? "notice" : "notice error"} role={notice.ok ? "status" : "alert"}>
          {notice.text}
        </p>
      )}

      {adding && (
        <AddUserForm
          onDone={(text) => {
            setNotice({ ok: true, text });
            setAdding(false);
            void refresh();
          }}
        />
      )}

      <section className="card">
        <p className="muted small">
          Viewers see the fleet, forecasts, alerts and cash plan. Operators can also run alert checks. Admins can
          also register ATMs and manage users.
        </p>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>User</th>
                <th>Role</th>
                <th>Phone</th>
                <th>Last sign-in</th>
                <th>Status</th>
                <th>
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {data.users.map((u) => {
                const self = u.id === me?.id;
                return (
                  <tr key={u.id}>
                    <td>
                      <div className="cell-title">
                        {u.name}
                        {self && <span className="muted small"> (you)</span>}
                      </div>
                      <div className="muted small">{u.email}</div>
                    </td>
                    <td>
                      <select
                        aria-label={`Role for ${u.name}`}
                        value={u.role}
                        disabled={u.disabled}
                        onChange={(e) =>
                          void change(u, { role: e.target.value as Role }, `${u.name} is now ${e.target.value}.`)
                        }
                      >
                        {ROLES.map((r) => (
                          <option key={r.value} value={r.value}>
                            {r.label}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="num">{u.phone ?? <span className="muted">—</span>}</td>
                    <td>{u.last_login_at ? timeAgo(u.last_login_at) : <span className="muted">Never</span>}</td>
                    <td>
                      <AccountState user={u} />
                    </td>
                    <td className="row-actions">
                      {resetting === u.id ? (
                        <ResetPassword
                          user={u}
                          onCancel={() => setResetting(null)}
                          onSave={(password) =>
                            void change(u, { password }, `Password reset for ${u.name}. They've been signed out.`)
                          }
                        />
                      ) : (
                        <>
                          {isLocked(u) && (
                            <button className="button ghost" onClick={() => void change(u, { unlock: true }, `Unlocked ${u.name}.`)}>
                              Unlock
                            </button>
                          )}
                          <button className="button ghost" onClick={() => setResetting(u.id)}>
                            Reset password
                          </button>
                          {!self && (
                            <button
                              className="button ghost"
                              onClick={() =>
                                void change(
                                  u,
                                  { disabled: !u.disabled },
                                  u.disabled ? `Enabled ${u.name}.` : `Disabled ${u.name} and signed them out.`,
                                )
                              }
                            >
                              {u.disabled ? "Enable" : "Disable"}
                            </button>
                          )}
                        </>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card">
        <h2>Recent activity</h2>
        <p className="muted small">Sign-ins, user changes and ATM registrations. Times in your fleet's time zone.</p>
        <div className="table-wrap">
          <table className="data-table compact">
            <thead>
              <tr>
                <th>When</th>
                <th>Who</th>
                <th>What</th>
                <th>Details</th>
                <th>IP address</th>
              </tr>
            </thead>
            <tbody>
              {data.events.map((e) => (
                <tr key={e.id}>
                  <td className="nowrap">{dateTime(e.at)}</td>
                  <td>{e.actor_email || <span className="muted">—</span>}</td>
                  <td>
                    {e.action === "auth.login_failed" ? (
                      <StatusBadge health="warning" label={ACTION_LABEL[e.action]} />
                    ) : (
                      ACTION_LABEL[e.action] ?? e.action
                    )}
                  </td>
                  <td>
                    {e.target}
                    {describeDetail(e) && <span className="muted small"> · {describeDetail(e)}</span>}
                  </td>
                  <td className="muted small">{e.ip || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}
