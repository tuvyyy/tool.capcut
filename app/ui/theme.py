from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication


THEMES = {
    'Light': dict(
        stage='#edf1f7',
        surface='#ffffff',
        line='#dbe2ee',
        row_line='#edf0f6',
        line_strong='#cbd5e1',
        ink='#17233d',
        muted='#536581',
        alt='#f8faff',
        header='#f1f4fa',
        hover='#eff3fc',
        selected='#e9edff',
        selected_border='#bdc8fb',
        running_bg='#eef2ff',
        accent='#4649d7',
        accent_hover='#383ab8',
        onaccent='#ffffff',
        danger='#dc2626',
        danger_bg='#fef2f2',
        danger_border='#fecaca',
        warn='#b45309',
        mark='#fffbeb',
        warn_border='#fde68a',
        teal='#047858',
        success_bg='#ecfdf5',
        success_border='#a7f3d0',
        chrome='#111d36',
        chrome_end='#252c59',
        chrome_border='#303b64',
        chrome_text='#f6f8ff',
        chrome_muted='#c1cbe1',
        chrome_hover='#36416b',
        chrome_selected='#414a79',
        badge_bg='#eef0ff',
        badge_fg='#383bb0',
        badge_border='#cbd1fc',
        selection_bar='#edf1ff',
        pro_bg='#f5f3ff',
        pro_fg='#7c3aed',
        pro_border='#ddd6fe',
        free_bg='#f1f5f9',
        free_fg='#334155',
        free_border='#e2e8f0',
        neutral_bg='#f8fafc',
        neutral_fg='#64748b',
        neutral_border='#e2e8f0',
    ),
    'Dark': dict(
        stage='#0d1323',
        surface='#141d31',
        line='#29354d',
        row_line='#202c43',
        line_strong='#43516d',
        ink='#f1f5f9',
        muted='#94a3b8',
        alt='#172238',
        header='#1a253b',
        hover='#202e49',
        selected='#262f55',
        selected_border='#5665b5',
        running_bg='#242f54',
        accent='#515be1',
        accent_hover='#414bc4',
        onaccent='#ffffff',
        danger='#f87171',
        danger_bg='#2c161d',
        danger_border='#7f1d1d',
        warn='#fbbf24',
        mark='#2b2214',
        warn_border='#78350f',
        teal='#34d399',
        success_bg='#0f2e26',
        success_border='#115e59',
        chrome='#131d36',
        chrome_end='#282e58',
        chrome_border='#38456e',
        chrome_text='#f6f8ff',
        chrome_muted='#c1cbe1',
        chrome_hover='#35406a',
        chrome_selected='#414b7d',
        badge_bg='#252e53',
        badge_fg='#bbcafb',
        badge_border='#4e5ead',
        selection_bar='#1e2847',
        pro_bg='#2e1a47',
        pro_fg='#d8b4fe',
        pro_border='#6d28d9',
        free_bg='#1e293b',
        free_fg='#cbd5e1',
        free_border='#334155',
        neutral_bg='#182336',
        neutral_fg='#94a3b8',
        neutral_border='#27364f',
    ),
}


