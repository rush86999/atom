"""Strict source-parse coverage for scanner.py, with no application imports.

Run from the Git repository: python3 <this-file> BASE HEAD OUTPUT_JSON
The original scanner intentionally skips SyntaxError; this independent pass
must report zero failures before its row totals can be used as complete AST
coverage. It verifies declarations only, never runtime behavior.
"""
import ast
import importlib.util
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('retained_scanner', Path(__file__).with_name('scanner.py'))
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)
results = {}
for source in sys.argv[1:3]:
    count = 0
    failures = []
    for name, data in scanner._files(source):
        count += 1
        try:
            ast.parse(data.decode('utf-8', errors='strict'))
        except (SyntaxError, UnicodeDecodeError) as exc:
            failures.append({'path': name, 'type': type(exc).__name__})
    results[source] = {'python_files': count, 'parse_failures': failures}
Path(sys.argv[3]).write_text(json.dumps(results, indent=2) + '\n')
if any(value['parse_failures'] for value in results.values()):
    raise SystemExit('Incomplete parse coverage; do not certify the declaration count.')
