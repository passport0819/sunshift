#!/usr/bin/python3
"""Take what Sunshift 1.9.x added to the user's own files out again: its rows in Omarchy's menu extension file and
the line in hyprland.lua that loaded its shortcuts. From the installer of 1.9.3; share/keys.py uses the same line
handling for the optional brightness shortcuts.

menu.py removable FILE                          exit 0: the file holds no Sunshift block, or one whole block; else 1
menu.py remove FILE                             take that block out (exit 1, file unchanged, when it is not whole)
menu.py required HYPRLAND-LUA                   exit 0: it requires hypr.sunshift (a line in a comment or a long
                                                string does not count), else 1
menu.py unrequire HYPRLAND-LUA                  take that line out again
menu.py own-lines SUNSHIFT-LUA                  exit 0: the shortcut file of 1.9 holds lines of the user's own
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
# A long comment (--[[ ... ]], --[==[ ... ]==]) or a long string ([[ ... ]], [=[ ... ]=]): both may span lines, and
# a line inside them is text, not code (release audit 14.12., A14).
LONG = re.compile(r'(?:--)?\[(=*)\[')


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


def blocks(text):
    """How many Sunshift blocks the text has begun, and how many of them are whole (begin and end mark)."""
    return text.count('// sunshift:begin'), len(BLOCK.findall(text))


def removable(path):
    with open(path) as stream:
        begun, whole = blocks(stream.read())
    return 0 if begun == whole <= 1 else 1


def remove(path):
    """Take out Sunshift's block. A block without its end mark, or more than one, is not guessed at: the file stays
    as it is and the exit code says so (release audit 14.12., A02/M3)."""
    with open(path) as stream:
        text = stream.read()
    begun, whole = blocks(text)
    if begun != whole or whole > 1:
        print(f"Error: Sunshift's rows in {path} have no end mark, or are there more than once, so the file was left "
              "as it is. Remove the rows between '// sunshift:begin' and '// sunshift:end' yourself, then try again.",
              file=sys.stderr)
        return 1
    if whole:
        write(path, BLOCK.sub('', text, count=1))
    return 0


def scan(line, closing=None):
    """Where a line of Lua leaves off: the closing bracket of a long comment or long string still open at its end,
    or None. Quoted strings and line comments end with the line."""
    i, n = 0, len(line)
    while True:
        if closing:
            end = line.find(closing, i)
            if end < 0:
                return closing
            i, closing = end + len(closing), None
            continue
        if i >= n:
            return None
        if line[i] in '"\'':
            quote, i = line[i], i + 1
            while i < n and line[i] != quote:
                i += 2 if line[i] == '\\' else 1
            i += 1
            continue
        opened = LONG.match(line, i)
        if opened:
            closing, i = f']{opened[1]}]', opened.end()
            continue
        if line.startswith('--', i):
            return None
        i += 1


def require_lines(lines, pattern=REQUIRE):
    """Where the lines that require hypr.sunshift are (or, with another pattern, another module). One inside a long
    comment or a long string is text: it neither loads Sunshift nor is it Sunshift's to remove."""
    found, closing = [], None
    for i, line in enumerate(lines):
        if closing is None and pattern.match(line):
            found.append(i)
        closing = scan(line, closing)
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


# The lines every install.sh from 1.3 to 1.9.4 wrote into hypr/sunshift.lua besides comments and lines naming Sunshift:
# the block that puts its night-light command in front on the PATH.
PATH_BLOCK = {
    'do', 'end', 'local found, paths = pcall(require, "default.hypr.paths")',
    'local omarchy = found and paths.omarchy_path or os.getenv("OMARCHY_PATH") or "/usr/share/omarchy"',
    'local seen, kept = {}, {}', 'for _, entry in ipairs(first) do', 'seen[entry] = true',
    'table.insert(kept, entry)',
    'for entry in (os.getenv("PATH") or "/usr/local/bin:/usr/bin"):gmatch("[^:]+") do',
    'if not seen[entry] then table.insert(kept, entry) end', 'hl.env("PATH", table.concat(kept, ":"))',
}


def own_lines(path):
    """Exit 0 when the shortcut file of 1.9 holds a line it did not write: a shortcut or setting of the user's own.
    The file then stays as it is, and so does the line in hyprland.lua that loads it (release audit 14.12., A15)."""
    with open(path, encoding='utf-8') as stream:
        for line in stream:
            line = line.strip()
            if not line or line.startswith('--') or 'sunshift' in line.lower() or line in PATH_BLOCK:
                continue
            if line.startswith('local first = {') and line.endswith('omarchy .. "/bin" }'):
                continue
            return 0
    return 1


if __name__ == '__main__':
    sys.exit(dict(removable=removable, remove=remove, required=required, unrequire=unrequire, own_lines=own_lines)[sys.argv[1].replace('-', '_')](*sys.argv[2:]))
