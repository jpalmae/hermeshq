# AI Agent Builder · V2

[Video: create Alba and verify the first run](https://jpalmae.github.io/hermeshq/demo.html#builder) · [Operations](OPERATIONS.md) · [Functional tests](TEST_PLAN.md)

Sign in as an administrator and open **Builder** (`/v2/builder`). The previous `/builder` link leads to V2. For the Spanish instructions open `/v2/manual#builder` and select Spanish under My account.

## Try it

1. Choose a provider with an enabled chat-completions endpoint, a working credential reference and an available default model. The selection applies to the conversation and the agent created from it. It does not change instance settings.
2. Start from one of six examples or write: “Create a workshop assistant. Summarize feedback, identify three themes and suggest improvements. Use no connectors.” Press Enter to send or Shift+Enter to insert a line break.
3. If voice is enabled, open the app over HTTPS, grant microphone access and select **Dictate**. Stop recording and review the transcript. Correct any transcription mistakes before sending. **Read aloud** plays the next reply through the active speech engine.
4. Review the draft. Ask for a revision, for example “Call it Alba and keep answers under 80 words.” Edit the name, description and instructions directly as needed. Choose Hermes or Pi, an online node, a profile and an optional permission policy.
5. Keep `standard` and the installation list unless the task requires a different policy. Clear unnecessary connectors. Installed packages requiring no additional fields can be enabled immediately; packages awaiting installation or required fields need separate setup. Check permissions and connectivity on the agent. A draft cannot supply secrets or configure messaging, schedules or external consent.
6. Select **Create Agent**. Check its status, test the model and send: “Summarize this in one sentence: The class was useful but left little time to practice.” Verify the output mentions both the benefit and the time constraint.

![Builder showing an editable office assistant and proposed Microsoft 365 connectors](media/v2/builder-draft.webp)

## If something goes wrong

| Symptom | Action |
| --- | --- |
| No provider | Configure the model, base URL and secret in Settings. Use an endpoint that accepts `/chat/completions`. A runtime supporting a provider does not imply the provider supports this interface. |
| HTTP 410 | The model or endpoint may have been retired. Pick an available preset and resend. For 401 or 403 verify the selected credential and provider access. |
| No draft | Answer the clarification or revise the request. If the provider response cannot be validated, the previous draft remains editable. |
| Duplicate name | Change the name and submit the corrected draft. A retry after a successful creation in the same session returns the existing agent. |
| Expired session | The server keeps sessions in memory for 30 idle minutes. Reloading the same tab restores saved edits. Send a revision to resume from the draft after expiry or restart. New session clears local work and cancels pending input. |
| Connector unavailable | Copy the setup instructions. Open Settings → Integrations to install the package, then supply credentials and fields under Agent → Integrations. Review external access separately. |
| Created but stopped | Open the agent, check node availability, diagnostics and recent activity, then start it. Avoid creating a duplicate. |

## API behavior

Use the authenticated admin session. Browser cookie writes require the CSRF header. Session IDs are scoped to their owner.

| Method and path | Request and response |
| --- | --- |
| `POST /api/agent-builder/sessions` | Returns `session_id` and `tool_mode`. |
| `POST /api/agent-builder/sessions/{id}/message` | Supply `text` (1–4,000 characters), optional `locale`, `provider_slug` and current `draft`. With `Accept: application/json` the response is a validated turn. The event-stream response supplies `delta` events and a final `turn`. |
| `POST /api/agent-builder/sessions/{id}/finalize` | Submit reviewed fields, optional node and policy, and the retained subset of connectors. Returns agent ID, name, connector information and `started`. |

The server resolves provider credentials and connector installation state, checks policy assignments and validates the final draft. The application records the creation in the audit log. Keep confidential data out of chat and use secret references in Settings.

## Verification record · 2026-12-14

Tested against a populated, isolated Docker installation with PostgreSQL and a real Qwen chat endpoint. The browser was Chrome. These are observed results for the tested setup, not a provider compatibility list.

| Scenario | Observed result |
| --- | --- |
| Original office assistant request, then rename to Aurora and switch to Pi | Reproduced an empty draft despite a positive chat reply. After correction, the first turn proposed a real draft, the second changed the name and runtime, and the selected connectors were visible. |
| Six starting examples, custom prompt and two languages | Drafts rendered. The office example detected Microsoft 365 mail, calendar and SharePoint. Edited fields survived reload. |
| Microphone and playback | Chrome captured a prerecorded speech sample; Whisper produced an editable transcript. The browser received synthesized audio. The transcript needed a spelling correction. |
| Recovery | Simulated expired-session and HTTP 410 responses retained the request. A duplicate agent name produced a recoverable conflict against the real database. |
| Creation and retry | Created one Hermes and one Pi agent, verified the selected preset and profile, then repeated finalization and received the same ID. Both answered `12 × 6` with `72`. Also verified Pi with a read-only policy. |
| Authorization and transport | Non-admin requests to all three operations returned 403. SSE text reconstructed the final response; V2 used the JSON turn. |
| Layout | Checked 320, 390, 768, 1024 and 1440 px with empty and populated drafts. |
