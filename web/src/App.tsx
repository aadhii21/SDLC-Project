import { Suspense, lazy, useCallback, useEffect, useState } from "react";
import { Link, NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ApiError, api, getToken, setToken } from "./api/client";
import type { Me } from "./api/types";
import Icon from "./components/Icon";
import { SessionContext } from "./hooks";

// Pages load on demand: the first paint only needs the shell + current page.
const Dashboard = lazy(() => import("./pages/Dashboard"));
const FeatureWorkspace = lazy(() => import("./pages/FeatureWorkspace"));
const Integrations = lazy(() => import("./pages/Integrations"));
const Knowledge = lazy(() => import("./pages/Knowledge"));
const NewFeature = lazy(() => import("./pages/NewFeature"));

const TITLES: [RegExp, string][] = [
  [/^\/$/, "Dashboard"], [/^\/features\/new/, "New feature"], [/^\/features\//, "Feature workspace"],
  [/^\/knowledge/, "Knowledge"], [/^\/integrations/, "Integrations"],
];

function SignIn({ onLogin, error }: { onLogin: (token: string) => void; error: string | null }) {
  const [token, setValue] = useState("");
  return (
    <div className="login-page">
      <div className="login-brand">
        <div className="row" style={{ flex: "none" }}>
          <div className="brand-mark fixed">FI</div>
          <div><div className="brand-name">FundsIndia</div><div className="muted">SDLC Automation</div></div>
        </div>
        <div className="login-hero">
          <div className="brand-mark">SD</div>
          <h1>SDLC Automation Platform</h1>
          <p>Turn a feature idea into an approved PRD, Jira epic and Figma design — with every decision reviewed, versioned and learned from.</p>
          <div className="login-flow"><span>PRD</span>→<span>Jira</span>→<span>Figma</span></div>
        </div>
        <div className="muted" style={{ textAlign: "center" }}>Internal tool · approvals are recorded per user</div>
      </div>
      <div className="login-form">
        <div>
          <h1>Welcome back</h1>
          <p className="subtle">Sign in with your platform API token.</p>
          {error && <div className="banner bad">{error}</div>}
          <label htmlFor="token">API token</label>
          <input id="token" type="password" value={token} placeholder="••••••••" autoFocus
            onChange={(e) => setValue(e.target.value)} onKeyDown={(e) => e.key === "Enter" && token && onLogin(token)} />
          <div className="hint">Tokens are issued by your platform admin (PLATFORM_API_TOKENS).</div>
          <div className="actions" style={{ marginTop: 16 }}>
            <button className="primary" style={{ width: "100%", justifyContent: "center" }} disabled={!token} onClick={() => onLogin(token)}>Sign in</button>
          </div>
        </div>
      </div>
    </div>
  );
}

export default function App() {
  const location = useLocation();
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);
  const [toast, setToast] = useState<{ message: string; bad: boolean } | null>(null);

  const identify = useCallback(async () => {
    try {
      setMe(await api.get<Me>("/api/me"));
      setAuthError(null);
    } catch (e) {
      setMe(null);
      if (e instanceof ApiError && e.status === 401 && getToken()) setAuthError("That token was not accepted.");
      else if (!(e instanceof ApiError)) setAuthError("Cannot reach the API. Is it running on port 8787?");
    } finally {
      setChecked(true);
    }
  }, []);

  useEffect(() => { identify(); }, [identify]);

  const notify = useCallback((message: string, bad = false) => {
    setToast({ message, bad });
    window.setTimeout(() => setToast(null), 4500);
  }, []);

  if (!checked) return <div className="empty"><span className="spinner" /></div>;
  if (!me) return <SignIn error={authError} onLogin={(token) => { setToken(token); identify(); }} />;

  const title = TITLES.find(([pattern]) => pattern.test(location.pathname))?.[1] ?? "SDLC Platform";
  return (
    <SessionContext.Provider value={{ me, notify }}>
      <div className="app-shell">
        <nav className="app-nav" aria-label="Primary">
          <div className="app-nav-brand">
            <div className="brand-mark">FI</div>
            <div><div className="brand-name">SDLC Platform</div><div className="brand-tag">PRD → Jira → Figma</div></div>
          </div>
          <div className="app-nav-section">Workflow</div>
          <NavLink to="/" end className="app-nav-item"><Icon name="dashboard" />Dashboard</NavLink>
          <NavLink to="/features/new" className="app-nav-item"><Icon name="plus" />New feature</NavLink>
          <div className="app-nav-section">Platform</div>
          <NavLink to="/knowledge" className="app-nav-item"><Icon name="book" />Knowledge</NavLink>
          <NavLink to="/integrations" className="app-nav-item"><Icon name="plug" />Integrations</NavLink>
          <div className="nav-profile">
            <div className="avatar">{me.user_id.slice(0, 2)}</div>
            <div style={{ minWidth: 0 }}>
              <div className="nav-profile-name">{me.user_id}</div>
              <div className="nav-profile-role">{me.roles.join(", ").replace("_", " ")}</div>
            </div>
            <button title="Sign out" aria-label="Sign out" onClick={() => { setToken(""); setMe(null); }}><Icon name="logout" /></button>
          </div>
        </nav>
        <div className="app-content">
          <header className="app-topbar">
            <h1 className="app-topbar-title">{title}</h1>
            <span className="spacer" />
            {location.pathname !== "/features/new" && me.roles.some((r) => r === "pm" || r === "admin") && (
              <Link to="/features/new"><button className="primary"><Icon name="plus" />New feature</button></Link>)}
          </header>
          <main className="main">
            <Suspense fallback={<div className="empty"><span className="spinner" /></div>}>
            <Routes>
              <Route path="/" element={<Dashboard />} />
              <Route path="/features/new" element={<NewFeature />} />
              <Route path="/features/:featureId" element={<FeatureWorkspace />} />
              <Route path="/knowledge" element={<Knowledge />} />
              <Route path="/integrations" element={<Integrations />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
            </Suspense>
          </main>
        </div>
      </div>
      {toast && <div className={`toast ${toast.bad ? "bad" : ""}`} role="status">{toast.message}</div>}
    </SessionContext.Provider>
  );
}
