# Tray, explicit exit and no-tray review

Baseline: `624ac128f007112b636ed550528f66df97e055ec`.

Existing tests directly cover normal desktop X-to-tray without stopping polls,
explicit Exit cancel/confirm, unsaved Settings cancellation, no-tray cancel and
confirmed close, OS session shutdown without a modal prompt, source handoff
commit/cancel, and the agent's stop confirmation/deduplication. See
`test_tray_lifecycle.py`, `test_quit_confirmation.py`, `test_agent_tray.py` and
`test_agent_handoff.py`. No new synthetic lifecycle interaction or repeated
fixture was added merely to expand the count. No runtime lifecycle defect was
proven in this review.

A normal native Qt inspection of PageManual and PageSettings on an isolated
synthetic DB found a real documentation mismatch: the Thai manual said the
close behavior could be adjusted in Settings, but that checkbox is checked and
disabled. The app intentionally ignores the old close preference. The stale
instruction was replaced with the existing no-tray warning/choice semantics;
the English manual now explains the same case and unavailable attribution while
closed. This changes only authored help text. Poll gates, defaults, confirmation
buttons/default/Escape, handoff, drain and app shutdown remain unchanged.

The next validation is a full exact-source integrated Windows desktop union,
Web checks and read-only acceptance/metadata contracts, not another tray test.
The existing 306-file inventory remains 3564 collected desktop cases. The
separate CI successor must pin the app revision, verify this exact inventory,
and carry only the reviewed acceptance inventory checksum as a test-only overlay;
runtime and actual app workflows must remain the checked-out app version.
Use validation steps only: no installer, signing, install, dispatch, deployment
or release, and only synthetic JSON/XML/log evidence as public Actions artifacts.

Remaining installed gate: on an authorized installed Windows lab, observe actual
tray availability, X/restore, Exit Keep running/confirm, a Settings-draft cancel,
and no-tray cancel/confirm with writer ownership and completed/pending readings.
Correlate persisted readings and stop/drain timestamps across reopen. The
[same-DB reboot and separate manual Exit sheets](WINDOWS_ACCEPTANCE_KIT.md#same-db-minimizedreboot-evidence-sheet)
now specify the exact native witnesses and HOLD conditions for app `fc9f410b`,
including an independently approved console witness when Security-event access
is unavailable. They do not reuse a reboot result as a manual Exit result.
Code tests
do not prove Shell notification availability or that an installed Collector
continued saving. They do not close boot-before-sign-in, real VM/authority
handoff, physical printer or customer-snapshot provenance acceptance.

No schema35, policy, default, Collector activation, real customer data or VM
changes. No build or installer is part of this review.
