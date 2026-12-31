"""Run from a Git checkout: python tests/test_repo_hygiene.py."""
import ast
import os
import py_compile
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
BLACKLIST = (
    "SampleComic",
    "tool_museum",
    "B-to-A",
    "suspended_not_default",
    ".agents/rag",
    "shared-layer-live-read-stub",
    "handoff-ready-stopped",
    "02_Localization_Resources",
    "00_AI_HANDOFF",
    "03_Release_Packages",
    "C:\\Users\\",
)
KEY = re.compile(r"sk-[a-z0-9_-]{16,}", re.I)
TOKEN = re.compile(
    r"""\bPARATRANZ_TOKEN\b["']?\s*\]?\s*(?:=(?!=)|:)\s*"""
    r"""(?:"([^"\r\n]*)"|'([^'\r\n]*)'|([^\s,;#]+))""", re.I
)
PLACEHOLDER = re.compile(
    r"<[^>]+>|\$[\w{}:.]+|%\w+%|\*+|(?:your[_-])?(?:token|placeholder|example|dummy|redacted|replace_me)",
    re.I,
)
CODE = re.compile(r'^( {0,3})(`{3,}|~{3,})[^\n]*\n.*?^ {0,3}\2[ \t]*$|`+[^`\n]+`+', re.M | re.S)
LINK = re.compile(
    r"""\[[^\]\n]*\]\(\s*(?:<([^>]+)>|((?:\\.|[^()\s]|\([^()]*\))+))"""
    r"""(?:\s+(?:"[^"]*"|'[^']*'|\([^)]*\)))?\s*\)"""
)


def files(*args):
    data = subprocess.check_output(['git', 'ls-files', '-z', *args], cwd=ROOT)
    return [ROOT / name for name in data.decode('utf-8').split('\0') if name]


def blacklist_lines():
    # Exempt only the literal list, not the rest of this test file.
    for stmt in ast.parse(Path(__file__).read_text(encoding='utf-8')).body:
        if isinstance(stmt, ast.Assign) and getattr(stmt.targets[0], 'id', '') == 'BLACKLIST':
            return range(stmt.lineno, stmt.end_lineno + 1)
    raise AssertionError('BLACKLIST definition missing')


