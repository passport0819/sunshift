"""Lines of the user's own hyprland.lua, found, added and taken out with care, for the optional brightness shortcuts
(share/keys.py): what stands in a comment or a long string is text, line ends and bytes that are no UTF-8 stay as they
are, a linked file stays linked, and a file that something else saved meanwhile is left as it is. (Up to 2.4 also what
took Sunshift 1.9's own lines out again.) The pattern given is that of the line meant; its group "note" is the comment
behind it."""
import itertools
import os
import re
import sys
import tempfile

LONG_COMMENT = re.compile(r'--\[(=*)\[')
# A long comment (--[[ ... ]], --[==[ ... ]==]) or a long string ([[ ... ]], [=[ ... ]=]): both may span lines, and
# a line inside them is text, not code (release audit 14.12., A14).
LONG = re.compile(r'(?:--)?\[(=*)\[')
QUOTES = ('"', "'")
BLANKS = ' \t\v\f'
LINE_END = re.compile('\r\n|\n\r|\n|\r')  # what ends a line for Lua: a carriage return alone, too (review of 2.5)


def _sync_folder(folder):
    # The folder's entry reaches the disk too; a file system that refuses is no error, the file is in place.
    try:
        descriptor = os.open(folder, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _umask():
    """The process umask, read without changing it (os.umask can only read by setting). 0o022 when it cannot be read."""
    try:
        with open('/proc/self/status', encoding='ascii') as stream:
            for line in stream:
                if line.startswith('Umask:'):
                    return int(line.split()[1], 8)
    except (OSError, ValueError, IndexError):
        pass
    return 0o022


class Changed(Exception):
    """The file is not the one that was read any more: something else saved it meanwhile, so it is left as it is."""


def write(path, text, expected=None):
    """The file's new text. expected: the text it was made from ('' when there was no file), looked at once more right
    before the file is replaced, so that a version saved meanwhile is not lost (what is left is the moment between
    that look and the replacement, which no program can close)."""
    # Beside the real file, so a linked file stays linked and is replaced on its own disk. A temporary file
    # with a name nobody can guess (F-016 of the 1.8.1 audit), taken away again when anything fails.
    target = os.path.realpath(path)
    descriptor, new = tempfile.mkstemp(prefix=os.path.basename(target) + '.', suffix='.sunshift-new', dir=os.path.dirname(target))
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8', errors='surrogateescape', newline='') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())  # on the disk before it replaces the user's file
        if os.path.exists(target):
            os.chmod(new, os.stat(target).st_mode & 0o7777)
        else:
            # mkstemp makes the file private; a file made by open() would have followed the umask.
            os.chmod(new, 0o666 & ~_umask())
        if expected is not None and (os.path.realpath(path) != target or (lua_text(target) if os.path.exists(target) else '') != expected):
            raise Changed(f'{path} was changed meanwhile')
        os.replace(new, target)
        _sync_folder(os.path.dirname(target))
    except BaseException:
        try:
            os.unlink(new)
        except FileNotFoundError:
            pass
        raise


def quoted(line, i, quote):
    """The rest of a quoted string from i on: where it ends, and what is still open at the end of the line (or None). It
    goes on below after a backslash before the line end, or after \\z, which skips the blanks and line ends that follow
    (re-audit of 2.5, F-013); quote is then the quote mark, with a z while those are skipped."""
    n = len(line)
    while True:
        if quote.endswith('z'):
            while i < n and line[i] in BLANKS:
                i += 1
            if i >= n:
                return n, quote
            quote = quote[0]
        if i >= n:
            return n, None  # not closed on its line, which Lua refuses: the next line is code again
        if line[i] == quote:
            return i + 1, None
        if line[i] != '\\':
            i += 1
        elif i + 1 >= n:
            return n, quote
        else:
            quote += 'z' * (line[i + 1] == 'z')
            i += 2


def scan(line, closing=None):
    """Where a line of Lua leaves off: the closing bracket of a long comment or long string still open at its end, the
    quote mark of a string that goes on below (quoted), or None. Line comments end with the line."""
    i, n = 0, len(line)
    while True:
        if closing and closing[0] in QUOTES:
            i, closing = quoted(line, i, closing)
            if closing:
                return closing
            continue
        if closing:
            end = line.find(closing, i)
            if end < 0:
                return closing
            i, closing = end + len(closing), None
            continue
        if i >= n:
            return None
        if line[i] in QUOTES:
            i, closing = i + 1, line[i]
            continue
        opened = LONG.match(line, i)
        if opened:
            closing, i = f']{opened[1]}]', opened.end()
            continue
        if line.startswith('--', i):
            return None
        i += 1


def require_lines(lines, pattern):
    """Where the lines are that the pattern matches. One inside a long comment, a long string or a quoted string over
    several lines is text: it neither loads anything nor is it Sunshift's to remove."""
    found, closing = [], None
    for i, line in enumerate(lines):
        if closing is None and pattern.match(line):
            found.append(i)
        closing = scan(line, closing)
    return found


def lua_text(path):
    """hyprland.lua as text. Line ends stay as they are, and bytes that are not UTF-8 (a comment
    saved in an older encoding) are carried through and written back as they were: they must not make the file look as
    if it did not load Sunshift's shortcuts (Codex re-audit 15.12., F-013)."""
    with open(path, encoding='utf-8', errors='surrogateescape', newline='') as stream:
        return stream.read()


def required(path, pattern):
    """Exit 0: the line is there; 1: it is not; 2: the file could not be read, which is neither."""
    try:
        text = lua_text(path)
    except OSError as error:
        print(f'Error: {path} could not be read: {error.strerror}', file=sys.stderr)
        return 2
    return 0 if require_lines(LINE_END.split(text), pattern) else 1


def kept(note):
    """Whether the comment behind the line has to stay: a long one that goes on below, or one closed on this line with
    code of the user's own behind it (review of 2.5, F-008)."""
    while opened := LONG_COMMENT.match(note):
        end = note.find(f']{opened[1]}]', opened.end())
        if end < 0:
            return True
        note = note[end + len(opened[1]) + 2:].lstrip(' \t;')
    return bool(note) and not note.startswith('--')


def unrequire(path, pattern):
    """Take the lines the pattern matches out again."""
    text = lua_text(path)
    lines, ends = LINE_END.split(text), LINE_END.findall(text)  # one end less than lines

    def drop(i):
        # With its end; the last line, which may have none, with the end before it.
        del lines[i]
        if ends:
            del ends[min(i, len(ends) - 1)]
    at = require_lines(lines, pattern)
    if at:
        stay = 0
        for i in reversed(at):
            note = pattern.match(lines[i])['note'] or ''
            if kept(note):
                lines[i], stay = note, stay + 1
            else:
                drop(i)
        i = at[-1] - (len(at) - 1)  # where the last one stood
        # The line was added after a blank line; take that away again.
        if not stay and i > 0 and lines[i - 1] == '' and lines[i:] in ([], ['']):
            drop(i - 1)
        write(path, ''.join(line + end for line, end in itertools.zip_longest(lines, ends, fillvalue='')), text)
    return 0
