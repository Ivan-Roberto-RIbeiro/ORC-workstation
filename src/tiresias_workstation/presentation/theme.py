"""Own the workstation's light palette and shared visual language.

Screens contain layout and behavior, not independent color themes. Explicit
palette roles cover native controls, editors, popups, and disabled/inactive
states that a stylesheet alone misses. The platform QStyle, system typeface,
window decorations, scrollbars, menus, and file dialogs are retained.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication


def light_palette() -> QPalette:
    """Return a complete light palette independent of the system appearance."""
    palette = QPalette()
    colors = {
        QPalette.ColorRole.Window: "#ffffff",
        QPalette.ColorRole.WindowText: "#242426",
        QPalette.ColorRole.Base: "#ffffff",
        QPalette.ColorRole.AlternateBase: "#fafafa",
        QPalette.ColorRole.Text: "#242426",
        QPalette.ColorRole.Button: "#ffffff",
        QPalette.ColorRole.ButtonText: "#242426",
        QPalette.ColorRole.BrightText: "#ffffff",
        QPalette.ColorRole.Light: "#ffffff",
        QPalette.ColorRole.Midlight: "#f5f5f5",
        QPalette.ColorRole.Mid: "#dedee0",
        QPalette.ColorRole.Dark: "#b7b7bc",
        QPalette.ColorRole.Shadow: "#85858b",
        QPalette.ColorRole.Highlight: "#dceaff",
        QPalette.ColorRole.HighlightedText: "#242426",
        QPalette.ColorRole.Link: "#0066cc",
        QPalette.ColorRole.LinkVisited: "#6354a4",
        QPalette.ColorRole.ToolTipBase: "#fafafa",
        QPalette.ColorRole.ToolTipText: "#242426",
        QPalette.ColorRole.PlaceholderText: "#76767c",
        QPalette.ColorRole.Accent: "#007aff",
    }
    for group in (
        QPalette.ColorGroup.Active,
        QPalette.ColorGroup.Inactive,
        QPalette.ColorGroup.Disabled,
    ):
        for role, color in colors.items():
            palette.setColor(group, role, QColor(color))
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
        QPalette.ColorRole.PlaceholderText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#929298"))
    palette.setColor(
        QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, QColor("#f5f5f5")
    )
    palette.setColor(
        QPalette.ColorGroup.Inactive,
        QPalette.ColorRole.Highlight,
        QColor("#ededee"),
    )
    return palette


def apply_light_theme(app: QApplication) -> None:
    """Apply the shared appearance before constructing application windows.

    Args:
        app: GUI application owned by the entry point. Call on the UI thread.

    The color-scheme hint requests light native chrome on supported platforms.
    Explicit palette entries also protect controls when that hint is ignored.
    No replacement QStyle is installed, preserving macOS-native affordances.
    """
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setPalette(light_palette())
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
    app.setFont(font)
    app.setStyleSheet(_STYLE_SHEET)


_STYLE_SHEET = """
QWidget { color: #242426; }
QWidget:disabled { color: #929298; }
QMainWindow, QDialog, QMessageBox, #applicationShell,
#deviceDiscoveryScreen, #deviceControlScreen, #prescriptionScreen,
#audiogramFittingScreen, #boardInformationPage, #parameterPage, #mainContent {
    background: #ffffff;
}
QLabel { background: transparent; }
#pageTitle, #controlTitle, #prescriptionTitle, #fittingTitle {
    font-size: 24px; font-weight: 600;
}
#pageSubtitle, #controlSummary, #prescriptionSubtitle, #fittingSubtitle,
#resultSummary, #messageLabel, #parameterMessage, #prescriptionMessage,
#selectedPrescriptionDetails, #prescriptionProgressCount, #resultDetails,
#fittingMessage, #connectionHeaderDetails, #parameterDetails,
#compressorCurveSummary, #rawParameterHelp, #parameterEditorPrompt {
    color: #68686e; font-size: 12px;
}
#messageLabel[error="true"], #parameterMessage[error="true"],
#prescriptionMessage[error="true"], #fittingMessage[error="true"] {
    color: #b42318;
}
#selectionLabel, QLabel[role="fieldLabel"] {
    color: #68686e; font-size: 12px;
}
#selectionDetail, #selectedParameter { font-weight: 500; }
#gainLinearValue, #gainDecibelValue { font-size: 18px; font-weight: 600; }
#selectedPrescriptionTitle, #fittingCardTitle, #savedPrescriptionTitle {
    font-size: 14px; font-weight: 600;
}

