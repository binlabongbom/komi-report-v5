"""Scoped review-dialog styles using existing report tokens."""
from . import reports, tokens


def dialog_qss(object_name='historical_usage_preview'):
    root = f'QDialog#{object_name}'
    return f'''
{root} {{ background:#F3F6F8; color:{tokens.C_TEXT}; }}
{root} QWidget#copy_import_body {{ background:#F3F6F8; }}
{root} QWidget#history_preview_body {{ background:#F3F6F8; }}
{root} QLabel {{ background:transparent; border:0; }}
{root} QWidget#history_scope_controls,
{root} QWidget#history_usage_comparison,
{root} QWidget#history_evidence_card {{ background:{reports.PANEL}; border:1px solid {reports.LINE}; border-radius:8px; }}
{root} QLabel#history_preview_notice {{ color:{reports.NAVY}; font-weight:600; }}
{root} QLabel#history_usage_value {{ color:{reports.NAVY}; font-size:22pt; font-weight:600; padding:2px 0; }}
{root} QLabel#history_field_label {{ color:{reports.SLATE}; font-weight:600; }}
{root} QLineEdit, {root} QComboBox, {root} QDateEdit {{
    background:{reports.PANEL}; color:{tokens.C_TEXT}; border:1px solid {reports.LINE};
    border-radius:6px; padding:7px 10px; font-size:{tokens.F_MD}pt; min-height:26px;
}}
{root} QComboBox, {root} QDateEdit {{ padding-right:32px; }}
{root} QComboBox::drop-down, {root} QDateEdit::drop-down {{ border:0; width:28px; }}
{root} QComboBox::down-arrow, {root} QDateEdit::down-arrow {{ image:none; width:0; height:0; border:0; }}
{root} QComboBox QAbstractItemView {{ background:white; color:{tokens.C_TEXT}; border:1px solid {reports.LINE}; selection-background-color:#E8F2FB; }}
{root} QLineEdit:focus, {root} QComboBox:focus, {root} QDateEdit:focus {{ border-color:{tokens.C_ACCENT}; }}
{root} QLineEdit:disabled, {root} QComboBox:disabled, {root} QDateEdit:disabled {{ background:#F1F4F7; color:{reports.MUTED}; border-color:{reports.LINE}; }}
{root} QLineEdit[readOnly="true"] {{ background:transparent; border:0; color:{reports.SLATE}; padding:4px 0; }}
{root} QPushButton {{ background:white; color:{reports.NAVY}; border:1px solid {reports.LINE}; border-radius:6px; padding:7px 12px; min-height:26px; }}
{root} QPushButton:hover {{ background:#EEF5FB; border-color:{reports.BLUE}; }}
{root} QPushButton:focus {{ border-color:{tokens.C_ACCENT}; }}
{root} QPushButton:disabled {{ background:#F1F4F7; color:{reports.MUTED}; border-color:{reports.LINE}; }}
{root} QPushButton#history_preview_open {{ background:{reports.BLUE}; color:white; border-color:{reports.BLUE}; }}
{root} QPushButton#history_preview_open:disabled {{ background:#E6EBF0; color:{reports.MUTED}; border-color:{reports.LINE}; }}
{root} QPushButton#history_preview_open:focus {{ border-color:{reports.NAVY}; }}
{root} QToolButton {{ background:transparent; color:{reports.BLUE}; border:1px solid transparent; border-radius:4px; padding:5px; }}
{root} QToolButton:focus {{ border-color:{tokens.C_ACCENT}; }}
{root} QPlainTextEdit {{ background:white; color:{tokens.C_TEXT}; border:1px solid {reports.LINE}; border-radius:6px; padding:6px; }}
'''
