"""Application defaults and compatibility exports for existing source integrations.

New presentation code imports ui.styles; visual tokens are defined there only.
"""

from komi_version import APP_VERSION
from runtime_config import RUNTIME_SETTINGS
from ui.styles.application import build_qss as build_qss
from ui.styles.navigation import page_tabs_qss as page_tabs_qss
from ui.styles.overview import build_overview_qss as build_overview_qss
from ui.styles.tokens import (
    BUTTON_HEIGHT as BUTTON_HEIGHT,
)
from ui.styles.tokens import (
    BUTTON_ICON_SIZE as BUTTON_ICON_SIZE,
)
from ui.styles.tokens import (
    BUTTON_LARGE_HEIGHT as BUTTON_LARGE_HEIGHT,
)
from ui.styles.tokens import (
    BUTTON_LINK_HEIGHT as BUTTON_LINK_HEIGHT,
)
from ui.styles.tokens import (
    BUTTON_MOTION_MS as BUTTON_MOTION_MS,
)
from ui.styles.tokens import (
    BUTTON_RADIUS as BUTTON_RADIUS,
)
from ui.styles.tokens import (
    C_ACCENT as C_ACCENT,
)
from ui.styles.tokens import (
    C_BG as C_BG,
)
from ui.styles.tokens import (
    C_BORDER as C_BORDER,
)
from ui.styles.tokens import (
    C_CARD as C_CARD,
)
from ui.styles.tokens import (
    C_EMPTY_BG as C_EMPTY_BG,
)
from ui.styles.tokens import (
    C_GREEN as C_GREEN,
)
from ui.styles.tokens import (
    C_MUTED_TEXT as C_MUTED_TEXT,
)
from ui.styles.tokens import (
    C_ORANGE as C_ORANGE,
)
from ui.styles.tokens import (
    C_PURPLE as C_PURPLE,
)
from ui.styles.tokens import (
    C_RED as C_RED,
)
from ui.styles.tokens import (
    C_SB_H as C_SB_H,
)
from ui.styles.tokens import (
    C_SECTION_TEXT as C_SECTION_TEXT,
)
from ui.styles.tokens import (
    C_SIDEBAR as C_SIDEBAR,
)
from ui.styles.tokens import (
    C_STATUS_OFFLINE as C_STATUS_OFFLINE,
)
from ui.styles.tokens import (
    C_STATUS_ONLINE as C_STATUS_ONLINE,
)
from ui.styles.tokens import (
    C_STATUS_PENDING as C_STATUS_PENDING,
)
from ui.styles.tokens import (
    C_TABLE_ALT as C_TABLE_ALT,
)
from ui.styles.tokens import (
    C_TABLE_BORDER as C_TABLE_BORDER,
)
from ui.styles.tokens import (
    C_TABLE_HEADER as C_TABLE_HEADER,
)
from ui.styles.tokens import (
    C_TABLE_HEADER_TEXT as C_TABLE_HEADER_TEXT,
)
from ui.styles.tokens import (
    C_TABLE_SELECTED as C_TABLE_SELECTED,
)
from ui.styles.tokens import (
    C_TEXT as C_TEXT,
)
from ui.styles.tokens import (
    C_TEXT2 as C_TEXT2,
)
from ui.styles.tokens import (
    C_TEXT3 as C_TEXT3,
)
from ui.styles.tokens import (
    C_TONER_BORDER as C_TONER_BORDER,
)
from ui.styles.tokens import (
    C_TONER_C as C_TONER_C,
)
from ui.styles.tokens import (
    C_TONER_K as C_TONER_K,
)
from ui.styles.tokens import (
    C_TONER_M as C_TONER_M,
)
from ui.styles.tokens import (
    C_TONER_TRACK as C_TONER_TRACK,
)
from ui.styles.tokens import (
    C_TONER_Y as C_TONER_Y,
)
from ui.styles.tokens import (
    C_YELLOW as C_YELLOW,
)
from ui.styles.tokens import (
    DEFAULT_FONT_NAME as DEFAULT_FONT_NAME,
)
from ui.styles.tokens import (
    DEFAULT_FONT_SIZE as DEFAULT_FONT_SIZE,
)
from ui.styles.tokens import (
    F_2XL as F_2XL,
)
from ui.styles.tokens import (
    F_LG as F_LG,
)
from ui.styles.tokens import (
    F_MD as F_MD,
)
from ui.styles.tokens import (
    F_NUM as F_NUM,
)
from ui.styles.tokens import (
    F_SM as F_SM,
)
from ui.styles.tokens import (
    F_XL as F_XL,
)
from ui.styles.tokens import (
    F_XS as F_XS,
)
from ui.styles.tokens import (
    GRAPH_AXIS_LABEL_SIZE as GRAPH_AXIS_LABEL_SIZE,
)
from ui.styles.tokens import (
    GRAPH_BAR_WIDTH as GRAPH_BAR_WIDTH,
)
from ui.styles.tokens import (
    GRAPH_BG_COLOR as GRAPH_BG_COLOR,
)
from ui.styles.tokens import (
    GRAPH_COLORS_MACHINE as GRAPH_COLORS_MACHINE,
)
from ui.styles.tokens import (
    GRAPH_COLORS_TYPE as GRAPH_COLORS_TYPE,
)
from ui.styles.tokens import (
    GRAPH_GRID_ALPHA as GRAPH_GRID_ALPHA,
)
from ui.styles.tokens import (
    GRAPH_TITLE_SIZE as GRAPH_TITLE_SIZE,
)
from ui.styles.tokens import (
    GRAPH_TOOLTIP_BG as GRAPH_TOOLTIP_BG,
)
from ui.styles.tokens import (
    GRAPH_TOOLTIP_COLOR as GRAPH_TOOLTIP_COLOR,
)
from ui.styles.tokens import (
    GRAPH_TOOLTIP_SIZE as GRAPH_TOOLTIP_SIZE,
)
from ui.styles.tokens import (
    GRAPH_VALUE_SIZE as GRAPH_VALUE_SIZE,
)
from ui.styles.tokens import (
    IS_MACOS as IS_MACOS,
)
from ui.styles.tokens import (
    IS_WINDOWS as IS_WINDOWS,
)
from ui.styles.tokens import (
    LOGO_MARGIN_BOTTOM as LOGO_MARGIN_BOTTOM,
)
from ui.styles.tokens import (
    LOGO_SCALED_WIDTH as LOGO_SCALED_WIDTH,
)
from ui.styles.tokens import (
    MONO_FONT_FAMILY as MONO_FONT_FAMILY,
)
from ui.styles.tokens import (
    NAV_BUTTON_HEIGHT as NAV_BUTTON_HEIGHT,
)
from ui.styles.tokens import (
    PAGE_OVERVIEW_MARGIN_B as PAGE_OVERVIEW_MARGIN_B,
)
from ui.styles.tokens import (
    PAGE_OVERVIEW_MARGIN_L as PAGE_OVERVIEW_MARGIN_L,
)
from ui.styles.tokens import (
    PAGE_OVERVIEW_MARGIN_R as PAGE_OVERVIEW_MARGIN_R,
)
from ui.styles.tokens import (
    PAGE_OVERVIEW_MARGIN_T as PAGE_OVERVIEW_MARGIN_T,
)
from ui.styles.tokens import (
    QSS_FONT_FAMILY as QSS_FONT_FAMILY,
)
from ui.styles.tokens import (
    SIDEBAR_MARGIN_BOTTOM as SIDEBAR_MARGIN_BOTTOM,
)
from ui.styles.tokens import (
    SIDEBAR_MARGIN_LEFT as SIDEBAR_MARGIN_LEFT,
)
from ui.styles.tokens import (
    SIDEBAR_MARGIN_RIGHT as SIDEBAR_MARGIN_RIGHT,
)
from ui.styles.tokens import (
    SIDEBAR_MARGIN_TOP as SIDEBAR_MARGIN_TOP,
)
from ui.styles.tokens import (
    SIDEBAR_SPACING as SIDEBAR_SPACING,
)
from ui.styles.tokens import (
    SIDEBAR_WIDTH as SIDEBAR_WIDTH,
)
from ui.styles.tokens import (
    SLOT_COLORS as SLOT_COLORS,
)
from ui.styles.tokens import (
    SLOT_LIGHT as SLOT_LIGHT,
)
from ui.styles.tokens import (
    STATUS_PADDING as STATUS_PADDING,
)
from ui.styles.tokens import (
    UI_FONT_FAMILY as UI_FONT_FAMILY,
)
from ui.styles.tokens import (
    WINDOW_DEFAULT_HEIGHT as WINDOW_DEFAULT_HEIGHT,
)
from ui.styles.tokens import (
    WINDOW_DEFAULT_WIDTH as WINDOW_DEFAULT_WIDTH,
)
from ui.styles.tokens import (
    WINDOW_MIN_WIDTH as WINDOW_MIN_WIDTH,
)

APP_TITLE = "KOMI Report"

APP_VER   = APP_VERSION

PACKAGE_VERSION = APP_VERSION

DB_PATH  = RUNTIME_SETTINGS.db_path

MAX_HIST = 120

SLOT_NAMES  = ["เครื่อง 1", "เครื่อง 2", "เครื่อง 3"]

DEFAULT_WASTE_PCT = 2.0

DEFAULT_ADMIN_USERNAME = "administrator"

DEFAULT_SNMP_COMMUNITY = "public"

DEFAULT_BILLING_DAY = 31

DEFAULT_SETTINGS_PASSWORD = ""

DEFAULT_PRICE = {
    "a4_color": 0.00,
    "a4_bw":    0.00,
    "a3_color": 0.00,
    "a3_bw":    0.00,
}

LOGO_FILENAME = "logo.png"