#sidebar {
    background: #ffffff; border: none; border-right: 1px solid #e7e7e8;
}
#sidebarBrand { font-size: 15px; font-weight: 700; padding: 6px 10px 10px; color: #18181b; }
#sidebarSectionLabel {
    color: #18181b; font-size: 14px; font-weight: 700;
    padding: 18px 10px 4px;
}
#sidebar QPushButton {
    background: transparent; border: 1px solid transparent; border-radius: 7px;
    text-align: left; padding: 0 14px; min-height: 30px; font-weight: 400;
    color: #76767c; font-size: 13px;
}
#sidebar QPushButton:hover:enabled { background: #f3f3f5; color: #202022; }
#sidebar QPushButton[selected="true"] {
    background: #ededf0; color: #18181b; font-weight: 600;
}
#sidebar QPushButton:disabled { background: transparent; color: #b0b0b6; }
#sidebar QPushButton:focus { border-color: #80b2ed; }
#productBoundary {
    border-top: 1px solid #e4e4e5; color: #808086; font-size: 11px;
    padding: 14px 10px 4px;
}

#connectionHeader {
    background: #ffffff; border: none; border-bottom: 1px solid #e7e7e8;
}
#modeSlider {
    min-height: 32px; max-height: 32px;
}
#modeSlider::groove:horizontal {
    background: #8e8e93; height: 26px; border-radius: 13px;
}
#modeSlider::sub-page:horizontal, #modeSlider::add-page:horizontal {
    background: #8e8e93; height: 26px; border-radius: 13px;
}
#modeSlider::handle:horizontal {
    background: #ffffff; border: 2px solid #78787d;
    width: 22px; height: 22px; margin: 0 3px; border-radius: 11px;
}
#modeSlider::handle:horizontal:hover {
    background: #fafafa; border-color: #272729;
}
#modeSlider:disabled::groove:horizontal,
#modeSlider:disabled::sub-page:horizontal,
#modeSlider:disabled::add-page:horizontal {
    background: #c7c7cc;
}
#modeSlider:disabled::handle:horizontal {
    background: #f2f2f7; border-color: #aeaeb2;
}
#connectionHeaderLabel, #parameterInspectorLabel {
    color: #808086; font-size: 10px; font-weight: 600;
}
#connectionHeaderBadge {
    background: #f0f0f1; color: #68686e; border-radius: 10px;
    font-size: 11px; padding: 5px 10px; min-width: 88px;
}
#connectionHeaderBadge[connectionState="working"] {
    color: #925600; background: #fff1d6;
}
#connectionHeaderBadge[connectionState="connected"] {
    color: #237346; background: #e7f3ea;
}
#connectionHeaderBadge[connectionState="error"] {
    color: #b42318; background: #fcebea;
}

#deviceCard, #actionCard, #parameterInspector, #selectedPrescriptionCard,
#fittingCard {
    background: #ffffff; border: 1px solid #e2e2e4; border-radius: 9px;
}
#dictionaryColumnCard {
    background: #fafafa; border: 1px solid #e6e6e9; border-radius: 8px;
}
#dictionarySectionTitle {
    color: #18181b; font-size: 13px; font-weight: 700;
    padding-bottom: 4px; border-bottom: 1px solid #e4e4e7;
}
#dictionaryKeyBadge {
    background: #eef2f7; color: #1e3a5f; border: 1px solid #d5dfed;
    border-radius: 5px; padding: 3px 7px; font-size: 11px; font-weight: 600;
}
#dictionaryDescLabel {
    color: #303036; font-size: 12px;
}
#controlPages { border: none; background: #ffffff; }
#boardInformationPage { border: 1px solid #e2e2e4; border-radius: 9px; }
#compressorCurve {
    background: #ffffff; border: 1px solid #e2e2e4; border-radius: 6px;
}
#prescriptionConnectionBadge {
    background: #f3f3f4; color: #68686e; border-radius: 10px;
    font-size: 11px; padding: 5px 10px;
}

