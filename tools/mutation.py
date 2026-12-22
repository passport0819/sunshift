#!/usr/bin/env python3
"""Mutation testing for the Sunshift program files, on a throw-away copy of the repository.

Why not mutmut alone: most tests of the service start the program as a process of its own (python3 share/sunshift.py ...)
or run its scripts (migration/menu.py), and mutmut's trampolines are only known to the process that its stats run
watches. This tool changes the source text itself, so a started process runs the changed code too.

  mutation.py prepare WORK            copy HEAD of this repository to WORK (never touches the repository itself)
  mutation.py cover WORK              run each test class with line coverage (also of the processes it starts) and
                                      write WORK/mutation/coverage.json: which classes run which line of which file
  mutation.py run WORK [FILE...]      make every mutant of the files, run only the test classes that cover its line
                                      (all fast text checks when none does), write WORK/mutation/results.jsonl
  mutation.py report WORK             counts per file and the survivors, as text

A mutant is killed when a selected test fails or times out, and survives when all pass. Needs coverage and pytest in the
Python that runs this tool (the venv of mutmut has both). Every run gets its own temp folder and its own copy of the tree,
so the runs can go side by side; nothing waits for a clock.
"""
import argparse
import ast
import collections
import concurrent.futures
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tokenize

FILES = ['share/sunshift.py', 'share/holds.py', 'share/desktop.py', 'share/screens.py', 'share/loop.py', 'share/panel_data.py',
         'share/solar.py', 'share/removal.py', 'share/keys.py', 'share/indicator.py', 'migration/cleanup.py', 'migration/menu.py']
# What the tests of these files do is run the program; the others read texts or the panel and are not meant for this.
# The tests written against mutants that an earlier run left unnoticed belong here too: without them those mutants
# come back as survivors, and a test that stopped catching its mutant would never be noticed.
TEST_FILES = ['test_ctm', 'test_durability', 'test_indicator', 'test_keys', 'test_migration', 'test_places', 'test_removal',
              'test_service', 'test_solar', 'test_sunshift', 'test_mutation_desktop', 'test_mutation_gaps', 'test_mutation_holds',
              'test_mutation_loop', 'test_mutation_migration', 'test_mutation_solar', 'test_mutation_sunshift',
              'test_mutation_rules_e01_03', 'test_mutation_rules_e04_10', 'test_mutation_rules_e07', 'test_mutation_rules_e09_13',
              'test_mutation_rules_e14_15']
# What reads the program's text instead of running it: the only tests that can catch a changed message nobody runs.
TEXT_TESTS = ['tests/test_i18n.py', 'tests/test_docs.py', 'tests/test_layout.py']
SWAPS = {'==': '!=', '!=': '==', '<': '<=', '<=': '<', '>': '>=', '>=': '>', 'is': 'is not', 'is not': 'is', 'in': 'not in',
         'not in': 'in', '+': '-', '-': '+', '*': '/', '/': '*', '//': '/', '%': '*', '**': '*', 'and': 'or', 'or': 'and'}


def run(command, **options):
    return subprocess.run(command, capture_output=True, text=True, **options)


def run_limited(command, limit, **options):
    """Like run, with a time limit that ends the whole process group: a test that started the program as a process of
    its own must not leave it running when the limit is up (it would slow every later mutant)."""
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True, **options) as process:
        try:
            out, err = process.communicate(timeout=limit)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise
        return subprocess.CompletedProcess(command, process.returncode, out, err)


def environment(work, temp, python):
    env = dict(os.environ)
    env.update(TMPDIR=str(temp), PYTHONDONTWRITEBYTECODE='1', PATH=f'{Path(python).parent}:{env["PATH"]}',
               SUNSHIFT_PLACES_INDEX=str(Path(work) / 'mutation/places/index.sqlite'))
    return env


# ---------------------------------------------------------------------------------------------------------- mutants

class Mutant:
    def __init__(self, path, number, kind, line, start, end, old, new):
        self.path, self.number, self.kind, self.line, self.start, self.end, self.old, self.new = path, number, kind, line, start, end, old, new

    def key(self):
        return f'{self.path}#{self.number}'

    def describe(self):
        return {'key': self.key(), 'file': self.path, 'line': self.line, 'kind': self.kind, 'old': self.old, 'new': self.new}


