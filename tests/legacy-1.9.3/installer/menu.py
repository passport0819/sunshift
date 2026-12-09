#!/usr/bin/python3
"""Add Sunshift's rows to Omarchy's menu extension file, or take them out again.

menu.py add FILE COMMAND STATUS DEFAULT-MENU    exit 3: the user already has own night-light rows
                                                exit 4: FILE holds no menu
menu.py remove FILE
menu.py required HYPRLAND-LUA                   exit 0: it requires hypr.sunshift (a line in a comment does not count), else 1
menu.py unrequire HYPRLAND-LUA                  take that line out again
"""
import json
import os
import re
import shlex
import sys
import tempfile

BEGIN = '  // sunshift:begin (removed by Sunshift uninstall.sh)'
END = '  // sunshift:end'
END_BREAK = END + ' (and this line break)\n'  # when the user's own text follows on the same line
ROW = 'trigger.toggle.nightlight'
# Any version's block: from a line break before the begin mark to the end of the end mark's line.
BLOCK = re.compile(r'\n[ \t]*// sunshift:begin.*?// sunshift:end(?: \(and this line break\)\n|[^\n]*)', re.S)
# The line that loads Sunshift's Lua module, however it was edited: spacing, quotes, with or without brackets
# (Lua allows `require "module"`), a trailing comment or semicolon.
REQUIRE = re.compile(r"""^\s*require\s*(?:\(\s*(["'])hypr\.sunshift\1\s*\)|(["'])hypr\.sunshift\2)\s*(?:;\s*)?(?P<note>--.*)?$""")
LONG_COMMENT = re.compile(r'--\[(=*)\[')
# Lua code up to its first comment: "--" inside a quoted string is text.
CODE = re.compile(r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^-"']|-(?!-))*""")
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
    # Beside the real file, so a linked menu file stays linked and is replaced on its own disk. A temporary file
    # with a name nobody can guess (F-016 of the 1.8.1 audit), taken away again when anything fails.
    target = os.path.realpath(path)
    descriptor, new = tempfile.mkstemp(prefix=os.path.basename(target) + '.', suffix='.sunshift-new', dir=os.path.dirname(target))
    try:
        with os.fdopen(descriptor, 'w') as stream:
            stream.write(text)
        if os.path.exists(target):
            os.chmod(new, os.stat(target).st_mode & 0o7777)
        else:
            # mkstemp makes the file private; a file made by open() would have followed the umask.
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(new, 0o666 & ~umask)
        os.replace(new, target)
    except BaseException:
        try:
            os.unlink(new)
        except FileNotFoundError:
            pass
        raise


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


def require_lines(lines):
    """Where the lines that require hypr.sunshift are. One inside a long comment (--[[ ... ]], --[==[ ... ]==])
    is a comment: it neither loads Sunshift nor is it Sunshift's to remove."""
    found, closing = [], None
    for i, line in enumerate(lines):
        rest = line
        if closing:
            end = rest.find(closing)
            if end < 0:
                continue
            rest, closing = rest[end + len(closing):], None
        elif REQUIRE.match(line):
            found.append(i)
        # Does a long comment start here and go on past the end of the line?
        while True:
            opened = LONG_COMMENT.match(rest, CODE.match(rest).end())
            if not opened:
                break  # no comment, or a line comment: the rest of the line
            closing = f']{opened[1]}]'
            end = rest.find(closing, opened.end())
            if end < 0:
                break
            rest, closing = rest[end + len(closing):], None
    return found


def required(path):
    with open(path) as stream:
        return 0 if require_lines(stream.read().split('\n')) else 1


def unrequire(path):
    with open(path) as stream:
        lines = stream.read().split('\n')
    at = require_lines(lines)
    if at:
        kept = 0
        for i in reversed(at):
            note = REQUIRE.match(lines[i])['note'] or ''
            opened = LONG_COMMENT.match(note)
            if opened and f']{opened[1]}]' not in note[opened.end():]:
                lines[i], kept = note, kept + 1  # a long comment that goes on below: its start stays
            else:
                del lines[i]
        i = at[-1] - (len(at) - 1)  # where the last one stood
        # install.sh added a blank line before its own line; take it away again.
        if not kept and i > 0 and lines[i - 1] == '' and lines[i:] in ([], ['']):
            del lines[i - 1]
        write(path, '\n'.join(lines))
    return 0


if __name__ == '__main__':
    sys.exit(dict(add=add, remove=remove, required=required, unrequire=unrequire)[sys.argv[1]](*sys.argv[2:]))
