"""The optional Super + brightness shortcuts, added and removed by a button in the panel's settings.

Hyprland reads shortcuts only from its settings, so this is the one place where Sunshift writes into Hyprland's
settings, and only when asked: a file of its own (hypr/sunshift_keys.lua) and one line in hyprland.lua that loads it.
(The other change outside its own folders, also only when asked, is Omarchy's night-light icon: share/indicator.py.)
Both are harmless without Sunshift: the line ignores a missing file, and the keys call the bar quietly
(omarchy-shell -q), which does nothing when the plugin is gone. Lines the user adds to that file are theirs and stay
(docs/DETAILS.md says how to take the keys out by hand)."""
import importlib.util
import json
import os
from pathlib import Path
import re

FILE = 'sunshift_keys.lua'
LINE = 'pcall(require, "hypr.sunshift_keys") -- Sunshift: Super + brightness keys'
# That line, however it was edited: spacing, quotes, a semicolon, another comment, or as a plain require like the other
# lines of hyprland.lua (with or without brackets; LOADS). A plain require for a file of the user's own is theirs too, so
# there only the form Sunshift writes counts (WRITTEN).
WRITTEN = re.compile(r"""^\s*pcall\s*\(\s*require\s*,\s*(["'])hypr\.sunshift_keys\1\s*\)\s*(?:;\s*)?(?P<note>--.*)?$""")
LOADS = re.compile(r"""^\s*(?:pcall\s*\(\s*require\s*,\s*(["'])hypr\.sunshift_keys\1\s*\)|"""
                   r"""require\s*(?:\(\s*(["'])hypr\.sunshift_keys\2\s*\)|(["'])hypr\.sunshift_keys\3))\s*(?:;\s*)?(?P<note>--.*)?$""")
COMMAND = 'omarchy-shell -q passport0819.sunshift brightness'
KEYS = f'''-- Written by Sunshift (the button "Add Super + brightness keys" in its panel). Take it away with the same
-- button, or by hand: delete this file and the line in hyprland.lua that loads it.
-- Super + brightness keys dim the picture below the screen's own minimum (Sunshift's Brightness slider).
o.bind("SUPER + XF86MonBrightnessUp", "Sunshift: brighter", "{COMMAND} up", {{ locked = true, repeating = true }})
o.bind("SUPER + XF86MonBrightnessDown", "Sunshift: darker", "{COMMAND} down", {{ locked = true, repeating = true }})
-- Omarchy's own brightness-up key stays as it is; Sunshift listens to it as well, so pressing it at full
-- brightness ends the dimming (the screen cannot get brighter, so Sunshift would not notice otherwise).
o.bind("XF86MonBrightnessUp", "Sunshift: end the dimming at full brightness", "{COMMAND} key", {{ locked = true }})
'''
SUPER = 64  # Hyprland's number for Super alone
TAKEN = 'Super + brightness keys are already used on your desktop, so Sunshift adds none.'


