# KOMI Report V5 — Release Runbook

## Before packaging

1. Run `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` from `source/`.
2. Run focused Ruff checks for every changed module; the repository-wide legacy baseline is tracked separately and must not grow.
3. Run `npm run lint` in the configured Web runtime.
4. Confirm the package source contains no local DB, log, cache, `.env.local`, `__pycache__` or `.DS_Store`.
5. Confirm Git is clean/committed, version authorities equal `5.3.0`, and Registration has no policy artefact. The default/customer release profile still requires absent Update runtime. The explicit V5.3 closed pilot permits only the pinned, unprovisioned source described in [PREBUILD_GATES.md](v5.3/PREBUILD_GATES.md); it remains HOLD.

Current pre-build review uses metadata-only commands in that document. It does not authorize any build, installer execution, signing, publishing or customer deployment.

## Per operating system

- **Windows:** After separate build authorization, use the reviewed profile and inputs on Windows x64. `python -m tools.build_windows_rc --closed-update-pilot --unified --preflight-only --virtualized` checks source/metadata without building. Omit `--virtualized` only for a verified non-virtualized host. Missing approved public issuer input holds Unified readiness. Default/customer commands still reject this candidate's Update source. The existing customer installer workflow is not a V5.3 closed-pilot build path. Any eventual authorized build must preserve checksum, inventory, SBOM and RC evidence. Windows ARM VM is preflight only.
- **macOS:** Build the local arm64 bundle on macOS, verify checksum, then run the clean-machine UAT. Signing/notarization is a separate release gate.
- **Linux:** Do not claim support until an AppImage or Flatpak is produced and tested natively. Print/calibration is currently out of scope.

## Evidence to record

- package name, SHA-256, OS/build architecture and source revision;
- automated test/lint results;
- clean-machine launch, DB migration/backup/restore and tray/background result;
- live printer and billing acceptance as separate evidence.

Detailed clean install, upgrade, backup/integrity, restore/rollback and uninstall/reinstall steps are in
`RELEASE_SUPPORT_AND_RECOVERY.md`. Signing/certificate absence is a blocking release result, not a warning.
