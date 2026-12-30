# OmkalityCraft development

Read `docs/DEVELOPMENT.md` and `CHANGELOG.md` before changing the architecture.

- Update affected pages in `docs/src/content/docs/` and LikeC4 models in
  `docs/architecture/` in the same change as behavior, boundaries or workflows.
  Run `npm --prefix docs run build` to validate the models and check the static site.
  GitHub Actions publishes the checked site to GitHub Pages from `dev`.
  Keep real server addresses, credentials and private incident data out of the site.
- Development is on `dev`; use focused commits and task branches with PRs into `dev`.
  `master` is for tested milestones. No force pushes or automatic production deployments.
- After merging a task PR, delete its remote branch if its tip matches the merged PR head
  and no other open PR uses it. Keep branches used for pending acceptance or release builds.
- Track actionable bugs and open work in GitHub Issues; inspect existing issues to avoid duplicates.
  Use the relevant issue or milestone, priorities and concrete acceptance criteria.
  Keep the issue, milestone and affected documentation aligned as the owner adds or changes tasks.
  Link PRs to issues and close only the scope actually implemented and tested.
  Verify the direct issue and PR list and the release evidence before closing a milestone.
  Use the direct list to resolve a disagreement with the aggregate counters.
  Keep detailed unfinished security
  reproductions and raw private lab data outside public issues.
- Keep the launcher simple: nickname, chosen password with confirmation, one-use invitation,
  remembered revocable game session. Never persist account passwords in the launcher.
  Authentication belongs to Drasl + authlib-injector. Do not restore Telegram or custom password security.
- Ship standalone archives on Windows, Linux and macOS. Keep every project-managed file inside
  the extracted release directory, including Java and other runtimes, game clients, installed
  packs, downloads, caches, settings, sessions, logs and updater versions. Use packaged or
  launcher-managed runtimes and resolve their paths from the portable root.
- Once an updated launcher starts and its activation is recorded, keep only the active
  version in app_versions and clear its completed downloads. Restore prior behavior by
  publishing a new signed version with a higher version number. Verify cleanup when a
  player upgrades from an older portable bootstrap.
- On macOS keep the app bundle and its `userdata` sibling inside the extracted release
  directory. Launch through Finder or Launch Services as a player would.
- Before publishing each supported platform, extract the archive to a fresh directory and
  use a clean user profile. Check first launch, pack installation, game launch and the update
  handoff. Verify that every project-managed installation and write stays under that directory.
  Use the platform's native paths and launch behavior.
- Session files may contain game bearer tokens, never account passwords or Drasl management tokens.
  Do not claim that portable files are encrypted or protected from the user's own processes.
- Python owns launcher/API/operations; version-specific Forge integration uses adapters and Java as needed.
  Use the supported FTB Utilities integration for DJ2 claims and commands. Keep pack logic outside GUI code.
- Keep the owner CLI small. Rust TUI is a client of typed Python services, not a second
  execution backend. Use bounded explicit argv subprocesses; no shell strings, Docker
  access or direct private journal reads in Rust. Add actions for concrete owner needs.
  Distinguish missing/stale monitoring from zero; confirm mutations and never retry them
  automatically after an uncertain response. Keep the calendar scheduler paused.
- Keep the game OP list empty in shipped/runtime configurations. Administration belongs
  in the owner TUI and its private backend. Temporary OP is allowed only for synthetic
  isolated test controls; revoke it and verify an empty operator list before finishing.
- Reserve administration for the owner's OS/SSH account. Check owner filesystem access
  before reading operator configuration or credentials, including native Windows DACLs.
  Keep RCON/monitoring loopback-only and the owner backend outside player-facing APIs.
  OS root/SYSTEM/Administrators and processes under the owner's account remain trusted.
- Never commit `.env`, session tokens, keys, account databases, worlds or modpack payloads.
  The user authorized owned mod sources under `mods/`. The old `../omkalitycore` Git history,
  native security lab and raw validation stay private; do not import that directory wholesale.
- Use temporary test data and isolated lab containers. No tests against existing player data.
  Do not delete/wipe worlds, reset schemas or flush live services.
- Do not claim a profile, security control or mod works before the relevant real test passes.
  Distinguish transport/API checks from Minecraft client/server checks.
