#!/usr/bin/python3
"""Add Sunshift's rows to Omarchy's menu extension file, or take them out again.

menu.py add FILE COMMAND STATUS DEFAULT-MENU    exit 3: the user already has own night-light rows
                                                exit 4: FILE holds no menu
menu.py remove FILE
"""
import json
import os
import re
import shlex
import sys

BEGIN = '  // sunshift:begin (removed by Sunshift uninstall.sh)'
END = '  // sunshift:end'
END_BREAK = END + ' (and this line break)\n'  # when the user's own text follows on the same line
ROW = 'trigger.toggle.nightlight'
# Any version's block: from a line break before the begin mark to the end of the end mark's line.
BLOCK = re.compile(r'\n[ \t]*// sunshift:begin.*?// sunshift:end(?: \(and this line break\)\n|[^\n]*)', re.S)
PART = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/|.', re.S)


def code(text):
    """(position, part) of everything outside comments; a string is one part."""
    for match in PART.finditer(text):
        part = match[0]
        if not part.startswith(('//', '/*')) and not part.isspace():
            yield match.start(), part


def rows(command, status, default_menu):
    """The rows this Omarchy has for its night light, pointed at Sunshift."""
    try:
        with open(default_menu) as stream:
            known = {json.loads(t) for _, t in code(stream.read()) if t.startswith('"')}
    except (OSError, ValueError):
        known = set()
    if ROW in known and f'{ROW}-on' not in known:
        return {ROW: dict(icon='\U000f05a8', label='Sunshift pause / resume', action=f'{command} toggle')}
    def check(test):
        return f"[[ $({status} --status) {test} *'\"enabled\":true'* ]]"
    return {f'{ROW}-on': dict(icon='\U000f0594', label='Resume Sunshift', when=check('!='), action=f'{command} toggle'),
            f'{ROW}-off': dict(icon='\U000f05a8', label='Pause Sunshift', when=check('=='), action=f'{command} toggle')}


def write(path, text):
    # Beside the real file, so a linked menu file stays linked and is replaced on its own disk.
    target = os.path.realpath(path)
    new = target + '.sunshift-new'
    with open(new, 'w') as stream:
        stream.write(text)
    if os.path.exists(target):
        os.chmod(new, os.stat(target).st_mode & 0o7777)
    os.replace(new, target)


def add(path, command, status, default_menu):
    text = ''
    if os.path.exists(path):
        with open(path) as stream:
            text = stream.read()
    text = BLOCK.sub('', text, count=1)
    parts = list(code(text))
    if not parts:
        text += ('' if not text or text.endswith('\n') else '\n') + '{\n}\n'  # nothing but comments so far
        parts = list(code(text))
    position, first = parts[0]
    if first != '{':
        return 4
    if any(t in (f'"{ROW}"', f'"{ROW}-on"', f'"{ROW}-off"') for _, t in parts):
        return 3
    quoted = shlex.quote(command), shlex.quote(status)
    lines = [f'  {json.dumps(key)}: {json.dumps(row, ensure_ascii=True)},' for key, row in rows(*quoted, default_menu).items()]
    after = text[position + 1:]
    end = END if not after.partition('\n')[0].strip() else END_BREAK
    write(path, text[:position + 1] + '\n' + '\n'.join([BEGIN, *lines, end]) + after)
    return 0


def remove(path):
    with open(path) as stream:
        text = stream.read()
    write(path, BLOCK.sub('', text, count=1))
    return 0


if __name__ == '__main__':
    sys.exit(dict(add=add, remove=remove)[sys.argv[1]](*sys.argv[2:]))