def mutants_of(path, text):
    """Every change of one file: operators swapped, numbers and booleans changed, strings spoiled, returns emptied."""
    tree = ast.parse(text)
    lines = text.split('\n')
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)

    def position(row, byte_col):
        """Index into the text of a (row, byte column) of the parser."""
        return offsets[row - 1] + len(lines[row - 1].encode()[:byte_col].decode())

    tokens = [(offsets[t.start[0] - 1] + t.start[1], offsets[t.end[0] - 1] + t.end[1], t)
              for t in tokenize.generate_tokens(io.StringIO(text).readline)]
    skipped = {i + 1 for i, line in enumerate(lines) if '# pragma: no mutate' in line}
    found = []

    def add(kind, node_line, start, end, new):
        line = text.count('\n', 0, start) + 1
        if line in skipped or node_line in skipped or '__name__' in lines[line - 1]:
            return
        found.append((kind, (line, node_line), start, end, text[start:end], new))

    def operator_between(left_end, right_start, words):
        """The operator between two operands: its start, its end and its text ('is not' and 'not in' are two tokens)."""
        inside = [(s, e, t) for s, e, t in tokens if s >= left_end and e <= right_start and t.type in (tokenize.OP, tokenize.NAME)]
        i = 0
        while i < len(inside):
            s, e, t = inside[i]
            following = inside[i + 1] if i + 1 < len(inside) else None
            if following and (t.string, following[2].string) in (('is', 'not'), ('not', 'in')):
                if f'{t.string} {following[2].string}' in words:
                    return s, following[1], f'{t.string} {following[2].string}'
                i += 2
                continue
            if t.string in words:
                return s, e, t.string
            i += 1
        return None

    class Walk(ast.NodeVisitor):
        def __init__(self):
            self.in_f_string = 0
            self.in_annotation = 0

        def generic_visit(self, node):
            super().generic_visit(node)

        def visit_JoinedStr(self, node):
            self.in_f_string += 1
            self.generic_visit(node)
            self.in_f_string -= 1

        def visit_FunctionDef(self, node):
            for argument in [*node.args.args, *node.args.kwonlyargs, *node.args.posonlyargs, node.args.vararg, node.args.kwarg]:
                if argument is not None and argument.annotation is not None:
                    self.visit_annotation(argument.annotation)
            if node.returns is not None:
                self.visit_annotation(node.returns)
            for default in [*node.args.defaults, *node.args.kw_defaults]:
                if default is not None:
                    self.visit(default)
            for statement in node.body:
                self.visit(statement)

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_annotation(self, node):
            pass  # annotations are not run

        def visit_AnnAssign(self, node):
            if node.value is not None:
                self.visit(node.value)

        def visit_Expr(self, node):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                return  # a docstring or a lone string: nothing runs it
            self.generic_visit(node)

        def visit_Compare(self, node):
            self.generic_visit(node)
            previous = node.left
            for op, right in zip(node.ops, node.comparators, strict=True):
                words = {ast.Eq: '==', ast.NotEq: '!=', ast.Lt: '<', ast.LtE: '<=', ast.Gt: '>', ast.GtE: '>=', ast.Is: 'is',
                         ast.IsNot: 'is not', ast.In: 'in', ast.NotIn: 'not in'}[type(op)]
                a = position(previous.end_lineno, previous.end_col_offset)
                b = position(right.lineno, right.col_offset)
                hit = operator_between(a, b, {words})
                if hit:
                    add('compare', node.lineno, hit[0], hit[1], SWAPS[words])
                previous = right

        def visit_BinOp(self, node):
            self.generic_visit(node)
            symbol = {ast.Add: '+', ast.Sub: '-', ast.Mult: '*', ast.Div: '/', ast.FloorDiv: '//', ast.Mod: '%', ast.Pow: '**'}.get(type(node.op))
            if symbol is None:
                return
            if symbol == '%' and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str):
                return  # text formatting, not arithmetic
            hit = operator_between(position(node.left.end_lineno, node.left.end_col_offset), position(node.right.lineno, node.right.col_offset), {symbol})
            if hit:
                add('arithmetic', node.lineno, hit[0], hit[1], SWAPS[symbol])

        def visit_BoolOp(self, node):
            self.generic_visit(node)
            word = 'and' if isinstance(node.op, ast.And) else 'or'
            for left, right in zip(node.values, node.values[1:], strict=False):
                hit = operator_between(position(left.end_lineno, left.end_col_offset), position(right.lineno, right.col_offset), {word})
                if hit:
                    add('boolean', node.lineno, hit[0], hit[1], SWAPS[word])

        def visit_UnaryOp(self, node):
            self.generic_visit(node)
            if isinstance(node.op, ast.Not):
                start = position(node.lineno, node.col_offset)
                operand = position(node.operand.lineno, node.operand.col_offset)
                gap = text[start:operand]
                if gap.strip() == 'not':
                    add('not', node.lineno, start, operand, '')

        def visit_Constant(self, node):
            if self.in_f_string:
                return
            start = position(node.lineno, node.col_offset)
            end = position(node.end_lineno, node.end_col_offset)
            value = node.value
            if value is True or value is False:
                add('boolean-constant', node.lineno, start, end, 'False' if value else 'True')
            elif isinstance(value, bool) or value is None:
                return
            elif isinstance(value, (int, float)):
                add('number', node.lineno, start, end, repr(value + 1) if text[start:end] == repr(value) else f'({text[start:end]} + 1)')
            elif isinstance(value, str):
                add('string', node.lineno, start, end, f"('XX' + {text[start:end]} + 'XX')")

        def visit_Return(self, node):
            self.generic_visit(node)
            if node.value is not None and not (isinstance(node.value, ast.Constant) and node.value.value is None):
                add('return', node.lineno, position(node.lineno, node.col_offset), position(node.end_lineno, node.end_col_offset), 'return None')

    Walk().visit(tree)
    found.sort(key=lambda item: (item[2], item[3], item[0]))
    seen = set()
    result = []
    for kind, lines_of, start, end, old, new in found:
        if (start, end, new) in seen or old == new:
            continue
        seen.add((start, end, new))
        result.append(Mutant(path, len(result) + 1, kind, lines_of[0], start, end, old.replace('\n', ' ')[:60], new.replace('\n', ' ')[:60]))
        result[-1].lines = set(lines_of)
        result[-1].new_text = new
    return result