- When adding a server or pack to the launcher, run the common acceptance checks against its
  real runtime and the advertised client, with disposable worlds and ordinary player accounts:
  - Install and join through the launcher. Check the expected player identity and skin, language,
    commands and permissions. Verify homes across restart, both outcomes of teleport requests,
    and a safe random teleport. Confirm ordinary play outside spawn and denied player damage,
    mob block damage and unauthorized edits in the protected areas.
  - Check first join, respawn without a bed or anchor, and the spawn command on dry ground
    in a non-ocean Overworld biome inside the protected area. Repeat after a full wipe.
  - Run the shared owner actions through TUI and Telegram, including player presence, TPS,
    invitations, moderation, saving, crash-report delivery and archive downloads. Check loaders
    and the final outcome for actions that take time.
  - Verify and read back a full archive made while the server is running. Check success on the
    VPS when the offsite receiver is available or unavailable. If a stop depends on a backup,
    force a backup failure on the test stand and confirm the server keeps running.
  - Test each supported partial wipe on a copy, including safe transfer of online and offline
    players from the target dimension and preservation of inventories and other dimensions.
    On a separate disposable world, run a full Overworld wipe and confirm all dimensions,
    inventories, achievements and progress are reset after a verified pre-wipe backup.
    Keep live worlds outside these tests. Record results and unverified paths in the issue or PR.
- Add gameplay protection for reproduced failures in the supported profile. Preserve native
  allowed behavior and item counts/NBT; require ordinary-use controls alongside denial/fault
  cases. Block-only assertions do not prove item conservation. Avoid speculative guards and
  generic post-write rollback.
- Pin external runtime artifacts and images by version/hash. Keep dependency changes in `uv.lock`.
- Keep launcher/API in this monorepo. Put all player/runtime/update data below the portable root.
- Launcher updates use TUF and separate version folders with health-checked handoff; never overwrite
  the running executable or extract an update over userdata/instances. Private signing keys stay offline.
- Keep pytest fixture definitions and shared test setup under tests/fixtures.
  Import the fixture names into each suite that needs them.
- Document public classes and methods with their contracts or side effects.
  Type context-manager generators as Generator or AsyncGenerator.
- Run the relevant tests and Ruff. CI covers CDN, transport, profiles and a disposable Drasl smoke test.
- Use bounded `-n 4 --dist=loadfile` for `tests/unit`; keep Qt/GC tests (`-n 0`) and real game lifecycle labs sequential. Do not enable global parallel pytest defaults or `-n auto` on a shared host.
- Keep CHANGELOG.md and owner/player documentation in Russian; commit subjects and AGENTS.md remain English.
- Public GitHub Releases are player launcher distributions, not source-only development checkpoints. Attach only tested portable launcher bundles and their release integrity/license material; never upload the backend, repository source bundles, server data or modpack payloads. Git history/tags track development checkpoints independently. Do not publish loopback previews as player releases.
- Publish each stable launcher version for Windows x64, Linux x64 and macOS Apple Silicon
  together from one commit. Keep the release in draft until all three native archives pass
  acceptance, including local Mac checks. Stage all targets in one TUF repository and
  activate only the final timestamp. Verify all three updates and Latest links.
- After launcher UI changes, show the actual UI state as a PNG and provide a link to the tested local executable bundle for review. Never substitute a GitHub screenshot for launcher visual validation.
- Use a new screenshot filename for every shared UI revision; never overwrite a PNG after linking it in chat, because the app may cache it.
- Prefer validated environment overrides with documented defaults for deployment policy; do not require source edits for operational limits. Keep security/trust keys and release integrity outside arbitrary player overrides.
- Run crash/bug/duplication labs locally in isolated Linux Docker volumes matching the intended server runtime; do not load the public server for development tests. Budget backups, logs, worlds, staging and free disk reserve together before deployment.
- After stopping a local game lab, preserve its diagnostics and close its owned Crash Assistant child processes/windows. Do not disable player crash reporting or terminate unrelated Java processes.

- Keep player rules and command links in README and the command index aligned with
  every shipped profile. Regenerate existing player references from the launcher
  guide when its command data changes.
- Keep the package catalog aligned with actual publication and delivery workflows.
- Rebuild, publish or deploy a component only when its inputs change, no suitable
  verified artifact exists, or the operator explicitly requests a rebuild.
  Compare file paths, modes and contents, dependencies, build settings, target
  platforms and base images. Use Git SHAs for provenance and record the commit
  actually deployed. Reusing an artifact must preserve all required CI checks.
- Record verified production VPS and launcher rollouts in GitHub Deployments
  using the deployed revision and the verified artifact digests.
- Keep README technology badges aligned with actual dependencies, runtime profiles and
  deployment components when those change. Use the real dev workflow status. Keep only
  useful badges; omit zero/empty counters, broken badge endpoints and unverified
  release/support claims.
