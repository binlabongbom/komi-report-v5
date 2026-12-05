"""Fixed inert backup/recovery cases; no native signer or package execution.

Reuse fresh homes, loopback-only guards, exact collection and outcomes from the
reviewed-node runner. No node selection is accepted from a package or config.
"""
from run_prebuild_contracts import main

SELECTION = {"test_approved_updates.py": (
    "test_prepare_uses_wal_snapshot_is_idempotent_and_withdraw_keeps_backup",
    "test_backup_failure_never_publishes_prepared_release",
    "test_preinstall_verification_failure_cannot_restore_over_newer_committed_meter_data",
    "test_crash_before_installer_entry_recovers_without_restoring_database",
    "test_last_meter_commit_before_successful_admission_survives_rollback[failed-install]",
    "test_last_meter_commit_before_successful_admission_survives_rollback[during-final-backup]",
    "test_last_meter_commit_before_successful_admission_survives_rollback[after-applying]",
    "test_recovery_cannot_replace_a_quiet_database_after_loss_of_continuous_admission",
)}

if __name__ == "__main__":
    raise SystemExit(main(selection=SELECTION, suite="synthetic-update-backup-handoff"))
