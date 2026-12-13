import axios from "axios";
import { FormEvent, useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { V2AuthShell } from "../v2/components/V2AuthShell";
import { buildOidcLoginUrl, login, useAuthProviders } from "../api/auth";
import { useI18n } from "../lib/i18n";
import { useSessionStore } from "../stores/sessionStore";

// Only a 401 means the credentials were rejected; everything else is reported
// as what it is so an outage or rate limit isn't mistaken for a wrong password.
function loginErrorMessage(error: unknown, t: (key: string, vars?: Record<string, string | number>) => string): string {
  if (!axios.isAxiosError(error)) return t("login.unexpectedError");
  const response = error.response;
  if (!response) {
    return error.code === "ECONNABORTED" ? t("login.timeout") : t("login.serverUnreachable");
  }
  if (response.status === 401) return t("login.invalidCredentials");
  if (response.status === 429) return t("login.tooManyAttempts");
  const detail = (response.data as { detail?: unknown } | undefined)?.detail;
  if (response.status === 503 && typeof detail === "string") return detail;
  if (response.status >= 500) return t("login.serverError", { status: response.status });
  return t("login.unexpectedError");
}

function AuthProviderIcon({ provider }: { provider: string }) {
  const normalized = provider.toLowerCase();
  if (normalized === "google") {
    return (
      <svg viewBox="0 0 24 24" aria-hidden="true" className="h-5 w-5">
        <path
          fill="#EA4335"
          d="M12 10.2v3.9h5.4c-.2 1.2-.9 2.2-1.9 2.9l3 2.3c1.8-1.6 2.8-4 2.8-6.8 0-.7-.1-1.4-.2-2.1H12Z"
        />
        <path
          fill="#34A853"
          d="M12 21c2.7 0 4.9-.9 6.6-2.4l-3-2.3c-.8.5-1.9.9-3.6.9-2.7 0-4.9-1.8-5.7-4.2l-3.1 2.4C4.9 18.7 8.1 21 12 21Z"
        />
        <path
          fill="#4A90E2"
          d="M6.3 13c-.2-.5-.3-1-.3-1.6s.1-1.1.3-1.6L3.2 7.4C2.4 8.9 2 10.4 2 12s.4 3.1 1.2 4.6L6.3 13Z"
        />
        <path
          fill="#FBBC05"
          d="M12 6.8c1.5 0 2.8.5 3.8 1.5l2.8-2.8C16.9 3.9 14.7 3 12 3 8.1 3 4.9 5.3 3.2 8.6L6.3 11c.8-2.4 3-4.2 5.7-4.2Z"
        />
      </svg>
    );
  }
  if (normalized === "microsoft") {
    return (
      <svg viewBox="0 0 24 24" aria-hidden="true" className="h-5 w-5">
        <path fill="#F25022" d="M3 3h8.5v8.5H3z" />
        <path fill="#7FBA00" d="M12.5 3H21v8.5h-8.5z" />
        <path fill="#00A4EF" d="M3 12.5h8.5V21H3z" />
        <path fill="#FFB900" d="M12.5 12.5H21V21h-8.5z" />
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" className="h-5 w-5">
      <circle cx="12" cy="12" r="10" fill="currentColor" opacity="0.16" />
      <path
        fill="currentColor"
        d="M12 6.5 6.5 9v6L12 18l5.5-3V9L12 6.5Zm0 1.9 3.6 1.6L12 11.7 8.4 10 12 8.4Zm-4 2.9 3.2 1.5v3.6L8 14.9v-3.6Zm8 0v3.6l-3.2 1.5v-3.6l3.2-1.5Z"
      />
    </svg>
  );
}

export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const setSession = useSessionStore((state) => state.setSession);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [showLocalLogin, setShowLocalLogin] = useState(() => {
    const params = new URLSearchParams(window.location.search);
    return params.get("local") === "1";
  });
  const { data: authProviders, isLoading: loadingProviders } = useAuthProviders();
  const { t } = useI18n();
  const authMode = authProviders?.auth_mode ?? "local";
  const providers = authProviders?.providers.filter((provider) => provider.enabled) ?? [];
  const defaultProvider = authMode !== "local" && authProviders?.oidc_enabled && !providers.length;
  const localLoginEnabled = authProviders?.local_login_enabled !== false;
  const localLoginVisible = localLoginEnabled && (authMode !== "oidc" || showLocalLogin);

  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const token = params.get("token");
    const authError = params.get("auth_error");
    if (token) {
      setSession(token, null);
      window.history.replaceState({}, "", location.pathname);
      // App.tsx detects the token and redirects - avoids race condition
      return;
    }
    if (authError) {
      setError(authError);
      window.history.replaceState({}, "", location.pathname);
    }
  }, [location.pathname, location.search, setSession]);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const data = await login(username, password);
      if (data.mfa_required && data.mfa_token) {
        // Store MFA token and redirect to verification page
        sessionStorage.setItem("hermeshq.mfa_token", data.mfa_token);
        sessionStorage.setItem("hermeshq.mfa_email_mask", data.email_mask ?? "");
        navigate("/mfa-verify", { state: location.state });
        return;
      }
      setSession(data.access_token!, null);
    } catch (err) {
      setError(loginErrorMessage(err, t));
    } finally {
      setLoading(false);
    }
  }

  function startEnterpriseLogin(provider?: string) {
    setError(null);
    window.location.assign(buildOidcLoginUrl(provider));
  }

  return (
    <V2AuthShell title={t("login.signIn")}>
      {loadingProviders ? (
        <p role="status">{t("common.loading")}</p>
      ) : (
        <>
          {localLoginVisible && (
            <form onSubmit={onSubmit}>
              <label className="v2-field">
                <span className="v2-field-label">{t("login.username")}</span>
                <input
                  className="v2-input"
                  name="username"
                  autoComplete="username"
                  autoCapitalize="none"
                  spellCheck={false}
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                />
              </label>
              <div className="v2-field">
                <div className="v2-auth-row">
                  <label className="v2-field-label" htmlFor="login-password">
                    {t("login.password")}
                  </label>
                  <Link to="/forgot-password" state={location.state}>
                    {t("login.forgotPassword")}
                  </Link>
                </div>
                <input
                  className="v2-input"
                  id="login-password"
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
              <button type="submit" className="v2-btn v2-btn-primary" disabled={loading}>
                {loading ? t("common.loading") : t("login.enterControlSurface")}
              </button>
            </form>
          )}
          {error && <p role="alert">{error}</p>}
          {(providers.length > 0 || defaultProvider) && (
            <div className="v2-auth-methods">
              {localLoginVisible && <span>{t("login.or")}</span>}
              {defaultProvider && (
                <button
                  type="button"
                  className="v2-btn v2-btn-secondary"
                  disabled={loading}
                  onClick={() => startEnterpriseLogin()}
                >
                  {t("login.enterpriseAccess")}
                </button>
              )}
              {providers.map((provider) => (
                <button
                  key={provider.slug}
                  type="button"
                  className="v2-btn v2-btn-secondary"
                  disabled={loading}
                  onClick={() => startEnterpriseLogin(provider.slug)}
                >
                  <AuthProviderIcon provider={provider.slug} />
                  {t("login.continueWithProvider", { provider: provider.name })}
                </button>
              ))}
            </div>
          )}
          {localLoginEnabled && !localLoginVisible && (
            <button type="button" className="v2-btn v2-btn-ghost" onClick={() => setShowLocalLogin(true)}>
              {t("login.useLocalAdminLogin")}
            </button>
          )}
        </>
      )}
    </V2AuthShell>
  );
}
