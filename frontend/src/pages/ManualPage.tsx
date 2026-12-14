import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";

import { useI18n } from "../lib/i18n";
import { useSessionStore } from "../stores/sessionStore";
import { chapters } from "./manualSections";
import "./manual.css";

const media = "/manual/v2";

function normalized(text: string) {
  return text.normalize("NFD").replace(/\p{Mark}/gu, "").toLowerCase();
}

export function ManualPage() {
  const { locale } = useI18n();
  const es = locale === "es";
  const lang = es ? 0 : 1;
  const admin = useSessionStore(s => s.user?.role === "admin");
  const [query, setQuery] = useState("");
  const { hash } = useLocation();
  const matches = chapters.filter(c =>
    normalized([c.title[lang], ...c.steps.map(s => s[lang])].join(" ")).includes(normalized(query.trim())),
  );
  useEffect(() => {
    if (hash) document.getElementById(hash.slice(1))?.scrollIntoView();
  }, [hash]);

  return (
    <div className="hq-manual" lang={locale} id="guide">
      <aside>
        <h1>{es ? "Manual V2" : "V2 guide"}</h1>
        <label>
          {es ? "Buscar en el índice" : "Search the index"}
          <input type="search" value={query} onChange={e => setQuery(e.target.value)}
            placeholder={es ? "Ej. desbloquear" : "e.g. unblock"} />
        </label>
        <nav aria-label={es ? "Índice" : "Contents"}>
          {!matches.length && <p role="status">{es ? "Sin coincidencias" : "No matches"}</p>}
          {matches.map(c => (
            <a key={c.id} href={`#${c.id}`} aria-current={hash === `#${c.id}` ? "location" : undefined}>
              {c.title[lang]} {c.admin && <small>Admin</small>}
            </a>
          ))}
        </nav>
      </aside>
      <div>
        <section>
          <h2>{es ? "Por dónde empezar" : "Where to start"}</h2>
          <p>{es
            ? "Para probar un agente, abre Conversación. Para coordinar varios pasos, usa el Tablero. Para averiguar qué ocurrió, consulta Ejecuciones y Actividad."
            : "To try an agent, open Conversation. To coordinate several steps, use the Board. To see what happened, check Runs and Activity."}</p>
          <div className="guide-links">
            {["agent-detail", "builder", "board", "diagnostics", "security"].map(id => (
              <a key={id} href={`#${id}`}>{chapters.find(c => c.id === id)?.title[lang]}</a>
            ))}
          </div>
          <h3>{es ? "Videos de ejemplo" : "Example videos"}</h3>
          <p>{es ? "Grabados en una instalación de prueba. Usa CC para elegir los subtítulos y pulsa las capturas para ampliarlas." : "Recorded on a test installation. Use CC to choose subtitles and select screenshots to enlarge them."}</p>
          <div className="guide-links">
            {chapters.filter(c => c.video).map(c => (
              <a key={c.id} href={`#video-${c.video}`}>▶ {c.title[lang]}</a>
            ))}
          </div>
        </section>
        {chapters.map(({ id, title, steps, image, size = [1440, 1000], video, path, admin: restricted }, index) => {
          const src = image && `${media}/${locale}/${image[0]}.webp`;
          const caption = image?.[es ? 1 : 2];
          return (
            <section id={id} key={id}>
              <header>
                <small>{String(index + 1).padStart(2, "0")} {restricted && "· Admin"}</small>
                <a href="#guide">{es ? "Índice" : "Contents"} ↑</a>
              </header>
              <h2>{title[lang]}</h2>
              <ol>
                {steps.map(([spanish, english]) => <li key={english}>{es ? spanish : english}</li>)}
              </ol>
              {path && (!restricted || admin) && (
                <Link to={path}>{es ? "Abrir" : "Open"} {path} →</Link>
              )}
              {image && src && (
                <figure>
                  <a href={src} target="_blank" rel="noreferrer">
                    <img alt={caption} src={src} loading="lazy" decoding="async" width={size[0]} height={size[1]} />
                  </a>
                  <figcaption>{caption} ↗</figcaption>
                </figure>
              )}
              {video && (
                <div id={`video-${video}`}>
                  <h3>Video · {title[lang]}</h3>
                  <video key={locale} controls playsInline preload="none" poster={src} width="1440" height="1120" aria-label={title[lang]}>
                    <source src={`${media}/${video}.mp4`} type="video/mp4" />
                    <track kind="captions" srcLang="es" label="Español" src={`${media}/${video}.es.vtt`} default={es} />
                    <track kind="captions" srcLang="en" label="English" src={`${media}/${video}.en.vtt`} default={!es} />
                  </video>
                  <a href={`${media}/${video}.mp4`} download>{es ? "Descargar video" : "Download video"} · MP4</a>
                </div>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}
