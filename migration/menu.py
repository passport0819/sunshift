#!/usr/bin/python3
"""Take what Sunshift 1.9.x added to the user's own files out again: its rows in Omarchy's menu extension file and
the line in hyprland.lua that loaded its shortcuts. From the installer of 1.9.3; share/keys.py uses the same line
handling for the optional brightness shortcuts.

menu.py removable FILE                          exit 0: the file holds no Sunshift block, or one whole block; else 1
menu.py remove FILE                             take that block out (exit 1, file unchanged, when it is not whole)
menu.py removed FILE                            print the file as it would be after "remove", and write nothing (the
                                                preview of the update; the same rules, the same exit codes)
menu.py own-rows FILE                           exit 0: that block holds a line 1.9 did not write
menu.py required HYPRLAND-LUA                   exit 0: it requires hypr.sunshift (a line in a comment or a long
                                                string does not count), else 1
menu.py unrequire HYPRLAND-LUA                  take that line out again
menu.py own-lines SUNSHIFT-LUA                  exit 0: the shortcut file of 1.9 holds lines of the user's own

remove and unrequire exit with 3 when the file was saved by something else meanwhile: it is then left as it is.
"""
import json
import os
import re
import shlex
import sys
import tempfile

# Any version's block: from a line break before the begin mark to the end of the end mark's line.
BLOCK = re.compile(r'\r?\n[ \t]*// sunshift:begin.*?// sunshift:end(?: \(and this line break\)\r?\n|[^\r\n]*)', re.S)
# The line that loads Sunshift's Lua module, however it was edited: spacing, quotes, with or without brackets
# (Lua allows `require "module"`), a trailing comment or semicolon.
REQUIRE = re.compile(r"""^\s*require\s*(?:\(\s*(["'])hypr\.sunshift\1\s*\)|(["'])hypr\.sunshift\2)\s*(?:;\s*)?(?P<note>--.*)?$""")
LONG_COMMENT = re.compile(r'--\[(=*)\[')
# A long comment (--[[ ... ]], --[==[ ... ]==]) or a long string ([[ ... ]], [=[ ... ]=]): both may span lines, and
# a line inside them is text, not code (release audit 14.12., A14).
LONG = re.compile(r'(?:--)?\[(=*)\[')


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
    # Beside the real file, so a linked menu file stays linked and is replaced on its own disk. A temporary file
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


def blocks(text):
    """How many Sunshift blocks the text has begun, and how many of them are whole (begin and end mark)."""
    return text.count('// sunshift:begin'), len(BLOCK.findall(text))


def removable(path):
    begun, whole = blocks(lua_text(path))
    return 0 if begun == whole <= 1 else 1


def without_block(path):
    """(the file's text, the text with Sunshift's block taken out), or None after the message when the block is not
    whole. The same two texts for the real removal and for its preview."""
    text = lua_text(path)
    begun, whole = blocks(text)
    if begun != whole or whole > 1:
        print(f"Error: Sunshift's rows in {path} have no end mark, or are there more than once, so the file was left "
              "as it is. Remove the rows between '// sunshift:begin' and '// sunshift:end' yourself, then try again.",
              file=sys.stderr)
        return None
    return text, BLOCK.sub('', text, count=1)


def remove(path):
    """Take out Sunshift's block. A block without its end mark, or more than one, is not guessed at: the file stays
    as it is and the exit code says so (release audit 14.12., A02/M3)."""
    texts = without_block(path)
    if texts is None:
        return 1
    if texts[0] != texts[1]:
        write(path, texts[1], texts[0])
    return 0


def removed(path):
    """What `remove` would leave in the file, printed; nothing is written (the preview of the update)."""
    texts = without_block(path)
    if texts is None:
        return 1
    sys.stdout.buffer.write(texts[1].encode('utf-8', errors='surrogateescape'))
    sys.stdout.buffer.flush()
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


def lua_text(path):
    """hyprland.lua (or the menu file) as text. Line ends stay as they are, and bytes that are not UTF-8 (a comment
    saved in an older encoding) are carried through and written back as they were: they must not make the file look as
    if it did not load Sunshift (Codex re-audit 15.12., F-013), or as if its rows had no end mark (independent grading
    of 2.1)."""
    with open(path, encoding='utf-8', errors='surrogateescape', newline='') as stream:
        return stream.read()


def required(path, pattern=REQUIRE):
    """Exit 0: the line is there; 1: it is not; 2: the file could not be read, which is neither."""
    try:
        text = lua_text(path)
    except OSError as error:
        print(f'Error: {path} could not be read: {error.strerror}', file=sys.stderr)
        return 2
    return 0 if require_lines(text.split('\n'), pattern) else 1


def unrequire(path, pattern=REQUIRE):
    text = lua_text(path)
    lines = text.split('\n')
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
        if not kept and i > 0 and lines[i - 1] in ('', '\r') and lines[i:] in ([], ['']):
            del lines[i - 1]
        if lines and not text.endswith('\r'):
            lines[-1] = lines[-1].removesuffix('\r')  # half a line end, when the last line went and had none
        write(path, '\n'.join(lines), text)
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


