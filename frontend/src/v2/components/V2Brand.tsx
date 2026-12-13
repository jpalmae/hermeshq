import { useState } from "react";
import { resolveAssetUrl } from "../../api/settings";
import type { AppSettings } from "../../types/api";

export function V2Brand({ data }: { data?: AppSettings }) {
  const name = data?.app_name || "HermesHQ";
  const logo = resolveAssetUrl(data?.logo_url);
  const [failed, setFailed] = useState<string>();
  return (
    <>
      {logo && logo !== failed ? (
        <img src={logo} alt="" onError={() => setFailed(logo)} />
      ) : (
        <span aria-hidden="true" className="v2-brand-mark">
          {(data?.app_short_name || name).slice(0, 1)}
        </span>
      )}
      {name}
    </>
  );
}
