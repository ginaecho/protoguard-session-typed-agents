"""The gate admits "not supplied" for a field the workflow marks may_be_missing, and only for it
(the plugin's gate does the same)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from protoguard_maf import engine  # noqa: E402

DECL = 'a: Double, b: Double, note: String'


class MayBeMissing(unittest.TestCase):
    def test_marked_field_may_say_not_supplied(self):
        v = json.dumps({'a': 300, 'b': 'not supplied', 'note': 'b has no amount'})
        self.assertTrue(engine.payload_fits(DECL, v, ['b']))

    def test_unmarked_field_may_not(self):
        v = json.dumps({'a': 'not supplied', 'b': 125, 'note': ''})
        self.assertFalse(engine.payload_fits(DECL, v, ['b']))
        self.assertFalse(engine.payload_fits(DECL, json.dumps({'a': 300, 'b': 'not supplied'})))

    def test_other_words_still_fail(self):
        self.assertFalse(engine.payload_fits(DECL, json.dumps({'a': 300, 'b': 'unknown'}), ['b']))


if __name__ == '__main__':
    unittest.main()
