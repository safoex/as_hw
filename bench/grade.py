"""Entry point inside the grading sandbox. Avoid importing workdir startup hooks."""
import json
from pathlib import Path
import sys
import unittest

sys.path.append(str(Path.cwd()))
suite = unittest.defaultTestLoader.discover(str(Path(__file__).parent))
result = unittest.TextTestRunner(verbosity=2).run(suite)
print(json.dumps({"tests": result.testsRun, "failures": len(result.failures),
                  "errors": len(result.errors), "skipped": len(result.skipped)}))
sys.exit(0 if result.testsRun and result.wasSuccessful() and not result.skipped else 1)
