import { FormEvent, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { resetPassword } from "../api/auth";
import { useI18n } from "../lib/i18n";
import { V2AuthShell } from "../v2/components/V2AuthShell";

export function ResetPasswordPage() {
  const [searchParams] = useSearchParams();
  const token = searchParams.get("token") || "";
  const { t } = useI18n();
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [success, setSuccess] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const passwordsMatch = newPassword === confirmPassword;
  const passwordValid =
    newPassword.length >= 8 &&
    /[A-Z]/.test(newPassword) &&
    /[0-9]/.test(newPassword) &&
    /[^A-Za-z0-9]/.test(newPassword);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!passwordValid || !passwordsMatch || loading) return;
    setLoading(true);
    setError(null);
    try {
      await resetPassword(token, newPassword);
      setSuccess(true);
    } catch {
      setError(t("resetPassword.error"));
    } finally {
      setLoading(false);
    }
  }

  return (
    <V2AuthShell title={t(token ? "resetPassword.heading" : "resetPassword.invalidToken")}>
      {!token ? (
        <p role="alert">{t("resetPassword.invalidTokenCopy")}</p>
      ) : success ? (
        <p role="status">{t("resetPassword.successMessage")}</p>
      ) : (
        <form onSubmit={onSubmit}>
          <label className="v2-field">
            <span className="v2-field-label">{t("resetPassword.newPassword")}</span>
            <input
              className="v2-input"
              type="password"
              autoComplete="new-password"
              required
              aria-describedby="password-hint"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
            />
          </label>
          <p id="password-hint">{t("resetPassword.passwordHint")}</p>
          <label className="v2-field">
            <span className="v2-field-label">{t("resetPassword.confirmPassword")}</span>
            <input
              className="v2-input"
              type="password"
              autoComplete="new-password"
              required
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
            />
          </label>
          {confirmPassword && !passwordsMatch && <p role="alert">{t("resetPassword.passwordsDontMatch")}</p>}
          {error && <p role="alert">{error}</p>}
          <button
            type="submit"
            className="v2-btn v2-btn-primary"
            disabled={loading || !passwordValid || !passwordsMatch}
          >
            {loading ? t("common.loading") : t("resetPassword.resetButton")}
          </button>
        </form>
      )}
      <Link to="/login">{t("resetPassword.backToLogin")}</Link>
    </V2AuthShell>
  );
}