def lua():
    """The handling of lines in hyprland.lua (comments, long comments, a careful write) that took Sunshift 1.9's own
    line out again: the same code, used here with another line."""
    spec = importlib.util.spec_from_file_location('sunshift_lua_lines', Path(__file__).resolve().parent.parent / 'migration' / 'menu.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def hypr():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'hypr'


def taken(binds):
    """Whether another shortcut than Sunshift's own is on Super + a brightness key. Hyprland 0.57.1 reports the bare
    key ("XF86MonBrightnessUp"); a key given with its modifiers is read by its last part (Carbon on 1.9.2, F-001)."""
    for bind in binds:
        if not isinstance(bind, dict) or bind.get('modmask') != SUPER:
            continue
        key = re.sub(r'^.* \+ ', '', str(bind.get('key') or ''))
        if re.fullmatch(r'XF86MonBrightness(Up|Down)', key, re.I) and not str(bind.get('description') or '').startswith('Sunshift'):
            return True
    return False


def desktop_binds():
    """The desktop's shortcuts, or None without an answer that can be read (Hyprland 0.56.0 gave invalid JSON)."""
    import subprocess
    try:
        done = subprocess.run(['hyprctl', 'binds', '-j'], capture_output=True, text=True, timeout=5)
        binds = json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return binds if isinstance(binds, list) else None


def config_errors():
    """What Hyprland says about errors in its settings, or ''."""
    import subprocess
    try:
        errors = subprocess.run(['hyprctl', 'configerrors'], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return ''
    text = errors.stdout.strip() if errors.returncode == 0 else ''
    return '' if 'no errors' in text else text


def reload():
    """Hyprland reads its settings again."""
    import subprocess
    try:
        subprocess.run(['hyprctl', 'reload'], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass


HEADER = KEYS.split(' (')[0]  # '-- Written by Sunshift'
SHORTCUTS = [line for line in KEYS.splitlines() if line.startswith('o.bind(')]
# The first line of the file once Sunshift's keys are gone and the user's own lines stay: a whole sentence (the first
# line of KEYS alone stops mid-sentence), beginning with HEADER so the file is still known as Sunshift's. A line of
# the file, not a message for the panel, so it is not translated (it ends with its newline, as KEYS does).
KEPT_HEADER = HEADER + '; its keys are removed, the lines below are your own and stay.\n'


def foreign(file):
    """Whether the file is one of the user's own: a link (Sunshift never writes one, so it is neither replaced nor
    removed; release audit 14.12., A15), or a file that does not begin with Sunshift's header line. A file that cannot
    be read or is not UTF-8 is not Sunshift's either, so it stays (release re-audit 13.12., F-006)."""
    if file.is_symlink():
        return True
    if not file.is_file():
        return False
    try:
        return not file.read_text(encoding='utf-8').startswith(HEADER)
    except (OSError, UnicodeError):
        return True


def own_lines(text):
    """The lines of Sunshift's file that Sunshift did not write: comments and shortcuts the user added below its
    header. Sunshift's own are exactly the lines it wrote (KEYS, the same since the shortcuts came with 2.0; a line
    that changes in a later version is added here as written before) and its header line. Any other line is the
    user's, also one that calls or names Sunshift: a key of their own for a Sunshift command (Codex release review
    15.12., F-001)."""
    ours = set(KEYS.splitlines())
    # The header is the file's first line, in any version's wording; a note further down that begins like it is the
    # user's (Codex re-audit 15.12.).
    return [line for number, line in enumerate(text.splitlines())
            if line.strip() and line not in ours and not (number == 0 and line.startswith(HEADER))]


def current(file):
    """The text of Sunshift's file, or '' when there is none."""
    try:
        if not file.is_file() or file.is_symlink():
            return ''
        with file.open(encoding='utf-8', newline='') as stream:  # its line ends as they are
            return stream.read()
    except (OSError, UnicodeError):
        return ''


def change(tools, step, file, *how):
    """A change of one file (tools: lua()), which is left as it is when something else saved it meanwhile."""
    try:
        step(file, *how)
    except tools.Changed:
        raise ValueError(f'{file} was changed meanwhile, so Sunshift left it as it is. Try again.') from None


def like(text, new):
    """The new text with the line ends of the old one."""
    return new.replace('\n', '\r\n') if '\r\n' in text else new


def line_for(file):
    """What to look for in hyprland.lua as Sunshift's line, by whose file it loads."""
    return WRITTEN if foreign(file) else LOADS


def loaded(main, line=LOADS):
    try:
        return lua().required(main, line) == 0
    except (OSError, UnicodeError):  # required() says 2 for a file it cannot read: not loaded either
        return False


def installed():
    """Whether the shortcuts are set up: the file holds Sunshift's own three, as it wrote them, and hyprland.lua loads
    it. A key of the user's that calls the same command is not them: after Remove it stays, and the panel offers Add
    again (Codex re-audit 15.12., F-009)."""
    folder = hypr()
    lines = current(folder / FILE).splitlines()
    return all(shortcut in lines for shortcut in SHORTCUTS) and loaded(folder / 'hyprland.lua')


def load(tools, main):
    text = tools.lua_text(main)
    change(tools, tools.write, main, text + like(text, '\n' + LINE + '\n'), text)


def add():
    folder = hypr()
    main = folder / 'hyprland.lua'
    if not main.is_file():
        raise ValueError(f'{main} does not exist, so nothing would load the shortcuts. Sunshift changed nothing.')
    if foreign(folder / FILE):
        raise ValueError(f'{folder / FILE} is not Sunshift\'s own file, so Sunshift does not replace it. Move or rename it, '
                         'then try again. Sunshift changed nothing.')
    binds = desktop_binds()
    if binds is not None and taken(binds):
        raise ValueError(TAKEN)
    before = config_errors()
    tools = lua()
    # Lines the user added to Sunshift's file stay, below Sunshift's own (release audit 14.12., A15).
    text = current(folder / FILE)
    mine = own_lines(text)
    change(tools, tools.write, folder / FILE, like(text, KEYS + ''.join(line + '\n' for line in mine)), text)
    if not loaded(main):
        load(tools, main)
    reload()
    errors = config_errors()
    if errors and errors != before:
        # Not left behind: a settings error would show on every start of the desktop. Errors that were there before
        # are not Sunshift's.
        remove()
        raise ValueError(f'Hyprland reported an error with the shortcuts, so they were taken out again: {errors.splitlines()[0]}')
    note = ('Super + brightness keys added' if binds is not None else
            'Super + brightness keys added · could not check whether they were already in use')
    return dict(shortcuts=True, note=note)


def remove():
    """Takes Sunshift's shortcuts out. Its file goes with the line that loads it, unless the user added lines of their
    own to it: then only Sunshift's lines go, and the file and the line stay for the user's (release audit 14.12.,
    A15). A file or link of the user's own is never touched; only the line that would load it goes."""
    folder = hypr()
    main = folder / 'hyprland.lua'
    file = folder / FILE
    text = '' if foreign(file) else current(file)
    mine = own_lines(text)
    tools = lua()
    if mine:
        change(tools, tools.write, file, like(text, KEPT_HEADER + ''.join(line + '\n' for line in mine)), text)
        reload()
        return dict(shortcuts=False, note=f'Super + brightness keys removed · your own lines stay in {file}')
    line = line_for(file)
    was_loaded = main.is_file() and loaded(main, line)
    if was_loaded:
        change(tools, tools.unrequire, main, line)
    if not foreign(file):
        if current(file) != text:  # a line of the user's saved just now: it stays, and stays loaded
            if was_loaded:
                load(tools, main)
            raise ValueError(f'{file} was changed meanwhile, so Sunshift left it as it is. Try again.')
        file.unlink(missing_ok=True)
    reload()
    return dict(shortcuts=False, note='Super + brightness keys removed')
