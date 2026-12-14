# Managing Hermes Agent versions

The application release in `VERSION` and the Hermes Agent version in a workspace are independent. **Settings → Hermes Versions** (`/v2/settings?tab=hermesVersions`) manages the Hermes catalog. Pi uses a separate runtime.

## Install and test

1. Refresh upstream tags. Check the release tag and detected package version. A manual entry must reference an upstream tag the backend can validate.
2. Add the release to the catalog. Select **Install** and check installation status. Catalog registration alone does not make a binary available.
3. In **Agents → agent → Config**, pin a single test agent to the installed version. Save, reopen and check the effective version.
4. Run a model test and a real conversation. Exercise files, one required integration and a test messaging channel. Compare the outputs and errors with the prior version. Check the next runtime start after any configuration change.
5. Change the instance default only after validating the test agent. Verify an inheriting agent separately and keep the previous build available.

## Resolution and rollback

- An explicit agent version takes precedence over the instance default. Clear the pin to inherit. With no configured override, check the bundled runtime detected by the backend.
- The managed catalog is stored in `hermes_versions`. Installed builds live beneath the configured workspaces root, normally `/app/workspaces/_hermes_versions/`. Agent workspaces and `HERMES_HOME` remain separate from shared version installations.
- Before a rollback check active work and schedules. Re-select the previous installed default, review explicit pins independently, restart affected sessions when idle and verify diagnostics, task results and channel status. A version change does not restore workspace files or database state.
- If a version cannot be installed, check tag validation, upstream connectivity, free space and the reported installation error. After restoring a portable ZIP, check the actual installed builds as well as the catalog records.

See [Operations](OPERATIONS.md) for application upgrades and host backups.
