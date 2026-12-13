import { FormEvent, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { resendMfa, verifyMfa } from "../api/auth";
import { useI18n } from "../lib/i18n";
import { useSessionStore } from "../stores/sessionStore";
import { V2AuthShell } from "../v2/components/V2AuthShell";

function clearChallenge() {
  sessionStorage.removeItem("hermeshq.mfa_token");
  sessionStorage.removeItem("hermeshq.mfa_email_mask");
}

export function MfaVerifyPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const setSession = useSessionStore((state) => state.setSession);
  const { t } = useI18n();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [resending, setResending] = useState(false);
  const [resendMessage, setResendMessage] = useState<string | null>(null);
  const [resendCooldown, setResendCooldown] = useState(0);
  const mfaToken = sessionStorage.getItem("hermeshq.mfa_token") || "";
  const emailMask = sessionStorage.getItem("hermeshq.mfa_email_mask");
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!mfaToken) navigate("/login", { state: location.state, replace: true });
    else inputRef.current?.focus();
  }, [location.state, mfaToken, navigate]);

  useEffect(() => {
    if (resendCooldown <= 0) return;
    const timer = setTimeout(() => setResendCooldown((c) => c - 1), 1000);
    return () => clearTimeout(timer);
  }, [resendCooldown]);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (loading || resending || code.length !== 6) return;
    setLoading(true);
    setError(null);
    setResendMessage(null);
    try {
      const data = await verifyMfa(mfaToken, code);
      clearChallenge();
      setSession(data.access_token, null);
    } catch (err: unknown) {
      setError(extractErrorMessage(err) || t("mfa.invalidCode"));
    } finally {
      setLoading(false);
    }
  }

  async function onResend() {
    if (resendCooldown > 0 || resending || loading) return;
    setResending(true);
    setResendMessage(null);
    setError(null);
    try {
      const data = await resendMfa(mfaToken);
      sessionStorage.setItem("hermeshq.mfa_token", data.mfa_token);
      sessionStorage.setItem("hermeshq.mfa_email_mask", data.email_mask ?? "");
      setResendMessage(t("mfa.codeResent"));
      setResendCooldown(30);
      setCode("");
    } catch (err: unknown) {
      setError(extractErrorMessage(err) || t("mfa.resendError"));
    } finally {
      setResending(false);
    }
  }

  return (
    <V2AuthShell title={t("mfa.verifyIdentity")}>
      <p>
        {emailMask ? (
          <>
            {t("mfa.sentTo")} <strong>{emailMask}</strong>
          </>
        ) : (
          t("mfa.description")
        )}
      </p>
      <form onSubmit={onSubmit}>
        <label className="v2-field">
          <span className="v2-field-label">{t("mfa.verificationCode")}</span>
          <input
            ref={inputRef}
            type="text"
            inputMode="numeric"
            autoComplete="one-time-code"
            value={code}
            onChange={(e) => {
              setCode(e.target.value.replace(/\D/g, "").slice(0, 6));
              setError(null);
            }}
            placeholder="000000"
            maxLength={6}
            className="v2-input v2-auth-code"
            disabled={loading || resending}
          />
        </label>
        {resendMessage && <p role="status">{resendMessage}</p>}
        {error && <p role="alert">{error}</p>}
        <button type="submit" className="v2-btn v2-btn-primary" disabled={loading || resending || code.length !== 6}>
          {loading ? t("common.loading") : t("mfa.verify")}
        </button>
        <div className="v2-auth-row">
          <button
            type="button"
            className="v2-auth-link"
            onClick={onResend}
            disabled={loading || resending || resendCooldown > 0}
          >
            {resendCooldown > 0
              ? t("mfa.resendIn", { seconds: resendCooldown })
              : resending
                ? t("common.loading")
                : t("mfa.resendCode")}
          </button>
          <button
            type="button"
            className="v2-auth-link"
            disabled={loading || resending}
            onClick={() => {
              clearChallenge();
              navigate("/login", { state: location.state, replace: true });
            }}
          >
            {t("mfa.backToLogin")}
          </button>
        </div>
      </form>
    </V2AuthShell>
  );
}

function extractErrorMessage(error: unknown): string | null {
  if (typeof error === "object" && error && "response" in error) {
    const response = (error as { response?: { data?: unknown } }).response;
    const data = response?.data;
    if (typeof data === "object" && data && "detail" in data) {
      const detail = (data as { detail?: unknown }).detail;
      if (typeof detail === "string") return detail;
    }
  }
  return error instanceof Error ? error.message : null;
}
