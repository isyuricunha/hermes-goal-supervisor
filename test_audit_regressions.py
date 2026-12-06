"""Targeted regressions for observer inputs and persistence."""
import unittest
import json
import sqlite3
import tempfile
from pathlib import Path


class AuditRegressions(unittest.TestCase):
    pass

    def test_feedback_escaped_length_is_bounded(self):
        from progress import feedback_text
        text = feedback_text('"' * 1200)
        self.assertLess(len(text), 1700)
        self.assertTrue(text.endswith("status messages."))