class RepoHygiene(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tracked = files()
        extra_untracked = files(
            '--others', '--exclude-standard', '--',
            '*.md', '*.py', '*.ps1', '*.bat', '*.yml', '*.yaml',
        )
        cls.sources = list(dict.fromkeys(cls.tracked + extra_untracked))
        cls.docs = [p for p in cls.sources if p.suffix.lower() == '.md']

    def test_privacy(self):
        extra = [x.strip() for x in os.environ.get('HYGIENE_EXTRA_BLACKLIST', '').split(',') if x.strip()]
        extra_file = os.environ.get('HYGIENE_EXTRA_BLACKLIST_FILE', '').strip()
        if extra_file:
            extra.extend(
                line.strip()
                for line in Path(extra_file).read_text(encoding='utf-8-sig').splitlines()
                if line.strip() and not line.strip().startswith('#')
            )
        terms = tuple(dict.fromkeys((*BLACKLIST, *extra)))
        forbidden = re.compile('|'.join(map(re.escape, terms)), re.I)
        exempt = blacklist_lines()
        this_file = Path(__file__).resolve()
        for path in self.sources:
            name = path.relative_to(ROOT).as_posix()
            data = path.read_bytes()
            text = data.decode('utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig', 'replace')
            with self.subTest(file=name):
                self.assertFalse(forbidden.search(name) or KEY.search(name), 'unsafe filename')
                for number, line in enumerate(text.splitlines(), 1):
                    if path == this_file and number in exempt:
                        continue
                    if forbidden.search(line) or KEY.search(line):
                        self.fail(f'private reference or key at line {number}')
                    for match in TOKEN.finditer(line):
                        value = next(v for v in match.groups() if v is not None)
                        if value and not PLACEHOLDER.fullmatch(value):
                            self.fail(f'embedded token at line {number}')

    def test_links(self):
        for path in self.docs:
            markdown = CODE.sub('', path.read_text(encoding='utf-8-sig'))
            for match in LINK.finditer(markdown):
                url = match[1] or match[2]
                if url.lower().startswith(('https://', 'http://', 'mailto:', '#')):
                    continue
                relative = Path(unquote(url.split('#', 1)[0]).replace(r'\(', '(').replace(r'\)', ')'))
                with self.subTest(file=path.relative_to(ROOT), link=url):
                    self.assertFalse(relative.anchor, 'expected a relative link')
                    target = (path.parent / relative).resolve()
                    self.assertIn(ROOT, target.parents, 'link escapes checkout')
                    self.assertTrue(target.is_file(), 'link target missing')

    def test_budgets(self):
        limits = {'AGENTS.md': 90, 'README.md': 140, 'LOCALIZATION_POLICY.md': 80}
        limits.update({p.relative_to(ROOT): 140 for p in (ROOT / 'skills').glob('*.md')})
        for name, limit in limits.items():
            with self.subTest(file=name):
                self.assertLessEqual(len((ROOT / name).read_bytes().splitlines()), limit)
        self.assertLessEqual((ROOT / 'tools/INDEX.md').stat().st_size, 6144)
        # Human-facing milestone posts under updates/ are append-only and never loaded into default AI context;
        # keep them out of the core operational-doc byte cap while still capping individual post size.
        core_docs = []
        for p in self.docs:
            rel_parts = p.relative_to(ROOT).parts
            if rel_parts and rel_parts[0] == 'updates':
                with self.subTest(update_post=p.relative_to(ROOT).as_posix()):
                    self.assertLessEqual(p.stat().st_size, 16384)
            else:
                core_docs.append(p)
        self.assertLessEqual(sum(p.stat().st_size for p in core_docs), 220000)

    def test_tools_index_coverage(self):
        index_path = ROOT / 'tools/INDEX.md'
        markdown = CODE.sub('', index_path.read_text(encoding='utf-8-sig'))
        indexed = set()
        for match in LINK.finditer(markdown):
            url = match[1] or match[2]
            if url.lower().startswith(('https://', 'http://', 'mailto:', '#')):
                continue
            target = (index_path.parent / unquote(url.split('#', 1)[0])).resolve()
            self.assertTrue(target.is_file(), f'INDEX link target missing: {url}')
            indexed.add(target.relative_to(ROOT).as_posix())

        # Every runnable top-level tool under tools/ (excluding tests/ and internal kit/package submodules)
        # must be registered in tools/INDEX.md so the index never silently drifts.
        for path in self.sources:
            rel = path.relative_to(ROOT).as_posix()
            if not rel.startswith('tools/'):
                continue
            parts = rel.split('/')
            if 'tests' in parts or 'patch_kit' in parts or 'playtest_companion' in parts:
                continue
            if path.suffix.lower() not in ('.py', '.ps1', '.html'):
                continue
            if path.name.startswith(('test_', 'Test-')) or path.name in ('__init__.py', '__main__.py'):
                continue
            with self.subTest(tool=rel):
                self.assertIn(rel, indexed, f'unregistered tool missing from tools/INDEX.md: {rel}')
        self.assertIn('tools/utils/playtest_companion/README.md', indexed)
        self.assertIn('tools/release/patch_kit/patch_spec.example.json', indexed)

    def test_windows_script_encodings(self):
        for path in self.sources:
            rel = path.relative_to(ROOT).as_posix()
            data = path.read_bytes()
            if path.suffix.lower() == '.ps1' and not data.isascii():
                with self.subTest(ps1=rel):
                    self.assertTrue(
                        data.startswith(b'\xef\xbb\xbf'),
                        f'non-ASCII PowerShell script must use UTF-8 with BOM: {rel}',
                    )
            elif path.suffix.lower() == '.bat':
                with self.subTest(bat=rel):
                    self.assertTrue(data.isascii(), f'batch launcher must be pure ASCII: {rel}')
                    self.assertNotIn(
                        b'\n',
                        data.replace(b'\r\n', b''),
                        f'batch launcher must use CRLF line endings: {rel}',
                    )

    def test_python_and_artifacts(self):
        for path in self.tracked:
            parts = path.relative_to(ROOT).as_posix().lower().split('/')
            self.assertFalse({'__pycache__', 'work_demo'}.intersection(parts) or parts[-1].endswith('.pyc'), parts)
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            for index, path in enumerate(self.sources):
                if path.suffix.lower() == '.py':
                    with self.subTest(file=path.relative_to(ROOT)):
                        py_compile.compile(str(path), cfile=str(Path(tmp) / f'{index}.pyc'), doraise=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
