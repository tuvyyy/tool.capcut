import unittest

from PySide6.QtWidgets import QApplication


_application = None


class QtTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        global _application
        if _application is None:
            _application = QApplication.instance() or QApplication([])
            _application.setQuitOnLastWindowClosed(False)
        cls.qt = _application
