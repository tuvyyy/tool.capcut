from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication


THEMES = {
    'Light': dict(stage='#f3f5f8', surface='#ffffff', line='#dbe1ea', ink='#1b293e', muted='#516079',
                  alt='#f7f8fa', header='#edf1f6', selected='#dde7f8', accent='#234b96', onaccent='#ffffff',
                  danger='#9d242f', danger_bg='#fae8ea', warn='#855019', mark='#fff0dd', teal='#16643e',
                  success_bg='#e6f4eb', chrome='#142741', chrome_text='#f7f9fe'),
    'Dark': dict(stage='#111925', surface='#1b2637', line='#344258', ink='#edf2fb', muted='#b4c0d0',
                 alt='#202e42', header='#26354c', selected='#2c486e', accent='#9bbdff', onaccent='#112540',
                 danger='#ffb9bf', danger_bg='#442832', warn='#ffd59a', mark='#3f3125', teal='#a6e4bf',
                 success_bg='#203c3a', chrome='#0d1727', chrome_text='#f7f9fe'),
}


def apply_theme(name):
    colors = THEMES[name]
    app = QApplication.instance()
    app.setStyle('Fusion')
    font = QFont('Segoe UI')
    font.setPixelSize(14)
    app.setFont(font)
    palette = QPalette()
    roles = {'Window': 'stage', 'WindowText': 'ink', 'Base': 'surface', 'AlternateBase': 'alt',
             'Text': 'ink', 'Button': 'surface', 'ButtonText': 'ink', 'Highlight': 'selected',
             'HighlightedText': 'ink', 'PlaceholderText': 'muted', 'ToolTipBase': 'surface', 'ToolTipText': 'ink'}
    for role, key in roles.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(colors[key]))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors['muted']))
    app.setPalette(palette)
    app.setStyleSheet('''
        QMainWindow, QDialog, QWidget#stage {background: $stage;}
        QFrame#top {background: $chrome; border-radius: 6px;}
        QLabel#brand {color: $chrome_text; font-size: 18px; font-weight: 700;}
        QLabel#topStatus {color: #d4e1f6;}
        QLabel#version {background: #304866; color: #f7f9fe; padding: 3px 7px; border-radius: 4px; font-weight: 600;}
        QLabel#sectionTitle {font-size: 17px; font-weight: 700;}
        QLabel#statValue {font-size: 21px; font-weight: 700;}
        QLabel#statValue[tone="success"] {color: $teal;}
        QLabel#statValue[tone="attention"] {color: $warn;}
        QLabel#muted {color: $muted;}
        QLabel#warning {color: $danger; font-weight: 600;}
        QLabel#warningStrip {background: $danger_bg; color: $danger; padding: 5px 10px;
            border-left: 3px solid $danger; font-weight: 600;}
        QLabel#workflowStep {color: $muted; background: $alt; border-radius: 4px; padding: 5px 3px; font-weight: 600;}
        QLabel#workflowStep[phase="current"] {color: $warn; background: $mark;}
        QLabel#workflowStep[phase="passed"] {color: $teal; background: $success_bg;}
        QLabel#workflowStep[phase="unconfirmed"] {color: $warn; background: $alt; border: 1px solid $line;}
        QLabel#workflowMessage {color: $ink; padding-left: 3px;}
        QLabel#emptyTitle {font-size: 23px; font-weight: 700;}
        QFrame#strip, QFrame#workflow, QFrame#empty, QWidget#drawer {background: $surface; border: 1px solid $line; border-radius: 5px;}
        QPushButton {background: $surface; color: $ink; border: 1px solid $line;
            border-radius: 5px; padding: 3px 9px; min-height: 26px;}
        QPushButton:hover {background: $header; border-color: $accent;}
        QPushButton:pressed {background: $selected;}
        QPushButton:disabled {background: $alt; color: $muted; border-color: $line;}
        QPushButton[primary="true"]:enabled {background: $accent; color: $onaccent; border-color: $accent; font-weight: 600;}
        QPushButton#emergency:enabled {color: $danger; border-color: $danger; font-weight: 600;}
        QLineEdit {min-height: 28px;}
        QAbstractSpinBox QLineEdit {min-height: 0;}
        QComboBox {min-height: 29px;}
        QTableView {background: $surface; border: 1px solid $line; selection-background-color: $selected;
            selection-color: $ink; alternate-background-color: $alt; gridline-color: $line;}
        QHeaderView::section {background: $header; color: $ink; border: 0; border-bottom: 1px solid $line;
            border-right: 1px solid $line; padding: 4px 5px; font-weight: 600;}
        QProgressBar {border: 1px solid $line; height: 7px; background: $alt; border-radius: 3px;}
        QProgressBar::chunk {background: $accent; border-radius: 2px;}
        QSplitter::handle {background: $stage;}
        QSplitter::handle:hover {background: $selected;}
    '''.replace('$stage', colors['stage']).replace('$surface', colors['surface'])
        .replace('$line', colors['line']).replace('$ink', colors['ink']).replace('$muted', colors['muted'])
        .replace('$alt', colors['alt']).replace('$header', colors['header']).replace('$selected', colors['selected'])
        .replace('$onaccent', colors['onaccent']).replace('$accent', colors['accent'])
        .replace('$danger_bg', colors['danger_bg']).replace('$danger', colors['danger']).replace('$mark', colors['mark'])
        .replace('$success_bg', colors['success_bg']).replace('$teal', colors['teal']).replace('$warn', colors['warn'])
        .replace('$chrome_text', colors['chrome_text']).replace('$chrome', colors['chrome']))
    return colors
