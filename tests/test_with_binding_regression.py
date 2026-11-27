"""Round-trip sync and async with bindings on the matching native interpreter."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import handoff
from tests.test_roundtrip import Result


def run():
    results = []
    for name in handoff.CASES:
        row = handoff.check_case(name)
        diffs = list(row['diffs'])
        if row.get('first_behavior_diff'):
            diffs.append(row['first_behavior_diff'])
        results.append(Result('with_binding_' + name, not diffs, diffs))
    return results


@unittest.skipUnless((3, 9) <= sys.version_info[:2] <= (3, 15), 'requires an in-tree native backend')
class WithBindingRegressionTests(unittest.TestCase):
    def test_bindings_and_suppression_round_trip(self):
        for result in run():
            with self.subTest(case=result.name):
                self.assertEqual(result.diffs, [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
