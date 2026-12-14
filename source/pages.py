"""Compatibility imports for pages; new code imports the owning ui module."""

from ui.pages.imports import (
    PageImport as PageImport,
)
from ui.pages.imports import (
    PreviewDialog as PreviewDialog,
)
from ui.pages.imports import (
    _NoParserMatchDialog as _NoParserMatchDialog,
)
from ui.pages.manual import (
    PageManual as PageManual,
)
from ui.pages.manual import (
    _ManualDocumentImage as _ManualDocumentImage,
)
from ui.pages.overview import (
    PageOverview as PageOverview,
)
from ui.pages.overview import (
    PageOverviewV2 as PageOverviewV2,
)
from ui.pages.overview import (
    _OverviewMetricCard as _OverviewMetricCard,
)
from ui.pages.overview import (
    _OverviewTonerBar as _OverviewTonerBar,
)
from ui.parser_editor import (
    _open_check_parser as _open_check_parser,
)
from ui.reports.legacy import (
    PageHistory as PageHistory,
)
from ui.reports.legacy import (
    _FlowLayout as _FlowLayout,
)
from ui.reports.legacy import (
    _load_pyqtgraph as _load_pyqtgraph,
)
from ui.settings.legacy import (
    PageSettings as PageSettings,
)
