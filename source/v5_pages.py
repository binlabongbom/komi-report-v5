"""Compatibility imports for v5_pages; new code imports the owning ui module."""

from ui.components.notices import (
    show_compact_information as show_compact_information,
)
from ui.pages.activity import (
    PagePipelineLog as PagePipelineLog,
)
from ui.pages.device_overview import (
    PageDeviceOverview as PageDeviceOverview,
)
from ui.pages.devices import (
    PageImportV5 as PageImportV5,
)
from ui.pages.devices import (
    _PulsingStatusIndicator as _PulsingStatusIndicator,
)
from ui.pages.devices import (
    _TonerLevelBar as _TonerLevelBar,
)
from ui.policy import (
    OFFLINE_ACTIVATION_ENABLED as OFFLINE_ACTIVATION_ENABLED,
)
from ui.reports.export_dialog import (
    ReportExportPeriodDialog as ReportExportPeriodDialog,
)
from ui.reports.page import (
    CloudReportsExportData as CloudReportsExportData,
)
from ui.reports.page import (
    PageHistoryV5 as PageHistoryV5,
)
from ui.reports.page import (
    export_cloud_reports_xlsx as export_cloud_reports_xlsx,
)
from ui.reports.page import (
    suggested_cloud_reports_filename as suggested_cloud_reports_filename,
)
from ui.settings.billing_audit import (
    BillingAuditDetailDialog as BillingAuditDetailDialog,
)
from ui.settings.billing_audit import (
    PageBillingAudit as PageBillingAudit,
)
from ui.settings.billing_audit import (
    _load_billing_audit_view as _load_billing_audit_view,
)
from ui.settings.billing_audit import (
    _pretty_audit_json as _pretty_audit_json,
)
from ui.settings.billing_audit import (
    audit_row_detail_text as audit_row_detail_text,
)
from ui.settings.controls import (
    ScheduleTimeRangeEditor as ScheduleTimeRangeEditor,
)
from ui.settings.controls import (
    WebAccessCodeDialog as WebAccessCodeDialog,
)
from ui.settings.controls import (
    WeekdaySelector as WeekdaySelector,
)
from ui.settings.fleet import (
    PageFleetSettings as PageFleetSettings,
)
from ui.settings.page import (
    PageSettingsV5 as PageSettingsV5,
)
from ui.setup.controls import (
    SetupDeviceStatusDelegate as SetupDeviceStatusDelegate,
)
from ui.setup.controls import (
    WizardComboBox as WizardComboBox,
)
from ui.setup.legacy_import import (
    LegacyHistoryImportDialog as LegacyHistoryImportDialog,
)
from ui.setup.wizard import (
    SetupWizardV5 as SetupWizardV5,
)
from ui.setup.workers import (
    DeviceTestResult as DeviceTestResult,
)
from ui.setup.workers import (
    DeviceTestWorker as DeviceTestWorker,
)
from ui.setup.workers import (
    EnrollmentCommitWorker as EnrollmentCommitWorker,
)
from ui.setup.workers import (
    NetworkDiscoveryWorker as NetworkDiscoveryWorker,
)
from ui.setup.workers import (
    SecondaryPeerDiscoveryWorker as SecondaryPeerDiscoveryWorker,
)
from ui.setup.workers import (
    SecondarySnapshotWorker as SecondarySnapshotWorker,
)
from ui.setup.workers import (
    SetupConnectivityWorker as SetupConnectivityWorker,
)