def apply(text, mutant):
    new = mutant.new_text
    return text[:mutant.start] + new + text[mutant.end:]


# --------------------------------------------------------------------------------------------------------- commands

def prepare(work):
    work = Path(work)
    if work.exists():
        sys.exit(f'{work} exists already; remove it first')
    root = Path(__file__).resolve().parent.parent
    work.mkdir(parents=True)
    archive = subprocess.run(['git', '-C', str(root), 'archive', 'HEAD'], capture_output=True, check=True).stdout
    subprocess.run(['tar', '-x', '-C', str(work)], input=archive, check=True)
    (work / 'mutation').mkdir()
    (work / 'mutation/commit').write_text(run(['git', '-C', str(root), 'rev-parse', 'HEAD']).stdout)
    print(f'copied HEAD {run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"]).stdout.strip()} to {work}')


def test_classes(work, python):
    """Every test class of the chosen files, as 'tests/test_x.py::Class'."""
    out = run([python, '-m', 'pytest', '--collect-only', '-q', '-p', 'no:cacheprovider', *[f'tests/{name}.py' for name in TEST_FILES]], cwd=work,
              env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1')).stdout
    classes = []
    for line in out.splitlines():
        match = re.match(r'(tests/\w+\.py::\w+)::', line)
        if match and match[1] not in classes:
            classes.append(match[1])
    return classes


def build_places(work, python):
    """One index of the place list for all runs (the tests would build one each otherwise)."""
    folder = Path(work) / 'mutation/places'
    folder.mkdir(exist_ok=True)
    env = environment(work, folder, python)
    if not (folder / 'index.sqlite').exists():
        run([python, '-m', 'pytest', '-q', '-x', '-p', 'no:cacheprovider', 'tests/test_places.py'], cwd=work, env=env)


def instrument(copy, site, data):
    """Put a few lines at the start of every program file of a copy that start line coverage in whatever process runs it.
    (The tests start programs with a settings of their own, so an environment variable could not reach them.)"""
    rc = copy.parent / f'{copy.name}.coveragerc'
    rc.write_text('[run]\nsigterm = True\ninclude =\n    */share/*.py\n    */migration/*.py\nomit =\n    */vendor/*\n')
    code = ("import atexit as _a, coverage as _c\n"
            "if _c.Coverage.current() is None:\n"
            f"    _v = _c.Coverage(config_file={str(rc)!r}, data_file={str(data / 'd')!r}, data_suffix=True)\n"
            "    _v.start()\n"
            "    _a.register(_v.save)\n")
    # One physical line, so that the lines of the program keep their numbers apart from one shift that is taken back.
    snippet = f"import sys as _s; _s.path.append({str(site)!r}); exec({code!r}); del _s"
    inserted = {}
    for path in [*(copy / 'share').glob('*.py'), *(copy / 'migration').glob('*.py')]:
        text = path.read_text()
        tree = ast.parse(text)
        lines = text.split('\n')
        at = 0
        if tree.body and isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant):
            at = tree.body[0].end_lineno
        elif lines and lines[0].startswith('#!'):
            at = 1
        path.write_text('\n'.join(lines[:at] + [snippet] + lines[at:]))
        inserted[f'{path.parent.name}/{path.name}'] = at
    (copy.parent / 'instrument.json').write_text(json.dumps(inserted))


