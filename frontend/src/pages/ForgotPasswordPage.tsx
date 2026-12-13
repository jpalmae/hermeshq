import { FormEvent, useState } from "react";
import { Link, useLocation } from "react-router-dom";

import { forgotPassword } from "../api/auth";
import { useI18n } from "../lib/i18n";
import { V2AuthShell } from "../v2/components/V2AuthShell";

export function ForgotPasswordPage() {
  const { t } = useI18n();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [loading, setLoading] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      await forgotPassword(email);
      setSent(true);
    } catch {
      setError(t("forgotPassword.error"));
    } finally {
      setLoading(false);
    }
  }

  return (
    <V2AuthShell title={t("forgotPassword.heading")}>
      {sent ? (
        <p role="status">{t("forgotPassword.sentMessage")}</p>
      ) : (
        <form onSubmit={onSubmit}>
          <p>{t("forgotPassword.instructions")}</p>
          <label className="v2-field">
            <span className="v2-field-label">{t("forgotPassword.email")}</span>
            <input
              className="v2-input"
              type="email"
              name="email"
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </label>
          {error && <p role="alert">{error}</p>}
          <button type="submit" className="v2-btn v2-btn-primary" disabled={loading || !email}>
            {loading ? t("common.loading") : t("forgotPassword.sendLink")}
          </button>
        </form>
      )}
      <Link to="/login" state={location.state}>
        {t("forgotPassword.backToLogin")}
      </Link>
    </V2AuthShell>
  );
}
