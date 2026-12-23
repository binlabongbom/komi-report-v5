"""Scoped settings presentation rules. Builders receive values, never widgets."""

from . import tokens

ADVANCED_HEADING = "color:#193A59; font-weight:700; font-size:12pt; background:transparent;"
ADVANCED_STATUS = (
    "background:#EFF6FC; color:#174A73; border:1px solid #D7E7F5; "
    "border-radius:7px; padding:8px 12px; font-weight:600;"
)


ADVANCED_TOOLS = """
QFrame#tool_menu { background:#F5F8FC; border:0; border-right:1px solid #D8E3EE; }
QFrame#tool_divider { background:#D8E3EE; border:0; }
QWidget#tool_body { background:white; }
QLabel#tool_group { color:#58708A; font-weight:600; font-size:10pt; padding:0 10px; }
QLabel#tool_title { color:#102A43; font-size:15pt; font-weight:700; }
QFrame#tool_menu QToolButton {
    color:#253F59; border:1px solid transparent; border-radius:7px;
    background:transparent; font-size:11pt; padding:6px 10px; text-align:left;
}
QFrame#tool_menu QToolButton:hover { background:#E8EFF7; }
QFrame#tool_menu QToolButton:checked { background:#DCECFB; color:#075A98; font-weight:700; }
QFrame#tool_menu QToolButton:focus { border-color:#66A5D6; }
QFrame#tool_menu QToolButton#reset_tool { color:#A32B38; }
QFrame#tool_menu QToolButton#reset_tool:hover, QFrame#tool_menu QToolButton#reset_tool:checked {
    background:#FDE9EA; color:#A1232F;
}
"""

ADVANCED_FORM = """
QFrame#card, QFrame#settings_database_review, QWidget#approved_update_panel {
    border:0; background:transparent;
}
QLabel { color:#334E68; background:transparent; }
QPushButton { font-size:11pt; padding:5px 10px; }
QToolButton { color:#126397; background:transparent; border:0; padding:4px 0; }
QToolButton:focus { background:#EAF4FF; }
"""


def review_panel_qss(name):
    return f'''QWidget#{name} {{ background:white; border:1px solid #D9E2EA; border-radius:8px; }}
QWidget#{name} QLabel {{ background:transparent; border:0; color:#334155; }}
QWidget#{name} QToolButton {{ color:#1677C8; background:transparent; border:0; padding:5px; }}
QWidget#{name} QToolButton:focus {{ border:1px solid #1677C8; }}'''


def review_action_qss():
    return '''QPushButton { background:white; color:#123262; border:1px solid #D9E2EA;
border-radius:6px; padding:7px 12px; min-height:26px; }
QPushButton:hover { background:#EEF5FB; border-color:#1677C8; }
QPushButton:focus { border-color:#1677C8; }
QPushButton:disabled { background:#F1F4F7; color:#66788A; }'''


def settings_font(family: str) -> str:
    # Keep the rest of the app on its default font; retain the Settings
    # controls' existing font sizes and weights.
    return f'PageSettingsV5, PageSettingsV5 QWidget {{ font-family: "{family}"; }}'

SETTINGS_B_IMPORT_PARSER = (
    "QPushButton { background: #EFF6FF !important; color: #2563EB !important; border: 1.5px "
    "solid #BFDBFE !important; border-radius: 8px; padding: 8px 18px; font-weight: 600; } "
    "QPushButton:hover { background: #2563EB !important; color: white !important; "
    "border-color: #2563EB !important; }"
)


SETTINGS_V5_DB_MIGRATION_NOTE = (
    "background:#FFF4E5;color:#8A4B08;border:1px solid #F4C98B;border-radius:6px;padding:8px 10px;"
)


SETTINGS_B_OPEN_IMPORTED = (
    "QPushButton { background: white !important; color: #0F172A !important; border: 1.5px "
    "solid #E2E8F0 !important; border-radius: 8px; padding: 7px 16px; font-weight: 600; } "
    "QPushButton:hover { background: #16A34A !important; color: white !important; "
    "border-color: #16A34A !important; }"
)


def settings_runtime_info() -> str:
    return f"color:{tokens.C_TEXT2};background:#F1F5F9;border:1px solid #D6E0EA;border-radius:6px;padding:9px 11px;"


def settings_pwd_edit() -> str:
    return f"QLineEdit {{ border:1px solid {tokens.C_BORDER}; border-radius:6px; padding:4px 10px; color:{tokens.C_TEXT}; }}"


def settings_btn_cancel() -> str:
    return f"QPushButton {{ background:{tokens.C_BORDER}; color:{tokens.C_TEXT2}; border:none; border-radius:6px; padding:4px 14px; }}"


def settings_btn_ok() -> str:
    return f"QPushButton {{ background:{tokens.C_ACCENT}; color:white; border:none; border-radius:6px; padding:4px 14px; }}QPushButton:hover {{ background:#1E3A8A; }}"


SETTINGS_MAINTENANCE_ROW = (
    "QFrame#maintenance_action_row{background:#F8FAFC;border:1px solid "
    "#D6E0EA;border-radius:7px;} QLabel{background:transparent;border:none;}"
)


FLEET_SETTINGS_HEADER = "QFrame#settings_header{background:transparent;border:none;} QLabel{border:none;}"


FLEET_SETTINGS_OFFLINE_LICENSE_SUMMARY = (
    "color:#52677D;background:#F8FAFC;border:1px solid #D6E0EA;border-radius:6px;padding:8px 10px;"
)


FLEET_SETTINGS_BILLING_IMPACT = (
    "color:#75510A;background:#FFF7E8;border:1px solid #F2C879;border-radius:6px;padding:8px 10px;"
)


FLEET_SETTINGS_SCHEDULE_EDITOR = "QFrame#schedule_editor{background:#F8FAFC;border:none;}"