QPushButton {
    background: #ffffff; color: #303034; border: 1px solid #d8d8db;
    border-radius: 6px; min-height: 30px; padding: 0 12px; font-weight: 500;
}
QPushButton:hover { background: #f5f5f6; border-color: #c8c8cc; }
QPushButton:pressed { background: #ebebed; }
QPushButton:focus { border-color: #80b2ed; }
#scanButton, #connectButton, #autoUartButton, #loadPrescriptionButton,
#generatePrescriptionButton, #saveGeneratedPrescriptionButton,
#writeParameterButton {
    background: #272729; color: #ffffff; border-color: #272729;
}
#scanButton:hover, #connectButton:hover, #autoUartButton:hover,
#loadPrescriptionButton:hover, #generatePrescriptionButton:hover,
#saveGeneratedPrescriptionButton:hover,
#writeParameterButton:hover { background: #424244; border-color: #424244; }
#scanButton:pressed, #connectButton:pressed, #autoUartButton:pressed,
#loadPrescriptionButton:pressed, #generatePrescriptionButton:pressed,
#saveGeneratedPrescriptionButton:pressed,
#writeParameterButton:pressed { background: #161618; }
#scanButton:focus, #connectButton:focus, #autoUartButton:focus,
#loadPrescriptionButton:focus, #generatePrescriptionButton:focus,
#saveGeneratedPrescriptionButton:focus,
#writeParameterButton:focus { border-color: #80b2ed; }
QPushButton:disabled, #scanButton:disabled, #connectButton:disabled,
#autoUartButton:disabled,
#loadPrescriptionButton:disabled, #generatePrescriptionButton:disabled,
#saveGeneratedPrescriptionButton:disabled, #writeParameterButton:disabled {
    background: #f3f3f4; color: #929298; border-color: #e7e7e9;
}
#deleteSavedPrescriptionButton { color: #b42318; }
#deleteSavedPrescriptionButton:disabled { color: #929298; }

QLineEdit {
    background: #ffffff; color: #242426; border: 1px solid #d8d8db;
    border-radius: 6px; min-height: 28px; padding: 1px 8px;
    selection-background-color: #dceaff; selection-color: #242426;
}
QLineEdit:focus { border-color: #80b2ed; }
QLineEdit:disabled { background: #f7f7f8; color: #929298; border-color: #e7e7e9; }
QRadioButton { spacing: 8px; min-height: 25px; }
QRadioButton::indicator { width: 15px; height: 15px; }
/* Keep native combo-box arrows, popup behavior and platform scrollbars. */
QComboBox { min-height: 30px; padding: 0 6px; }
QComboBox QAbstractItemView {
    background: #ffffff; color: #242426;
    selection-background-color: #eaeaec; selection-color: #242426;
}
QTableView {
    background: #ffffff; alternate-background-color: #fafafa;
    color: #242426; border: 1px solid #e2e2e4; border-radius: 7px;
    gridline-color: #eeeeef; font-size: 12px;
    selection-background-color: #ededee; selection-color: #202022;
}
QTableView::item { padding: 4px 7px; border: none; }
QTableView::item:selected { background: #ededee; color: #202022; }
QTableView::item:focus { border: 1px solid #80b2ed; }
QTableView:disabled { color: #929298; background: #fafafa; }
QTableView QLineEdit { border-radius: 2px; min-height: 0; padding: 0 3px; }
QHeaderView { background: #fafafa; }
QHeaderView::section {
    background: #fafafa; color: #68686e; border: none;
    border-bottom: 1px solid #e7e7e9; padding: 7px;
    font-size: 11px; font-weight: 500;
}
QTableCornerButton::section { background: #fafafa; border: none; }
#deviceTable { border: none; }
QProgressBar {
    background: #ededee; border: none; border-radius: 3px;
    min-height: 5px; max-height: 5px;
}
QProgressBar::chunk { background: #727278; border-radius: 3px; }
QSplitter::handle { background: #ffffff; }
QSplitter::handle:hover { background: #f1f1f2; }

#libraryObjectTitle { font-size: 18px; font-weight: 600; }
#libraryMetadata { color: #68686e; font-size: 12px; }
#libraryEmptyState { color: #68686e; font-size: 14px; padding: 24px; }
#libraryObjectList {
    background: #fafafa; border: 1px solid #e7e7e8; border-radius: 8px;
    padding: 6px; outline: none;
}
#libraryObjectList::item { padding: 10px 8px; border-radius: 5px; }
#libraryObjectList::item:hover { background: #f0f0f1; }
#libraryObjectList::item:selected { background: #e8e8e8; color: #202022; }
#libraryObjectList::item:focus { border: 1px solid #80b2ed; }
#libraryInspection::pane { border: none; padding-top: 8px; }
#libraryInspection QTabBar::tab {
    background: transparent; color: #68686e; padding: 8px 12px;
    border-bottom: 2px solid transparent;
}
#libraryInspection QTabBar::tab:selected { color: #242426; border-bottom-color: #68686e; }
#newLibraryObjectButton { background: #272729; color: white; border-color: #272729; }
#newLibraryObjectButton:hover { background: #424244; }
#newLibraryObjectButton:focus { border-color: #80b2ed; }
#deleteLibraryObjectButton:enabled { color: #b42318; }
#libraryToast {
    background: #343438; color: #ffffff; border: 1px solid #535359;
    border-radius: 8px; padding: 14px; font-size: 13px;
}
#referenceObjectRole { color: #68686e; font-size: 10px; font-weight: 600; }
#boardObjectRole { color: #245a91; font-size: 10px; font-weight: 700; }
#boardTransferCard {
    background: #edf4fc; border: 1px solid #bdd2eb; border-radius: 8px;
}
#boardTransferCard QLabel { background: transparent; border: none; color: #24486e; }
#loadObjectToBoardButton { background: #285e94; color: #ffffff; border-color: #285e94; }
#loadObjectToBoardButton:hover:enabled { background: #214f7d; }
#loadObjectToBoardButton:disabled { background: #e0e9f3; color: #667d97; border-color: #c6d4e5; }
#boardTransferCard QProgressBar::chunk { background: #285e94; }
"""