def cover_one(work, python, name, slot):
    folder = Path(tempfile.mkdtemp(prefix='sunshift-tests-', dir='/var/tmp'))
    copy = Path(work) / f'mutation/cover-{slot}'
    data = Path(work) / f'mutation/cover-{slot}-data'
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir()
    env = environment(work, folder, python)
    started = time.monotonic()
    done = run([python, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', name], cwd=copy, env=env)
    seconds = time.monotonic() - started
    shutil.rmtree(folder, ignore_errors=True)
    import coverage
    inserted = json.loads((Path(work) / 'mutation/instrument.json').read_text())
    lines = collections.defaultdict(set)
    for file in data.glob('d.*'):
        stored = coverage.CoverageData(basename=str(file))
        stored.read()
        for measured in stored.measured_files():
            tail = re.search(r'((?:share|migration)/[^/]+\.py)$', measured)
            if tail:
                at = inserted[tail[1]]
                lines[tail[1]].update(n if n <= at else n - 1 for n in (stored.lines(measured) or []) if n != at + 1)
    return name, seconds, done.returncode, {k: sorted(v) for k, v in lines.items()}, done.stdout.strip().splitlines()[-1:]


def cover(work, python, workers):
    import coverage
    work = Path(work)
    build_places(work, python)
    classes = test_classes(work, python)
    print(f'{len(classes)} test classes')
    site = Path(coverage.__file__).resolve().parent.parent
    for slot in range(workers):
        copy = work / f'mutation/cover-{slot}'
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(work, copy, ignore=shutil.ignore_patterns('mutation', '.git'))
        instrument(copy, site, work / f'mutation/cover-{slot}-data')
    result = {}
    queue = collections.deque(classes)
    lock = threading.Lock()

    def worker(slot):
        mine = []
        while True:
            with lock:
                if not queue:
                    return mine
                name = queue.popleft()
            item = cover_one(work, python, name, slot)
            print(f'{"ok  " if item[2] == 0 else "FAIL"} {item[1]:6.1f}s {item[0]} {item[4]}', flush=True)
            mine.append(item)

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        for items in pool.map(worker, range(workers)):
            for name, seconds, code, lines, _ in items:
                result[name] = {'seconds': seconds, 'code': code, 'lines': lines}
    failed = [name for name, item in result.items() if item['code'] != 0]
    (work / 'mutation/coverage.json').write_text(json.dumps(result))
    if failed:
        print(f'{len(failed)} classes fail with coverage switched on (check each one without it): {failed}')


def run_mutant(work, python, mutant, text, tests, slot, limit, prefix='copy'):
    """Returns (status, seconds, test that failed)."""
    copy = Path(work) / f'mutation/{prefix}-{slot}'
    target = copy / mutant.path
    target.write_text(apply(text, mutant))
    for cache in copy.rglob('__pycache__'):
        shutil.rmtree(cache, ignore_errors=True)
    folder = Path(tempfile.mkdtemp(prefix='sunshift-tests-', dir='/var/tmp'))
    env = environment(work, folder, python)
    started = time.monotonic()
    try:
        done = run_limited([python, '-m', 'pytest', '-q', '-x', '-p', 'no:cacheprovider', '--no-header', *tests], limit, cwd=copy, env=env)
        status = 'survived' if done.returncode == 0 else 'killed'
        failed = next((line for line in done.stdout.splitlines() if line.startswith(('FAILED', 'ERROR'))), '')
        if done.returncode not in (0, 1):
            status, failed = 'error', done.stdout[-300:] + done.stderr[-300:]
    except subprocess.TimeoutExpired:
        status, failed = 'timeout', ''
    finally:
        target.write_text(text)
        shutil.rmtree(folder, ignore_errors=True)
    return status, time.monotonic() - started, failed[:200]


def import_time_lines(text):
    """The lines that run when a file is loaded (everything outside the bodies of functions), which the coverage of a started
    program cannot attribute to a test class: the first lines of a process run before the coverage has begun."""
    inside = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inside.update(range(node.body[0].lineno, node.end_lineno + 1))
    return {n for n in range(1, text.count('\n') + 2) if n not in inside}


def run_all(work, python, workers, files, limit_factor, budget, uncovered=False, retry=None, prefix='copy', retry_only=False, partial=False,
            import_time=False):
    work = Path(work)
    coverage = json.loads((work / 'mutation/coverage.json').read_text())
    out = work / 'mutation/results.jsonl'
    last = {}
    for line in (out.read_text().splitlines() if out.exists() else []):
        row = json.loads(line)
        last[row['key']] = row
    # A mutant that survived on part of its tests only (a budget ran out) is run again when the budget is lifted.
    done_keys = {key for key, row in last.items() if not ((partial or budget == 0) and row.get('partial') and row['status'] == 'survived')}
    if uncovered:
        # Lines no class was seen to run (the first lines a process runs while the coverage starts are not seen): try the
        # mutants of such a line with every class that runs anything of its file.
        done_keys = {key for key, row in last.items() if not row['status'].startswith('untested')}
    if retry or import_time:
        # Run the survivors again with the tests in the files named (they go first), after a test was added for them.
        done_keys = {key for key, row in last.items() if row['status'] not in ('survived', 'untested-survived', 'untested-timeout')}
    jobs = []
    for path in files:
        text = (work / path).read_text()
        at_import = import_time_lines(text) if import_time else set()
        for mutant in mutants_of(path, text):
            if mutant.key() in done_keys:
                continue
            if import_time and not (mutant.lines <= at_import):
                continue
            tests = [name for name, item in coverage.items() if mutant.lines & set(item['lines'].get(path, []))]
            if import_time:
                tests = [name for name, item in coverage.items() if item['lines'].get(path)]
            if uncovered or (retry and not tests):
                tests = [name for name, item in coverage.items() if item['lines'].get(path)]
            if retry and retry_only:
                tests = list(retry)
            elif retry:
                tests = [*retry, *tests]
            jobs.append((mutant, text, tests, not uncovered))
    print(f'{len(jobs)} mutants to run ({len(done_keys)} done before)', flush=True)
    for slot in range(workers):
        copy = work / f'mutation/{prefix}-{slot}'
        if not copy.exists():
            shutil.copytree(work, copy, ignore=shutil.ignore_patterns('mutation', '.git'))
        shutil.copytree(work / 'tests', copy / 'tests', dirs_exist_ok=True)
    slots = collections.deque(range(workers))
    lock = threading.Lock()

    def one(job):
        mutant, text, tests, covered = job
        with lock:
            slot = slots.popleft()
        try:
            cut = False
            if tests:
                ordered = [*(name for name in tests if name in (retry or [])), *sorted((name for name in tests if name not in (retry or [])), key=lambda name: coverage[name]['seconds'])]
                if budget:
                    taken, total = [], 0.0
                    for name in ordered:
                        seconds = coverage[name]['seconds'] if name in coverage else 20
                        if taken and total + seconds > budget:
                            break
                        taken.append(name)
                        total += seconds
                    cut = len(taken) < len(ordered)
                    ordered = taken
                expected = sum(coverage[name]['seconds'] if name in coverage else 20 for name in ordered)
                status, seconds, failed = run_mutant(work, python, mutant, text, ordered, slot, max(30, expected * limit_factor), prefix)
                selected = ordered
            else:
                status, seconds, failed = run_mutant(work, python, mutant, text, TEXT_TESTS, slot, 120)
                selected = ['(no test class runs this line: text checks only)']
                status = 'untested-' + status
        finally:
            with lock:
                slots.append(slot)
        return {**mutant.describe(), 'status': status, 'seconds': round(seconds, 1), 'failed': failed, 'tests': len(selected),
                'partial': cut and status == 'survived', 'covered': covered}

    count = 0
    with concurrent.futures.ThreadPoolExecutor(workers) as pool, open(out, 'a') as sink:
        for item in pool.map(one, jobs):
            if retry_only and item['status'] == 'survived':
                continue  # nothing new: the other tests have seen it survive already
            sink.write(json.dumps(item) + '\n')
            sink.flush()
            count += 1
            if count % 200 == 0:
                print(f'{count}/{len(jobs)}', flush=True)


def report(work):
    last = {}
    for line in (Path(work) / 'mutation/results.jsonl').read_text().splitlines():
        row = json.loads(line)
        # A kill by any run stands: a later run with other tests does not bring the mutant back.
        if row['key'] in last and last[row['key']]['status'] in ('killed', 'timeout') and not row['status'].startswith('killed'):
            continue
        if row['status'] == 'error':
            # A mutant that stops the program from even loading is caught as well; any other end of the test run (the
            # run was stopped from outside) says nothing and leaves what was known before.
            if 'ERROR tests/' not in row['failed'] and 'ain.Failed' not in row['failed']:
                if row['key'] in last:
                    continue
            else:
                row['status'] = 'killed'
        last[row['key']] = row
    rows = list(last.values())
    by_file = collections.defaultdict(collections.Counter)
    for row in rows:
        if row['status'] in ('killed', 'untested-killed'):
            kind = 'killed'
        elif row['status'] == 'timeout':
            kind = 'timeout'
        elif row['status'] == 'survived':
            kind = 'part' if row.get('partial') else 'survived'
        else:
            kind = 'unrun'
        by_file[row['file']][kind] += 1
    columns = ('killed', 'timeout', 'survived', 'part', 'unrun')
    lines = [f'commit {(Path(work) / "mutation/commit").read_text().strip()}', '',
             f'{"file":24} {"mutants":>8} {"killed":>7} {"timeout":>8} {"survived":>9} {"part-run":>9} {"unrun":>6}',
             'killed: a test failed (or the program no longer loads); timeout: counted as killed; survived: all tests that run the line',
             'passed; part-run: survived the tests tried within the time budget, not all of them; unrun: survived and no test class',
             'runs its line (the lines the coverage cannot see are tried with all classes of the file).']
    total = collections.Counter()
    for path in FILES:
        c = by_file.get(path)
        if c:
            lines.append(f'{path:24} {sum(c.values()):8} ' + ' '.join(f'{c[name]:{w}}' for name, w in zip(columns, (7, 8, 9, 9, 6), strict=True)))
            total.update(c)
    lines.append(f'{"all":24} {sum(total.values()):8} ' + ' '.join(f'{total[name]:{w}}' for name, w in zip(columns, (7, 8, 9, 9, 6), strict=True)))
    lines += ['', 'the mutants that were not killed (key, state, line, kind, old -> new):']
    for row in sorted(rows, key=lambda r: (r['file'], r['line'], int(r['key'].split('#')[1]))):
        if row['status'] not in ('killed', 'untested-killed', 'timeout'):
            state = 'part-run' if row.get('partial') else 'unrun' if row['status'] != 'survived' else 'survived'
            lines.append(f'{row["key"]:26} {state:9} line {row["line"]:5} {row["kind"]:16} {row["old"]!r} -> {row["new"]!r}')
    print('\n'.join(lines))

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=['prepare', 'cover', 'run', 'report'])
    parser.add_argument('work')
    parser.add_argument('files', nargs='*')
    parser.add_argument('--workers', type=int, default=os.cpu_count() or 2)
    parser.add_argument('--timeout-factor', type=float, default=5.0)
    parser.add_argument('--retry', nargs='*', help='run the survivors again, first with these test files or classes (in WORK/tests)')
    parser.add_argument('--partial', action='store_true', help='run again the survivors that were tried with part of their tests only (a budget ran out)')
    parser.add_argument('--retry-only', action='store_true', help='with --retry: only those tests, and only a kill is recorded')
    parser.add_argument('--prefix', default='copy', help='name of the folders the mutants are run in (a second run at the same time needs another)')
    parser.add_argument('--import-time', action='store_true', help='run again the survivors of lines that run when the file is loaded, with every test class that runs the file')
    parser.add_argument('--uncovered', action='store_true', help='only the mutants of lines no class was seen to run')
    parser.add_argument('--budget', type=float, default=90.0, help='seconds of tests a mutant is tried with at most (0: all of them)')
    options = parser.parse_args()
    python = sys.executable
    if options.command == 'prepare':
        prepare(options.work)
    elif options.command == 'cover':
        cover(options.work, python, options.workers)
    elif options.command == 'run':
        run_all(options.work, python, options.workers, options.files or FILES, options.timeout_factor, options.budget, options.uncovered, options.retry, options.prefix, options.retry_only, options.partial, options.import_time)
    else:
        report(options.work)


if __name__ == '__main__':
    main()
