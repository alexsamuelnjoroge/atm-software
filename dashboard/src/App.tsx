import { useCallback, useEffect, useState } from "react";
import { BrowserRouter, NavLink, Navigate, Route, Routes } from "react-router-dom";
import { api, AuthError, clearToken, getToken, saveToken, type FleetSummary } from "./api";
import { configureDisplay } from "./format";
import { AuthContext } from "./hooks";
import { AtmDetail } from "./pages/AtmDetail";
import { CashPlan } from "./pages/CashPlan";
import { Login } from "./pages/Login";
import { Overview } from "./pages/Overview";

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

export function App() {
  const [token, setToken] = useState(getToken);
  const [ready, setReady] = useState(false);
  const [message, setMessage] = useState<string>();
  const [theme, setTheme] = useTheme();

  const signOut = useCallback((reason?: string) => {
    clearToken();
    setToken(null);
    setReady(false);
    setMessage(reason);
  }, []);

  const applySummary = (s: FleetSummary) => configureDisplay(s.currency, s.timezone);

  // Returning to the page with a saved token: load display settings first.
  useEffect(() => {
    if (!token || ready) return;
    api
      .summary(token)
      .then((s) => {
        applySummary(s);
        setReady(true);
      })
      .catch((e) => signOut(e instanceof AuthError ? e.message : undefined));
  }, [token, ready, signOut]);

  if (!token) {
    return (
      <Login
        message={message}
        onSignIn={(t, summary) => {
          saveToken(t);
          applySummary(summary);
          setMessage(undefined);
          setToken(t);
          setReady(true);
        }}
      />
    );
  }
  if (!ready) return <p className="muted page-loading">Loading…</p>;

  return (
    <AuthContext.Provider value={{ signOut }}>
      <BrowserRouter>
        <div className="shell">
          <nav className="topbar" aria-label="Main">
            <span className="brand">ATM Fleet</span>
            <NavLink to="/" end>
              Overview
            </NavLink>
            <NavLink to="/cash-plan">Cash plan</NavLink>
            <span className="spacer" />
            <label className="theme-select">
              <span className="visually-hidden">Theme</span>
              <select value={theme} onChange={(e) => setTheme(e.target.value as Theme)}>
                <option value="system">System theme</option>
                <option value="light">Light</option>
                <option value="dark">Dark</option>
              </select>
            </label>
            <button className="button ghost" onClick={() => signOut()}>
              Sign out
            </button>
          </nav>
          <main className="content">
            <Routes>
              <Route path="/" element={<Overview />} />
              <Route path="/atms/:id" element={<AtmDetail />} />
              <Route path="/cash-plan" element={<CashPlan />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </main>
        </div>
      </BrowserRouter>
    </AuthContext.Provider>
  );
}
