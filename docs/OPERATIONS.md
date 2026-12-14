# Operating HermesHQ V2

Use the [installation guide](https://github.com/jpalmae/hermeshq#one-line-install) for a new host. In an existing instance open **Manual** in the footer for the English or Spanish guide. Examples below assume a Compose installation with the default port and working directory.

## First sign-in

1. Check `docker compose ps` and open the frontend. The frontend proxies `/api/`, `/ws/`, `/mcp` and `/webhooks/`. Use the public HTTPS origin for remote access, with WebSocket upgrades and streaming enabled. Keep secure cookies enabled. Set `CORS_ORIGINS_JSON` to the actual browser origins.
2. Change the bootstrap password in **My account**. For OIDC, register the exact `https://<host>/api/auth/oidc/callback` URI and test a second session before limiting local access.
3. Configure **Settings → Email**, test delivery, verify addresses and public links, then test MFA and local recovery. Use the newest code or reset link. Configure Microsoft 365 application access and user account consent separately from login.
4. Check **Nodes** and **Settings → Resources**. In **Secrets** create the provider credential and reference it in **Providers**. Verify the endpoint, model ID and enabled state. Several presets can share a runtime provider; select the exact preset.
5. Start with one `standard` agent. Use **Diagnostics → Test model**, verify `MODEL_OK`, then send a small request with a known answer. Repeat after a model, endpoint or credential change. Installed Hermes versions and the application version are separate; see [Hermes version management](./hermes-versioning.md).

## Permissions and network

- **Settings → Network egress** combines deployment entries and administrator additions. `example.org` matches the exact host; `.example.org` includes subdomains. Save and compare the saved and proxy revisions. A provider change does not extend this installation list.
- **Settings → Permission policies** controls tools, paths, commands, approvals and the network for Hermes and Pi tasks. New agents start with `standard` and inherit the installation list unless a policy overrides it. Check existing and system policies individually.
- An open policy allows public destinations subject to denials. A closed policy limits domains. Denials win; combining closed rules retains overlapping coverage. Verify primary and fallback model hosts under **Agent → Permissions**, including any model-specific allowances. If an assigned policy is missing, correct the assignment before retrying.
- **Test permission** simulates a decision. Check the actual runtime, loaded tools and outcome separately. A tool requiring manual approval cannot proceed if no approval channel exists. Review affected agents before editing a policy, and verify again after restoring a previous version.
- Messaging gateways use the installation list. Server integrations and enrolled devices have separate connectivity. For **Devices**, assign a policy first, activate the client using the per-device instructions and verify the profile. New enrollments use `fail-closed`. Update, sync and restart older clients locally; verify that a harmless tool is blocked when offline. Revoke retired devices.

## Work and delivery

| Question | Where to look | Evidence |
| --- | --- | --- |
| Who can see the work? | Users, agent assignments, Board members | Verify with a second, non-admin session. Membership and agent assignments are separate. |
| Who reports to whom? | Map → Hierarchy | Saved supervisor arrows. Changing a supervisor restarts the agent’s active messaging channels. Dragging in normal mode only changes layout. |
| Was work delegated? | Map → Communication, then Comms | Check `delegate`, linked run and `delegate_result`. A direct message alone has no work result. The map uses up to 300 recent visible messages. |
| Why is a task waiting? | Map → Dependencies, then Board | Follow unmet prerequisites. Inspect the blocking reason and thread. Comment with the decision and unblock explicitly. Up to 200 tasks appear, open first. |
| Did a run finish successfully? | Runs → Activity | Inspect final status, end reason, response, artifacts and tool results. Do not count attempts or telemetry as separate requests. |
| Did a scheduled action run? | Schedules → Destination and history | Compare trigger, time zone, definition version, approval, linked run and notification. Pausing stops future triggers. |
| Is it safe to retry? | Approvals and the external destination | Reconcile uncertain outcomes before retrying. Cancellation cannot reverse an external operation. |
| Did the recipient get the notification? | Agent → Deliveries | Inspect historical destination and event times. `ack` means connector pickup; `sent` does not establish delivery or reading. |

### Troubleshooting

| Symptom | Next check |
| --- | --- |
| No builder draft | Choose a configured chat-completions provider. For HTTP 410 select an available model and resend; for 401/403 check the key and provider access. A new model requires a new review. |
| Builder session expired | Reopen the same tab and send a revision of the saved draft. The in-memory session expires after 30 idle minutes or server restart. Do not put credentials in prompts. |
| Voice unavailable | Check browser permissions, secure context, installed voice package and engine health. Whisper’s first use may download weights. Piper needs both model and configuration files; Edge synthesis requires connectivity. |
| No available worker | Check running channel members, node capacity, approvals and prerequisites. Verify the board tools on the next run; if the agent still has an old toolset, resync when idle. |
| Finished run but incomplete board work | Check the run and thread independently. Look for an explicit board submission and actual deliverables before releasing dependent work. |
| Missing live updates | Check the footer connection state, proxy WebSocket upgrades, membership and active filters. Retry the read before submitting anything twice. |
| Login loop | Check the public origin, HTTPS termination, secure cookies, time synchronization and forwarded headers. Use a clean browser session for diagnosis. |

## Back up and restore

### Portable ZIP in V2

Open **Settings → General** as an administrator. Choose the optional history and messaging sections, set a passphrase and download the ZIP. It contains instance configuration, agents, workspaces, users, policies, channels, board records and related data. The secrets payload is encrypted; other contents may be readable. Store the archive privately, separate from the passphrase. Review external connections after import.

Upload the ZIP with its passphrase and validate it. Inspect counts, references and warnings. Validation is not a restore rehearsal. Test in an isolated instance with outbound delivery disabled. **Merge** retains existing data according to import rules. **Replace** substitutes state and can remove omitted history. Older archives may only support merge. Follow the restore job to completion and verify the restored inventory.

### Operational archive on the Docker host

Use the scripts from the installation directory. The `.tar.gz` contains the PostgreSQL dump, workspaces, environment files when present and metadata. It can contain live credentials. The checksum detects corruption; it does not encrypt the archive. Do not upload this file to the ZIP form.

```bash
cd ~/hermeshq
umask 077
stamp=$(date -u +%Y%m%dT%H%M%SZ)
TIMESTAMP="$stamp" bash scripts/backup-instance.sh
bundle="$PWD/backups/hermeshq-backup-$stamp.tar.gz"
sha256sum -c "$bundle.sha256"
tar -tzf "$bundle"
```

On macOS use `shasum -a 256 -c "$bundle.sha256"`. If the bundle has moved, compare its actual digest with the recorded first field; the sidecar can contain the original absolute path. Keep a verified copy off the host.

**Restore on an isolated recovery host first.** Use a compatible checkout with the same deployment configuration. Block external messaging, tunnels, scheduled side effects and public traffic at the host boundary before starting. The restore script copies the archived environment, replaces workspace files, runs `pg_restore --clean --if-exists`, rebuilds services and may restart the tunnel.

```bash
cd ~/hermeshq
bash scripts/restore-instance.sh /absolute/path/to/hermeshq-backup-YYYYMMDDTHHMMSSZ.tar.gz
docker compose ps
curl -fsS http://localhost:3420/api/health
```

Compare users, agents, policies, board channels, dependencies, posts, schedules and delivery history with the source. Verify representative files and secret decryption. Confirm that the recovery environment cannot act as a second live connector.

## Upgrade and rollback

1. Identify the exact release commit and version. Review CI logs for backend, frontend, lint, security and both Docker image scans. Check the tested integration tree against the release, including migrations and the automatic `VERSION` bump.
2. Record the running image IDs, previous commit, enabled channels, running agents, gateway counts, migration revision and board inventory. Check space for both image sets, a fresh archive and a recovery test. Build the reviewed revision without replacing running services.
3. Check for queued or running tasks, live attempts, execution containers, eligible board tasks and imminent schedules. An open task waiting on a blocked prerequisite is distinct from assignable work. Wait for an idle window.
4. Create and verify a **new** host backup, including an isolated PostgreSQL restore. Recheck activity and compare the board immediately before switching. If the revision, baseline or backup is stale, repeat the checks.
5. Apply the verified release with Compose. Check `docker compose ps`, `docker compose logs --since=10m backend runtime-runner`, internal `/api/health` and public `/api/settings/public`. The public proxy may restrict `/api/health`.
6. Compare counts with the recorded baseline and check gateway images and errors. In Chrome verify login, dashboard, all three map views, board links, builder access and the manual. Use read-only checks on live workloads.
7. If the release fails, restore the previous image set and checkout when the schema is compatible. For incompatible migrations use the rehearsed recovery procedure, accounting for writes after the backup. Recheck health, inventory and routing before reopening traffic.
