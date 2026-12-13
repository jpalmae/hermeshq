import type { ReactNode } from "react";
import { usePublicBranding } from "../../api/settings";
import { getStoredPublicThemeMode, useV2Theme } from "../../lib/theme";
import { V2Brand } from "./V2Brand";

export function V2AuthShell({ title, children }: { title: string; children: ReactNode }) {
  const { data } = usePublicBranding();
  const theme = useV2Theme(data?.theme_mode ?? getStoredPublicThemeMode());
  return (
    <main className="v2-root v2-auth" data-v2theme={theme}>
      <div className="v2-auth-inner">
        <div className="v2-brand">
          <V2Brand data={data} />
        </div>
        <section className="v2-card v2-auth-card" aria-labelledby="auth-title">
          <h1 className="v2-page-title" id="auth-title">
            {title}
          </h1>
          {children}
        </section>
        {data?.app_version && <footer className="v2-mono">v{data.app_version}</footer>}
      </div>
    </main>
  );
}