# Its comments, the same in every one of those versions (1.3 wrote the first and the last three only).
COMMENTS_OF_1_9 = {
    "-- Written by Sunshift's install.sh, removed by uninstall.sh.",
    '-- Super + Alt + N was already used when Sunshift was installed.',
    "-- Super + brightness keys dim the picture below the screen's own minimum (Sunshift's brightness slider).",
    '-- Super + brightness keys were already used when Sunshift was installed.',
    "-- Omarchy's own night-light script would set the temperature behind Sunshift's back, so",
    '-- omarchy-toggle-nightlight reaches Sunshift instead. This folder holds only that command;',
    "-- Omarchy's commands stay in front of everything else, as Omarchy arranges them.",
}


def folders_of_1_9():
    """The home folder, and the program folder 1.9 used."""
    home = os.environ.get('HOME', '')
    return home, (os.environ.get('XDG_DATA_HOME') or home + '/.local/share') + '/sunshift'


def rows_of_1_9():
    """The lines of its block in the menu file, exactly as the install.sh of 1.3 to 1.9.4 wrote them on this computer:
    the marks, and one row or two, depending on the rows Omarchy itself had."""
    home, data = folders_of_1_9()
    command, status = shlex.quote(home + '/.local/bin/sunshift') + ' toggle', shlex.quote(data + '/omarchy-bin/omarchy-toggle-nightlight')

    def check(test):
        return f"[[ $({status} --status) {test} *'\"enabled\":true'* ]]"
    rows = {'': dict(icon='\U000f05a8', label='Sunshift pause / resume', action=command),
            '-on': dict(icon='\U000f0594', label='Resume Sunshift', when=check('!='), action=command),
            '-off': dict(icon='\U000f05a8', label='Pause Sunshift', when=check('=='), action=command)}
    return {'// sunshift:begin (removed by Sunshift uninstall.sh)', '// sunshift:end', '// sunshift:end (and this line break)',
            *(f'"trigger.toggle.nightlight{name}": {json.dumps(row)},' for name, row in rows.items())}


def own_rows(path):
    """Exit 0 when a line of Sunshift's block is not one of 1.9's: a row or note the user added or changed there. The
    block goes as a whole, so finish-update.sh keeps the file as it was first."""
    block, ours = BLOCK.search(lua_text(path)), rows_of_1_9()
    return 0 if block and any(line.strip() and line.strip() not in ours for line in block[0].splitlines()) else 1


def filled_of_1_9():
    """The lines it filled in, exactly as its install.sh wrote them on this computer: its four shortcuts, each with
    the installed command's path (quoted for the shell by jq's @sh, then for Lua by @json), and the folder of its
    night-light command. Exactly: a line with another path in it, also one that ends the same, was changed by the
    user (Codex re-audits 15.12., F-001)."""
    home, data = folders_of_1_9()

    def lua(text):
        return json.dumps(text, ensure_ascii=False)

    def run(words):
        return lua("'" + (home + '/.local/bin/sunshift').replace("'", "'\\''") + "' " + words)
    return {
        f'o.bind("SUPER + ALT + N", "Sunshift: pause / resume", {run("toggle")})',
        f'o.bind("SUPER + XF86MonBrightnessUp", "Sunshift: brighter", {run("brightness up")}, {{ locked = true, repeating = true }})',
        f'o.bind("SUPER + XF86MonBrightnessDown", "Sunshift: darker", {run("brightness down")}, {{ locked = true, repeating = true }})',
        f'o.bind("XF86MonBrightnessUp", "Sunshift: end the dimming at full brightness", {run("brightness key")}, {{ locked = true }})',
        f'local first = {{ {lua(data + "/omarchy-bin")}, omarchy .. "/bin" }}',
    }


def own_lines(path):
    """Exit 0 when the shortcut file of 1.9 holds a line it did not write: a shortcut, setting or comment of the
    user's own. The file then stays as it is, and so does the line in hyprland.lua that loads it (release audit
    14.12., A15). Only the lines 1.9 wrote, as it wrote them, are its own: a line of the user's that calls or names
    Sunshift keeps the file too (Codex release review 15.12., F-001)."""
    filled = filled_of_1_9()
    try:
        with open(path, encoding='utf-8') as stream:
            for line in stream:
                line = line.strip()
                if not line or line in COMMENTS_OF_1_9 or line in PATH_BLOCK or line in filled:
                    continue
                return 0
    except (OSError, UnicodeError):
        # Not readable to the end (another text encoding, no permission): 1.9 wrote plain UTF-8, so what is in it is
        # the user's, and the file stays (Codex re-audit 15.12., F-012).
        return 0
    return 1


if __name__ == '__main__':
    try:
        sys.exit(dict(removable=removable, remove=remove, removed=removed, required=required, unrequire=unrequire, own_lines=own_lines,
                      own_rows=own_rows)[sys.argv[1].replace('-', '_')](*sys.argv[2:]))
    except Changed as changed:
        print(f'Error: {changed}', file=sys.stderr)
        sys.exit(3)
