"""Run the one existing synthetic boot/report scenario, without native vault cases."""
from run_prebuild_contracts import main as run_fixed_selection

SELECTION = {
    'test_windows_boot_collector.py': (
        'test_registered_boot_scheduler_persists_meter_and_subject_through_midnight_restart_and_retry',
    ),
}


if __name__ == '__main__':
    raise SystemExit(run_fixed_selection(selection=SELECTION, suite='disk-backed-restart-report'))
