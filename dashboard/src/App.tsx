import { useCallback, useEffect, useState } from "react";
import { BrowserRouter, NavLink, Navigate, Route, Routes } from "react-router-dom";
import { api, AuthError, type User } from "./api";
import { configureDisplay } from "./format";
import { AuthContext, hasRole } from "./hooks";
import { Account } from "./pages/Account";
import { AtmDetail } from "./pages/AtmDetail";
import { CashPlan } from "./pages/CashPlan";
import { Login } from "./pages/Login";
import { Overview } from "./pages/Overview";
import { Users } from "./pages/Users";

type Theme = "system" | "light" | "dark";
const THEME_KEY = "atm.theme";

function useTheme(): [Theme, (t: Theme) => void] {
  const [theme, setTheme] = useState<Theme>(() => {
    try {
      return (localStorage.getItem(THEME_KEY) as Theme) || "system";
    } catch {
      return "system";
    }
  });
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", theme);
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch {
      /* per-viewer convenience only */
    }
  }, [theme]);
  return [theme, setTheme];
}

const ROLE_LABEL = { viewer: "Viewer", operator: "Operator", admin: "Admin" } as const;

export function App() {
  // undefined while checking for an existing session.
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [message, setMessage] = useState<string>();
  const [bootError, setBootError] = useState<string>();
  const [theme, setTheme] = useTheme();

  const start = useCallback(async () => {
    setBootError(undefined);
    try {
      const [me, summary] = await Promise.all([api.me(), api.summary()]);
      configureDisplay(summary.currency, summary.timezone);
      setUser(me);
    } catch (e) {
      if (e instanceof AuthError) setUser(null);
      else setBootError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void start();
  }, [start]);

  const signOut = useCallback((reason?: string) => {
    setUser(null);
    setMessage(reason);
  }, []);

  const signOutNow = async () => {
    await api.logout().catch(() => undefined); // signed out locally either way
    signOut();
  };

  if (bootError) {
    return (
      <main className="login">
        <div className="card login-card">
          <h1>ATM Fleet</h1>
          <p className="error" role="alert">
            Couldn't reach the platform: {bootError}
          </p>
          <button className="button primary" onClick={() => void start()}>
            Try again
          </button>
        </div>
      </main>
    );
  }
  if (user === undefined) return <p className="muted page-loading">Loading…</p>;
  if (user === null) {
    return (
      <Login
        message={message}
        onSignIn={() => {
          setMessage(undefined);
          void start();
        }}
      />
    );
  }

  return (
    <AuthContext.Provider value={{ user, signOut }}>
      <BrowserRouter>
        <div className="shell">
          <nav className="topbar" aria-label="Main">
            <span className="brand">ATM Fleet</span>
            <NavLink to="/" end>
              Overview
            </NavLink>
            <NavLink to="/cash-plan">Cash plan</NavLink>
            {hasRole(user, "admin") && <NavLink to="/users">Users</NavLink>}
            <span className="spacer" />
            <label className="theme-select">
              <span className="visually-hidden">Theme</span>
              <select value={theme} onChange={(e) => setTheme(e.target.value as Theme)}>
                <option value="system">System theme</option>
                <option value="light">Light</option>
                <option value="dark">Dark</option>
              </select>
            </label>
            <NavLink to="/account" className="user-link" title={user.email}>
              {user.name} <span className="muted small">· {ROLE_LABEL[user.role]}</span>
            </NavLink>
            <button className="button ghost" onClick={() => void signOutNow()}>
              Sign out
            </button>
          </nav>
          <main className="content">
            <Routes>
              <Route path="/" element={<Overview />} />
              <Route path="/atms/:id" element={<AtmDetail />} />
              <Route path="/cash-plan" element={<CashPlan />} />
              <Route path="/account" element={<Account />} />
              {hasRole(user, "admin") && <Route path="/users" element={<Users />} />}
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </main>
        </div>
      </BrowserRouter>
    </AuthContext.Provider>
  );
}