FLEET_SETTINGS_STAFF_LABEL = "color:#334155;font-weight:700;border:none;margin-top:4px;"


FLEET_SETTINGS_SUPPORT_DETAILS = (
    "QFrame#settings_support_details{background:#F8FAFC;border:1px solid "
    "#D6E0EA;border-radius:8px;} QLabel{background:transparent;border:none;}"
)


FLEET_SETTINGS_TASK_CARD_SHELL = (
    "QFrame#settings_task_card{background:#FFFFFF;border:1px solid "
    "#D6E0EA;border-radius:10px;} QLabel{background:transparent;border:none;}"
)


def fleet_settings_editor(key) -> str:
    return f"QFrame#settings_editor_{key}{{background:#F8FAFC;border:1px solid #D6E0EA;border-radius:8px;}} QLabel{{background:transparent;}}"


FLEET_SETTINGS_FIELD = "QWidget#settings_field{border:none;background:transparent;}"


FLEET_SETTINGS_REMOVE = "QPushButton{padding:0;font-size:14px;}"


FLEET_SETTINGS_AUTOSTART_STATUS = (
    "color:#16875D;background:#EDF8F2;border:1px solid #B8DFC9;border-radius:5px;padding:7px 9px;"
)


FLEET_SETTINGS_AUTOSTART_STATUS_WARNING = (
    "color:#8A4B08;background:#FFF4E5;border:1px solid #F4C98B;border-radius:5px;padding:7px 9px;"
)


FLEET_SETTINGS_AUTOSTART_STATUS_INACTIVE = (
    "color:#64748B;background:#F8FAFC;border:1px solid #D6E0EA;border-radius:5px;padding:7px 9px;"
)


BUILD_NETWORK_SETTINGS_WEB_SERVICE_CARD = (
    "QFrame#web_service_settings{background:#F8FAFC;border:1px solid #D6E0EA;border-radius:8px;}"
)


BUILD_NETWORK_SETTINGS_WEB_SERVICE_URL = (
    "color:#123262;background:#FFFFFF;border:1px solid #C9D8E6;border-radius:6px;padding:7px 9px;font-weight:700;"
)


BUILD_NETWORK_SETTINGS_WEB_ADVANCED_TOGGLE = "QToolButton{border:none;color:#64748B;padding:4px 0;}"


BUILD_NETWORK_SETTINGS_WEB_SECURITY = (
    "QFrame#web_security{background:#F8FAFC;border:1px solid #D6E0EA;border-radius:8px;}"
)


BUILD_NETWORK_SETTINGS_PEER_SYNC = (
    "QFrame#peer_sync_authorization{background:#F8FAFC;border:1px solid #D6E0EA;border-radius:8px;}"
)

DISCLOSURE_CARD = (
    "QFrame#settings_disclosure{background:white;border:1px solid #D6E0EA;border-radius:8px;}"
    "QFrame#settings_disclosure > QToolButton{color:#213A59;background:transparent;"
    "border:1px solid transparent;padding:7px 8px;font-weight:700;text-align:left;}"
    "QFrame#settings_disclosure > QToolButton:hover{background:#EAF2FA;border-radius:5px;}"
    "QFrame#settings_disclosure > QToolButton:focus{border-color:#2778BA;border-radius:5px;}"
)


def transparent_editor(object_name: str) -> str:
    return "QFrame#" + object_name + "{background:transparent;border:none;}"


PIPELINE_LOG_SCHEDULE_CARD = (
    "QFrame#schedule_timeline_card{background:white;border:1px solid "
    "#D6E0EA;border-radius:8px;}QLabel{background:transparent;border:none;}"
)


PIPELINE_LOG_SCHEDULE_BAND = "QFrame#schedule_timeline_band{background:transparent;border:none;}"


PIPELINE_LOG_LIVE_DETAIL = "background:#F8FAFC;border:1px solid #D6E0EA;border-radius:6px;padding:7px;color:#334155;"


PIPELINE_LOG_SECTION = (
    "QFrame#sync_technical_section{background:white;border:1px solid "
    "#D6E0EA;border-radius:8px;}QLabel{background:transparent;border:none;}"
)


WEB_ACCESS_CODE_DIALOG_ERROR = (
    "color:#B42318;background:#FEF3F2;border:1px solid #F2B8B5;border-radius:6px;padding:8px 10px;"
)


PIPELINE_LOG_REFRESH_STATUS = (
    "QFrame{background:white;border:1px solid #D6E0EA;border-radius:8px;}QLabel{background:transparent;border:none;}"
)


def pipeline_log_segment(background, border) -> str:
    return f"QFrame{{background:{background};border:1px solid {border};border-radius:5px;}}QLabel{{background:transparent;border:none;}}"


WEEKDAY_SELECTOR_BOX = "QCheckBox{font-size:11px;spacing:2px;padding:0;}"


REFRESH_STATUS_STYLE = "background:#FFF4E5;color:#8A4B08;border:1px solid #F4C98B;padding:11px 13px;font-weight:700;"


REFRESH_STATUS_STYLE_INACTIVE = (
    "background:#EEF6F9;color:#245268;border:1px solid #C9DFE8;padding:11px 13px;font-weight:700;"
)


REFRESH_STATUS_STYLE_SUCCESS = (
    "background:#EDF8F2;color:#16875D;border:1px solid #B8DFC9;padding:11px 13px;font-weight:700;"
)


def detail_warning(warning: bool) -> str:
    return (
        "color:#8A4B08;background:#FFF7E8;border:1px solid #F2C879;border-radius:7px;padding:8px 10px;"
        if warning
        else "color:#52677D;border:none;"
    )

DATABASE_DIVIDER = "background:#DFE7EF; border:0;"
