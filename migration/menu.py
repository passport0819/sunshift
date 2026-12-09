#!/usr/bin/python3
"""Take what Sunshift 1.9.x added to the user's own files out again: its rows in Omarchy's menu extension file and
the line in hyprland.lua that loaded its shortcuts. From the installer of 1.9.3; share/keys.py uses the same line
handling for the optional brightness shortcuts.

menu.py remove FILE
menu.py required HYPRLAND-LUA                   exit 0: it requires hypr.sunshift (a line in a comment does not count), else 1
menu.py unrequire HYPRLAND-LUA                  take that line out again
"""
import os
import re
import sys
import tempfile

# Any version's block: from a line break before the begin mark to the end of the end mark's line.
BLOCK = re.compile(r'\n[ \t]*// sunshift:begin.*?// sunshift:end(?: \(and this line break\)\n|[^\n]*)', re.S)
# The line that loads Sunshift's Lua module, however it was edited: spacing, quotes, with or without brackets
# (Lua allows `require "module"`), a trailing comment or semicolon.
REQUIRE = re.compile(r"""^\s*require\s*(?:\(\s*(["'])hypr\.sunshift\1\s*\)|(["'])hypr\.sunshift\2)\s*(?:;\s*)?(?P<note>--.*)?$""")
LONG_COMMENT = re.compile(r'--\[(=*)\[')
# Lua code up to its first comment: "--" inside a quoted string is text.
CODE = re.compile(r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^-"']|-(?!-))*""")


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


def remove(path):
    with open(path) as stream:
        text = stream.read()
    write(path, BLOCK.sub('', text, count=1))
    return 0


def require_lines(lines, pattern=REQUIRE):
    """Where the lines that require hypr.sunshift are (or, with another pattern, another module). One inside a long comment (--[[ ... ]], --[==[ ... ]==])
    is a comment: it neither loads Sunshift nor is it Sunshift's to remove."""
    found, closing = [], None
    for i, line in enumerate(lines):
        rest = line
        if closing:
            end = rest.find(closing)
            if end < 0:
                continue
            rest, closing = rest[end + len(closing):], None
        elif pattern.match(line):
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


def required(path, pattern=REQUIRE):
    with open(path) as stream:
        return 0 if require_lines(stream.read().split('\n'), pattern) else 1


def unrequire(path, pattern=REQUIRE):
    with open(path) as stream:
        lines = stream.read().split('\n')
    at = require_lines(lines, pattern)
    if at:
        kept = 0
        for i in reversed(at):
            note = pattern.match(lines[i])['note'] or ''
            opened = LONG_COMMENT.match(note)
            if opened and f']{opened[1]}]' not in note[opened.end():]:
                lines[i], kept = note, kept + 1  # a long comment that goes on below: its start stays
            else:
                del lines[i]
        i = at[-1] - (len(at) - 1)  # where the last one stood
        # The line was added after a blank line; take that away again.
        if not kept and i > 0 and lines[i - 1] == '' and lines[i:] in ([], ['']):
            del lines[i - 1]
        write(path, '\n'.join(lines))
    return 0


if __name__ == '__main__':
    sys.exit(dict(remove=remove, required=required, unrequire=unrequire)[sys.argv[1]](*sys.argv[2:]))
