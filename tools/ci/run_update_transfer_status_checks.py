"""Fixed operator/receiver checks; no live download, installer or native apply."""
from run_prebuild_contracts import main

SELECTION = {
    'test_update_transfer_status.py': (
        'test_interrupted_copy_reopen_and_complete_retry_use_one_backup_and_no_apply[eof-th]',
        'test_interrupted_copy_reopen_and_complete_retry_use_one_backup_and_no_apply[eof-en]',
        'test_interrupted_copy_reopen_and_complete_retry_use_one_backup_and_no_apply[io_error-th]',
        'test_interrupted_copy_reopen_and_complete_retry_use_one_backup_and_no_apply[io_error-en]',
        'test_same_not_newer_package_after_settings_reopen_requests_new_approval[th]',
        'test_same_not_newer_package_after_settings_reopen_requests_new_approval[en]',
        'test_actual_automatic_timer_rejects_same_partial_local_file_without_preparation',
    ),
    'test_update_receipt_admission.py': (
        'test_settings_accepts_pinned_receipt_and_keeps_committed_wal[th]',
        'test_settings_accepts_pinned_receipt_and_keeps_committed_wal[en]',
        'test_settings_rejects_review_only_handoff_without_admission',
        'test_missing_policy_and_wrong_policy_digest_never_enable_settings',
    ),
    'test_approved_updates.py': (
        'test_normal_app_check_timer_provisions_only_approved_source',
        'test_overlapping_automatic_and_manual_checks_publish_one_snapshot',
    ),
    'test_update_upgrade_compatibility.py': (
        'test_update_button_rejection_preserves_old_schema_version_rows_and_committed_wal[unapproved]',
        'test_update_button_rejection_preserves_old_schema_version_rows_and_committed_wal[damaged_payload]',
    ),
}

if __name__ == '__main__':
    raise SystemExit(main(selection=SELECTION, suite='synthetic-local-update-transfer-status'))
