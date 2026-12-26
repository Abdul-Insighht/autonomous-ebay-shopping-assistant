"""Inventory repository files and locate catalog-specific literals (read-only scan).

Findings are review candidates, not proof of a runtime defect. Test fixtures,
historical diagnostics and dependencies are classified separately. Secrets are
never read or copied into the report.
"""
from __future__ import annotations

import ast
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORDS = re.compile(
    r"\b(?:laptops?|notebooks?|thinkpad|macbook|elitebook|latitude|lenovo|dell|"
    r"samsung|iphone|apple|nike|adidas|sony|canon|asus|acer|rtx|ryzen|intel|"
    r"shoes?|fragrance|perfume|walnuts?|peanuts?|microwave|toaster|espresso|"
    r"bicycles?|helmets?|cabinets?|pantry|refrigerator|vacuum|headphones?|"
    r"smartphones?|furniture|guitar|pokemon|lego|brand|category|subcategory|"
    r"aspect|specification|filter|\d+\s*(?:gb|tb|hz))\b", re.I)
TEXT = {'.py', '.json', '.jsonc', '.sql', '.md', '.txt', '.toml', '.yaml',
        '.yml', '.xml', '.java', '.kt', '.kts', '.html', '.js', '.ts', '.sh', '.bat'}


def scan():
    records = []
    for path in sorted(ROOT.rglob('*')):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        parts = set(rel.parts)
        record = {'path': rel.as_posix(), 'bytes': path.stat().st_size}
        if parts & {'.git', '.venv', 'node_modules', '__pycache__', '.pytest_cache', '.gradle'}:
            record['classification'] = 'dependency_or_generated_metadata'
        elif path.name.startswith('.env') or path.name.startswith('.jetski') or 'cookies' in path.name or path.suffix in {'.db', '.keystore'}:
            record['classification'] = 'sensitive_or_user_state_not_read'
        elif path.suffix.lower() not in TEXT:
            record['classification'] = 'binary_or_unsupported_format'
        else:
            if rel.parts[0] in {'tests', 'ebay-filter-tests', 'test_diagnostics', 'reports', 'scratch'}:
                kind = 'fixture_or_historical_artifact'
            elif rel.parts[0] == 'build':
                kind = 'generated_build_copy'
            elif rel.parts[0] in {'artemis', 'backend', 'config', 'packages'}:
                kind = 'runtime_review_candidate'
            else:
                kind = 'documentation_or_tooling'
            record['classification'] = kind
            try:
                source = path.read_text(encoding='utf-8-sig')
                record['lines'] = len(source.splitlines())
                record['matching_lines'] = [i for i, line in enumerate(source.splitlines(), 1) if WORDS.search(line)]
                if path.suffix == '.py':
                    tree = ast.parse(source)
                    record['literal_lines'] = sorted({n.lineno for n in ast.walk(tree)
                        if isinstance(n, ast.Constant) and isinstance(n.value, str) and WORDS.search(n.value)})
                record['scan_status'] = 'scanned'
            except (UnicodeError, SyntaxError, OSError) as exc:
                record['scan_status'] = type(exc).__name__
        records.append(record)
    output = ROOT / 'reports' / 'catalog-assumptions-inventory.json'
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps({'limitations': 'Lexical/AST inventory; each match needs semantic review. Binary archives and user databases are not interpreted.',
        'counts': dict(Counter(r['classification'] for r in records)), 'files': records}, indent=2), encoding='utf-8')
    print(json.dumps({'report': str(output), 'counts': dict(Counter(r['classification'] for r in records))}))


if __name__ == '__main__':
    scan()