def apply_theme(name):
    colors = THEMES[name]
    app = QApplication.instance()
    app.setStyle('Fusion')
    font = QFont('Segoe UI')
    font.setPixelSize(13)
    app.setFont(font)
    palette = QPalette()
    roles = {
        'Window': 'stage',
        'WindowText': 'ink',
        'Base': 'surface',
        'AlternateBase': 'alt',
        'Text': 'ink',
        'Button': 'surface',
        'ButtonText': 'ink',
        'Highlight': 'selected',
        'HighlightedText': 'ink',
        'PlaceholderText': 'muted',
        'ToolTipBase': 'surface',
        'ToolTipText': 'ink',
    }
    for role, key in roles.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(colors[key]))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors['muted']))
    app.setPalette(palette)

    qss = '''
        QMainWindow, QDialog, QWidget#stage { background: $stage; }

        /* Top bar */
        QFrame#top {
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 $chrome, stop:1 $chrome_end);
            border: 1px solid $chrome_border;
            border-radius: 12px;
        }
        QLabel#brand {
            color: $chrome_text;
            font-size: 21px;
            font-weight: 700;
        }
        QFrame#top QPushButton[ghost="true"] { color: $chrome_muted; }
        QFrame#top QPushButton[ghost="true"]:hover,
        QFrame#top QPushButton[ghost="true"]:focus {
            background: $chrome_hover;
            color: $chrome_text;
        }
        QFrame#top QPushButton[ghost="true"]:checked { background: $chrome_selected; color: $chrome_text; }
        QToolButton#version {
            background: $chrome_hover;
            color: $chrome_text;
            padding: 3px 7px;
            border: 1px solid $chrome_selected;
            border-radius: 6px;
            font-size: 11px;
            font-weight: 700;
        }
        QToolButton#version:hover, QToolButton#version:focus { background: $chrome_selected; }
        QLabel#topStatus {
            color: #b1f1d5;
            background: #223f43;
            padding: 4px 10px;
            border-radius: 7px;
            font-size: 12px;
            font-weight: 600;
        }
        QLabel#topStatus[tone="busy"] {
            color: #dae4ff;
            background: $chrome_hover;
        }
        QLabel#topStatus[tone="danger"] {
            color: #ffd9dd;
            background: #59333f;
        }

        /* Typography */
        QLabel#sectionTitle { font-size: 17px; font-weight: 700; color: $ink; }
        QLabel#cardTitle { font-size: 12px; font-weight: 600; color: $muted; }
        QLabel#statValue { font-size: 27px; font-weight: 700; color: $ink; }
        QLabel#statValue[tone="success"] { color: $teal; }
        QLabel#statValue[tone="attention"] { color: $warn; }
        QLabel#statSub { font-size: 12px; color: $muted; }
        QLabel#muted { color: $muted; font-size: 12px; }
        QLabel#bodyValue { color: $ink; font-size: 13px; font-weight: 500; }
        QLabel#pill {
            background: $alt;
            color: $ink;
            border: 1px solid $line;
            border-radius: 8px;
            padding: 2px 9px;
            font-size: 11px;
            font-weight: 600;
        }
        QLabel#pill[tone="success"] { background: $success_bg; color: $teal; border-color: transparent; }
        QLabel#pill[tone="warn"] { background: $mark; color: $warn; border-color: $warn_border; }
        QLabel#pill[tone="danger"] { background: $danger_bg; color: $danger; border-color: $danger_border; }
        QLabel#pill[tone="accent"] { background: $badge_bg; color: $badge_fg; border-color: transparent; }

        QLabel#warning {
            color: $warn;
            background: $mark;
            border: 1px solid $warn_border;
            border-radius: 8px;
            padding: 7px 10px;
            font-size: 12px;
            font-weight: 600;
        }
        QLabel#warningStrip {
            background: $danger_bg;
            color: $danger;
            border: 1px solid $danger_border;
            border-radius: 8px;
            padding: 7px 12px;
            font-size: 12px;
            font-weight: 600;
        }

        /* Cards & Containers */
        QFrame#kpiCard, QFrame#surfaceCard, QFrame#workflow, QFrame#empty, QFrame#logCard {
            background: $surface;
            border: 1px solid $line;
            border-radius: 12px;
        }
        QFrame#kpiCard[tone="accounts"] { border-top: 3px solid $accent; }
        QFrame#kpiCard[tone="offers"] { border-top: 3px solid $teal; }
        QFrame#kpiCard[tone="payments"] { border-top: 3px solid $pro_fg; }
        QFrame#kpiCard[tone="budget"] { border-top: 3px solid $warn; }
        QFrame#strip {
            background: $surface;
            border: 1px solid $line;
            border-radius: 10px;
        }
        QFrame#selectionBar {
            background: $selection_bar;
            border: 1px solid $selected_border;
            border-radius: 9px;
        }
        QFrame#selectionBar QPushButton {
            padding: 4px 7px;
            min-height: 18px;
        }
        QFrame#drawerCard {
            background: $alt;
            border: 1px solid $line;
            border-radius: 10px;
        }
        QWidget#drawer {
            background: $surface;
            border-left: 1px solid $line_strong;
            border-top: 1px solid $line;
            border-bottom: 1px solid $line;
            border-top-left-radius: 14px;
            border-bottom-left-radius: 14px;
        }

        /* Slim Guided Workflow */
        QLabel#workflowStep {
            color: transparent;
            background: $line;
            border-radius: 3px;
            min-height: 5px;
            max-height: 5px;
            padding: 0px;
        }
        QLabel#workflowStep[phase="current"] { background: $accent; }
        QLabel#workflowStep[phase="passed"] { background: $teal; }
        QLabel#workflowStep[phase="unconfirmed"] { background: $warn; }
        QLabel#workflowStage {
            color: $badge_fg;
            background: $badge_bg;
            border-radius: 7px;
            padding: 3px 10px;
            font-size: 12px;
            font-weight: 700;
        }
        QLabel#workflowMessage { color: $ink; font-size: 13px; font-weight: 500; }
        QLabel#emptyTitle { font-size: 20px; font-weight: 700; color: $ink; }

        /* Buttons */
        QPushButton {
            background: $surface;
            color: $ink;
            border: 1px solid $line;
            border-radius: 8px;
            padding: 5px 12px;
            min-height: 24px;
            font-weight: 500;
        }
        QPushButton:hover { background: $hover; border-color: $line_strong; }
        QPushButton:pressed { background: $selected; border-color: $accent; }
        QPushButton:focus { border-color: $accent; }
        QPushButton:disabled { background: $alt; color: $muted; border-color: $line; }

        QPushButton[primary="true"]:enabled {
            background: $accent;
            color: $onaccent;
            border-color: $accent;
            font-weight: 600;
        }
        QPushButton[primary="true"]:hover:enabled {
            background: $accent_hover;
            border-color: $accent_hover;
        }
        QPushButton[ghost="true"] {
            background: transparent;
            border-color: transparent;
            color: $muted;
            font-weight: 600;
            padding: 5px 10px;
        }
        QPushButton[ghost="true"]:hover {
            background: $hover;
            color: $ink;
            border-color: transparent;
        }
        QPushButton[ghost="true"]:checked {
            background: $badge_bg;
            color: $badge_fg;
        }
        QPushButton#emergency:enabled {
            color: $danger;
            background: $danger_bg;
            border-color: $danger_border;
            font-weight: 600;
        }
        QPushButton#emergency:hover:enabled {
            border-color: $danger;
        }

        /* Inputs */
        QLineEdit, QComboBox, QSpinBox {
            background: $surface;
            color: $ink;
            border: 1px solid $line;
            border-radius: 8px;
            padding: 4px 10px;
            min-height: 26px;
        }
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
            border-color: $accent;
        }
        QLineEdit[role="search"] { background: $alt; }
        QAbstractSpinBox QLineEdit {
            border: none;
            padding: 0;
            min-height: 0;
            background: transparent;
        }
        QCheckBox { spacing: 7px; color: $ink; }
        QCheckBox::indicator {
            width: 16px;
            height: 16px;
        }

        /* Table */
        QTableView {
            background: $surface;
            border: 1px solid $line;
            border-radius: 10px;
            selection-background-color: $selected;
            selection-color: $ink;
            alternate-background-color: $alt;
            outline: none;
        }
        QTableView::item {
            padding: 4px 10px;
            border: none;
        }
        QTableView::item:selected {
            background: $selected;
            color: $ink;
        }
        QHeaderView {
            background: $header;
            border: none;
            border-top-left-radius: 9px;
            border-top-right-radius: 9px;
        }
        QHeaderView::section {
            background: $header;
            color: $muted;
            border: none;
            border-bottom: 1px solid $line;
            padding: 9px 10px;
            font-size: 11px;
            font-weight: 700;
            text-align: left;
        }
        QHeaderView::section:hover {
            color: $ink;
            background: $hover;
        }

        /* Menus & Progress & Splitter */
        QMenu {
            background: $surface;
            color: $ink;
            border: 1px solid $line_strong;
            border-radius: 8px;
            padding: 4px;
        }
        QMenu::item {
            padding: 6px 14px;
            border-radius: 5px;
        }
        QMenu::item:selected {
            background: $selected;
            color: $ink;
        }
        QProgressBar {
            border: none;
            height: 6px;
            background: $line;
            border-radius: 3px;
        }
        QProgressBar::chunk {
            background: $accent;
            border-radius: 3px;
        }
        QSplitter::handle { background: transparent; }
        QSplitter::handle:hover { background: $selected_border; border-radius: 2px; }

        /* Modern Scrollbars */
        QScrollBar:vertical {
            background: transparent;
            width: 8px;
            margin: 2px;
        }
        QScrollBar::handle:vertical {
            background: $line_strong;
            border-radius: 4px;
            min-height: 28px;
        }
        QScrollBar::handle:vertical:hover { background: $muted; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
            background: transparent;
            height: 0;
        }
        QScrollBar:horizontal {
            background: transparent;
            height: 8px;
            margin: 2px;
        }
        QScrollBar::handle:horizontal {
            background: $line_strong;
            border-radius: 4px;
            min-width: 28px;
        }
        QScrollBar::handle:horizontal:hover { background: $muted; }
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
        QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
            background: transparent;
            width: 0;
        }
    '''
    for key in sorted(colors, key=len, reverse=True):
        qss = qss.replace(f'${key}', colors[key])
    app.setStyleSheet(qss)
    return colors
