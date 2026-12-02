STYLE = """
QWidget { color: #f4e9de; font-family: 'Microsoft YaHei UI'; font-size: 13px; }
QMainWindow, QDialog, QScrollArea, #surface { background: #1a181c; }
QScrollArea { border: none; }
QFrame[card="true"] { background: #242126; border: 1px solid #403941; border-radius: 19px; }
QFrame#lampPreview { background: #2c2529; border: 1px solid #48383d; border-radius: 15px; }
QFrame#recordingOverlay { background: #29242b; border: 1px solid #54444d; border-radius: 16px; }
QFrame#recordingDot { background: #f2817a; border-radius: 4px; }
QFrame#recordingOverlay QLabel { color: #fff1e6; font-weight: 600; }
QFrame[lightingNode] { background: #242126; border: 1px solid #51444e; border-radius: 10px; }
QFrame[lightingNode="root"] { background: #372b34; border-color: #775e64; }
QFrame[lightingNode="day"] { background: #383027; border-color: #6c553c; }
QFrame[lightingNode="night"] { background: #2e293b; border-color: #615374; }
QFrame[lightingNode="result"] { background: #2e2c29; border-color: #665745; }
QLabel#lightingResult { color: #ffdeb4; font-size: 20px; font-weight: 700; }
QScrollArea#lightingHelpScroll QScrollBar:vertical { background: #242126; width: 8px; }
QScrollArea#lightingHelpScroll QScrollBar::handle:vertical { background: #78656d; min-height: 24px; border-radius: 4px; }
QScrollArea#lightingHelpScroll QScrollBar::add-line:vertical, QScrollArea#lightingHelpScroll QScrollBar::sub-line:vertical {
    height: 0px;
}
QLabel#title { font-size: 32px; font-weight: 700; color: #fff1e1; }
QLabel[heading="true"] { font-size: 18px; font-weight: 700; color: #fff0df; }
QLabel[muted="true"] { color: #c9b9b5; }
QLabel[accent="true"] { color: #f4c38a; font-weight: 700; }
QLabel#meterValue { font-size: 24px; font-weight: 700; color: #f9ddc0; }
QLabel#connectionChip { background: #2e302a; border: 1px solid #4d5141; color: #daddac;
                       border-radius: 14px; padding: 8px 14px; font-weight: 600; }
QPushButton { background: #342e35; color: #fae9dd; border: 1px solid #55454c;
              border-radius: 10px; min-height: 30px; padding: 5px 14px; }
QPushButton:hover { background: #494050; border-color: #9f7262; }
QPushButton:pressed { background: #57424c; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus { border-color: #f0ba77; }
QPushButton[primary="true"] { background: #ecc392; color: #2b201e; border-color: #efccab; font-weight: 700; }
QPushButton[primary="true"]:hover { background: #f4d4ad; }
QPushButton[scene="true"] { text-align: left; min-height: 32px; padding: 5px 12px; }
QPushButton:disabled { color: #81727b; border-color: #443a44; background: #2c282e; }
QLineEdit, QComboBox, QSpinBox { background: #1e1a20; color: #f4e9de; border: 1px solid #51444e;
                               border-radius: 9px; min-height: 28px; padding: 6px 9px; }
QComboBox QAbstractItemView { background: #30282e; color: #f4e9de; selection-background-color: #665049; }
QSlider::groove:horizontal { height: 4px; background: #51424c; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #dca976; border-radius: 2px; }
QSlider::handle:horizontal { width: 15px; background: #ffdfbb; border: 2px solid #e6ac75;
                             margin: -6px 0; border-radius: 8px; }
QSlider::handle:horizontal:disabled { background: #6b606a; border-color: #81727b; }
QSlider::sub-page:horizontal:disabled { background: #51424c; }
QCheckBox { spacing: 8px; min-height: 24px; }
QCheckBox::indicator { width: 17px; height: 17px; background: #2e282e; border: 1px solid #9c7d76;
                       border-radius: 5px; }
QCheckBox::indicator:checked { background: #eac091; border: 3px solid #52404a; }
QMenu { background: #2d272d; border: 1px solid #55454c; padding: 6px; }
QMenu::item { color: #f4e9de; padding: 5px 17px; }
QMenu::item:selected { background: #69514b; }
"""
