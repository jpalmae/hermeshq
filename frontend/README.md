# HermesHQ frontend

React, TypeScript and Vite. `/` and normal sign-in open `/v2`. Routes are declared in `src/App.tsx`. Develop product features in `src/v2/`. Shared API calls live in `src/api/`, session and realtime state in `src/stores/`, and translations in `src/lib/i18n/`.

## Local setup

Use Node 22 and the checked-in lockfile. From `frontend/`:

```bash
npm ci
npm run dev
```

Vite serves the frontend on port 5173. The default API base is `/api` on the same origin and WebSocket uses `/ws/`. For the full stack, [run Compose](../README.md#run-with-docker-manually) and use port 3420. For a separate local API, set `VITE_API_BASE_URL=http://localhost:8000/api` in `.env.local`, allow the Vite origin on the backend and configure cookies for the development origin. Vite does not start or proxy a backend on its own. Leave the override empty when building for the standard deployment.

## Checks

```bash
npx tsc -b
npx eslint src
npm test
npm run build
```

For API changes regenerate the types with the same FastAPI version as CI. From the repository root, using the backend virtual environment:

```bash
cd backend
python -m hermeshq.scripts.export_openapi ../openapi.json
cd ../frontend
npm run gen:types
```

Review `src/types/openapi.d.ts` for unrelated changes. Verify real browser flows using the [functional plan](../docs/TEST_PLAN.md).

## V2 documentation and media

- `src/pages/ManualPage.tsx` serves `/v2/manual` and the older `/manual` link. `manualSections.ts` keeps Spanish and English together under a single stable anchor per chapter.
- `public/manual/v2/{es,en}` contains lossless WebP screenshots. The adjacent MP4 files have separate `.es.vtt` and `.en.vtt` caption tracks. Keep new recordings local to the app and disable preloading.
- Use an isolated, populated test instance. Check both languages, crop or exclude identifying data, verify captions against the edited durations and test playback through Nginx.
- The public site is served from `docs/`. Copy only media used there into `docs/media/v2`, keep relative URLs valid under `/hermeshq/` and verify `docs/index.html`, `docs/demo.html` and README links.
