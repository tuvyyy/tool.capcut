from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication


THEMES = {
    'Light': dict(
        stage='#eef3f4',
        surface='#ffffff',
        line='#d7e2e6',
        row_line='#e8eff2',
        line_strong='#c5d4da',
        ink='#152930',
        muted='#4e6570',
        alt='#f6fafb',
        header='#edf4f6',
        hover='#edf7f6',
        selected='#e1f3f1',
        selected_border='#9fcfc8',
        running_bg='#e6f5f2',
        accent='#0f766e',
        accent_hover='#115e59',
        onaccent='#ffffff',
        danger='#c52222',
        danger_bg='#fef2f2',
        danger_border='#fecaca',
        warn='#b45309',
        mark='#fffbeb',
        warn_border='#fde68a',
        teal='#047858',
        success_bg='#ecfdf5',
        success_border='#a7f3d0',
        chrome='#11282e',
        chrome_end='#183b40',
        chrome_border='#285058',
        chrome_text='#f4fbfc',
        chrome_muted='#bed5d8',
        chrome_hover='#23464a',
        chrome_selected='#2b5356',
        badge_bg='#e1f3f1',
        badge_fg='#135e59',
        badge_border='#b5dbd5',
        selection_bar='#edf7f6',
        pro_bg='#eaf4fc',
        pro_fg='#24558a',
        pro_border='#c8dfef',
        free_bg='#f1f5f9',
        free_fg='#334155',
        free_border='#e2e8f0',
        neutral_bg='#f8fafc',
        neutral_fg='#64748b',
        neutral_border='#e2e8f0',
    ),
    'Dark': dict(
        stage='#0c171b',
        surface='#132227',
        line='#2a3e47',
        row_line='#26383e',
        line_strong='#405962',
        ink='#edf8f8',
        muted='#a5bbc1',
        alt='#17282e',
        header='#1c3037',
        hover='#203a40',
        selected='#20423e',
        selected_border='#497b77',
        running_bg='#1b3b38',
        accent='#5bd4c4',
        accent_hover='#8ce3d7',
        onaccent='#0b2926',
        danger='#f87171',
        danger_bg='#2c161d',
        danger_border='#7f1d1d',
        warn='#fbbf24',
        mark='#2b2214',
        warn_border='#78350f',
        teal='#34d399',
        success_bg='#0f2e26',
        success_border='#115e59',
        chrome='#10252a',
        chrome_end='#1c393e',
        chrome_border='#2b4c52',
        chrome_text='#f4fbfc',
        chrome_muted='#bed5d8',
        chrome_hover='#26464a',
        chrome_selected='#305458',
        badge_bg='#1c3a3b',
        badge_fg='#a1e3db',
        badge_border='#426e6c',
        selection_bar='#172f32',
        pro_bg='#1a3246',
        pro_fg='#a8d4fa',
        pro_border='#375e7f',
        free_bg='#1d2d36',
        free_fg='#c8d9df',
        free_border='#344a53',
        neutral_bg='#182a30',
        neutral_fg='#a5bbc1',
        neutral_border='#2a4148',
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
            color: $chrome_text;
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
        QLabel#workflowStep[phase="current"] { background: $pro_fg; }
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
