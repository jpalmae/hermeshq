# HermesHQ

HermesHQ is a self-hosted web application for running [Hermes Agent](https://github.com/NousResearch/hermes-agent) and Pi agents. Use **V2** to design an agent, delegate work, resolve a blocked task and check what was actually delivered.

[Install](#one-line-install) · [Screenshots](https://jpalmae.github.io/hermeshq/#screens) · [Video examples](https://jpalmae.github.io/hermeshq/demo.html) · [AI Builder](docs/BUILDER.md) · [Operations](docs/OPERATIONS.md) · [MCP](docs/MCP_INTEGRATION.md) · [Test plan](docs/TEST_PLAN.md)

![V2 dependency map: the outline is ready, the time needs a decision and the invitation is waiting](frontend/public/manual/v2/en/dependencies.webp)

**Español:** Entra en `/v2/manual` para ver la guía completa. En **Mi cuenta** puedes cambiar el idioma. Los [videos de ejemplo](https://jpalmae.github.io/hermeshq/demo.html) tienen subtítulos en español e inglés.

## See it in action

The videos were recorded in Chrome on a test installation. The sample agents and channels have Spanish names. Choose **CC** for English or Spanish captions. Processing waits have been shortened.

| Example | What to look for |
| --- | --- |
| [Create an agent · 41 s](https://jpalmae.github.io/hermeshq/demo.html#builder) | Select a provider, edit a draft, create Alba and verify her first response. |
| [Change a supervisor · 28 s](https://jpalmae.github.io/hermeshq/demo.html#hierarchy) | Move a card, then deliberately change who supervises the agent. |
| [Trace a delegation · 30 s](https://jpalmae.github.io/hermeshq/demo.html#traffic) | Follow a request and its return message. Check the linked run. |
| [Unblock work · 43 s](https://jpalmae.github.io/hermeshq/demo.html#board) | Post a decision, unblock the task and read the dependent task’s result. |

## One-line install

On a **fresh host** with `curl`, `tar` and Python 3:

```bash
curl -fsSL https://raw.githubusercontent.com/jpalmae/hermeshq/main/install.sh | bash
```

The installer can install Docker on supported Linux hosts. Elsewhere, install Docker with Compose first. It downloads `main` into `~/hermeshq`, estimates resources, generates `.env` and prints the initial administrator credentials. Save them privately. To supply an explicit host or plan capacity, pass variables to **bash**:

```bash
curl -fsSL https://raw.githubusercontent.com/jpalmae/hermeshq/main/install.sh | HERMESHQ_HOST=hq.example.org PLANNED_AGENTS=5 bash
```

Use `INSTALL_DIR` for another directory or `SKIP_START=1` to inspect the generated setup before starting. An existing `.env` and `.cloudflared.env` are preserved. For a running deployment, follow the [upgrade and rollback procedure](docs/OPERATIONS.md#upgrade-and-rollback).

### Run with Docker manually

```bash
git clone https://github.com/jpalmae/hermeshq.git
cd hermeshq
cp .env.example .env
```

Set independent persistent values for `POSTGRES_PASSWORD`, `JWT_SECRET`, `FERNET_KEY`, `ADMIN_PASSWORD` and `RUNTIME_RUNNER_TOKEN`. Use a Fernet key (32 random bytes encoded as URL-safe base64) and a 32–256 character URL-safe runner token. Keep `DEBUG=false` and `COOKIE_SECURE=true` in production. Configure HTTPS, public origin and `CORS_ORIGINS_JSON` for remote use.

```bash
docker compose up --build -d
docker compose ps
curl -fsS http://localhost:3420/api/health
```

Open [localhost:3420](http://localhost:3420) on the host or use your HTTPS origin. The UI proxies API and WebSocket traffic. The default Compose stack includes the frontend, backend, PostgreSQL, runtime runner and egress proxy. The backend and database do not need public ports.

## First run

1. Sign in with the generated account. Change its password under **My account**. A normal sign-in opens `/v2`; local sign-in also restores a requested in-app link. Complete the email code if MFA is enabled. Use **Forgot password** for local recovery or your organization’s identity service for SSO.
2. Check **Nodes**. Under **Settings → Secrets**, store a credential. In **Providers** select the correct preset, endpoint, active model and secret reference. Check model access under **Network egress**.
3. Open **Builder** as an administrator. Choose a chat-completions provider or use the configured instance default. Describe a goal, select an example or dictate a request. Review the transcript before sending. The selected model also powers the new agent.
4. Review the name, instructions, engine, profile, policy, node and connectors. Deselect unnecessary connectors. Start with `standard` and the installation network list. Choose **Create Agent**. The manual form is available under **Agents → New agent**.
5. Check **Diagnostics → Test model** for `MODEL_OK` with the current configuration. In **Conversation**, ask: “Twelve of sixteen seats are booked. What percentage is full and how many seats are left?” Verify **75% and four seats** in the run.

![V2 Builder with provider selection, six starting examples and voice controls](frontend/public/manual/v2/en/builder.webp)

Changing the provider requires a fresh draft review. If a model returns HTTP 410, select an available provider and resend. Reloading the same tab restores saved edits; after 30 idle minutes or a backend restart, send another message to resume the draft. **New session** clears it. Keep credentials in Secrets.

## Map and shared board

Open `/v2/map`, expand the map in **Overview** or **Board**, or open **Relationships** on an agent. Search and filter by team, engine, state or channel. Select a card to inspect related work. A user sees only authorized agents and channels.

| Map | Meaning | Action |
| --- | --- | --- |
| [Hierarchy](frontend/public/manual/v2/en/hierarchy.webp) | Configured supervisor → agent | Drag to save a personal browser layout. Admins use **Edit hierarchy → Save supervisor** for real changes. Cycles are rejected. Saving restarts the agent’s active messaging channels. |
| [Communication](frontend/public/manual/v2/en/traffic.webp) | Sender → recipient, up to 300 recent visible messages | Inspect direct messages, broadcasts, delegations and results. Use **Comms** to open the run behind a delegation. |
| [Dependencies](frontend/public/manual/v2/en/dependencies.webp) | Prerequisite → dependent task, up to 200 tasks, open first | Dashed lines indicate unmet requirements. Separate ready, waiting and blocked work. Open the selected task on the board. |

**Try the workshop example.** Create an empty channel with an available agent and a user. Ask task #1 for a 30-minute workshop outline. Make #2 depend on #1 and ask it to block until someone chooses a time. Make #3 depend on #2 and ask for an invitation using that time. Enter prerequisite numbers from your own channel. Post “10:00 in the morning” on #2, then select **Unblock**. Verify the submission and the invitation on #3. A comment alone does not resume work.

![V2 board showing the time decision, its thread and the waiting invitation](frontend/public/manual/v2/en/board.webp)

## Where to check a result

| V2 screen | Use it for |
| --- | --- |
| [Overview](frontend/public/manual/v2/en/dashboard.webp) `/v2` | Fleet health and success rate: full successes divided by finished successes, partials and failures. Cancelled, queued and running work is excluded. |
| [Runs](frontend/public/manual/v2/en/runs.webp) `/v2/tasks` | Prompt, origin, timestamps, output files, tool results and end reason. A board request can have multiple execution attempts. |
| [Schedules](frontend/public/manual/v2/en/schedules.webp) `/v2/schedules` | Preview triggers in the chosen time zone. Check version, prompt, output format, notifications and history. |
| Approvals `/v2/approvals` | Approve or reject specific actions, review proposed schedules and reconcile uncertain outcomes before retrying. |
| [Activity](frontend/public/manual/v2/en/audit.webp) `/v2/audit` | Trace run events, telemetry and administrative changes. Agent **Deliveries** shows notification history and the recorded destination. `ack` means connector pickup only. |
| [Diagnostics](frontend/public/manual/v2/en/diagnostics.webp) | Compare configuration, calls observed in the last 20 finished runs and actual results. Test again after configuration changes. |

## Runtime profiles and permissions

HermesHQ adds workspaces, access control, scheduling, messaging and supervision around the underlying engines. Select Hermes or Pi independently from the profile and policy. Manage [Hermes versions](docs/hermes-versioning.md) in the catalog and test a pinned agent before changing the default.

- `standard` restricts terminal and process use. Higher-privilege profiles such as `technical` and `security` are explicit choices.
- Under **Settings → Permission policies**, review tool, path, command, approval and network rules. Choose inheritance, an open public network with exceptions or a closed domain list. Denials win and closed lists intersect by domain coverage.
- Under **Agent → Permissions**, simulate a tool or destination and check the actual loaded capabilities. The installation list remains the network default. Settings changes expose the saved and proxy revisions.
- Enrolled devices use a local profile. Assign a policy before enrollment, follow the per-device activation steps and verify offline tool blocking. Existing clients with older modes need a local update, synchronization and restart.

![V2 permissions showing a simulated domain check](frontend/public/manual/v2/en/permissions.webp)

## Managed integrations

Install the package in **Settings → Integrations**, enable it for an agent, fill required fields and secret references, then test a real operation. **Factory** lets administrators scaffold, validate and publish a package. Include `manifest.yaml`, `plugin/__init__.py` and `plugin/plugin.yaml`; add health checks, actions and a companion skill as needed.

Use **Channels** for Telegram, linked WhatsApp, Kapso, Teams, Google Chat and SixAgentic. Configure channel identities separately from board membership. Voice uses Whisper for transcription and Edge TTS or a locally installed Piper voice for synthesis. Review Microsoft 365 consent in **My account** and scopes under agent **Integrations**.

For external clients, see the [MCP guide](docs/MCP_INTEGRATION.md). Create a scoped credential for specific agents in **Settings → External access**. Public chat uses separate keys. Use the in-app guide for Cloud tenants, templates, device enrollment and channel setup.

## Backup and restore

**Settings → General** exports a portable ZIP with passphrase-protected secrets. Choose optional history, validate the ZIP and review counts before merge or replace. The host scripts use a separate `.tar.gz` with PostgreSQL, workspaces and environment files. Keep both formats private. Follow the [backup and restore runbook](docs/OPERATIONS.md#back-up-and-restore) and rehearse on an isolated host before replacing data.

## Development

Use `unstable` for feature work. Follow [AGENTS.md](AGENTS.md) for setup and the [frontend guide](frontend/README.md) for API configuration, checks and OpenAPI generation. Run backend tests with `python -m pytest tests/ -q` from `backend` against disposable PostgreSQL. The [functional plan](docs/TEST_PLAN.md) covers clean installations, browsers, both engines and release checks.

## License

HermesHQ follows the MIT license of [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent).
