"""remove_known of common.sh: remove only the named files of Sunshift 1.9, never through a link, never a tree.

cleanup.py [--preview] <folder> <name or pattern>...   A name may lie in sub-folders (vendor/astral/sun.py); only its last part
may be a pattern. Sub-folders are done first and the plain names after them in the order given, and the first file
that cannot be removed ends the run (exit 1, one line that names it): the files a folder of 1.9 is known by come last
in the list, so a second run finds the folder again. A folder is removed once it is empty. Whatever else is there
stays, and so does a folder that is a link or cannot be opened. A folder that cannot be opened may be the user's own
or 1.9's, which nobody can tell from outside: it does not stop the run, and a note names it.

--preview goes through the same steps and removes nothing: it prints "Would: Remove <path>" for each file, link and
folder the real run would remove (a folder when everything in it would go), and the same notes."""
import errno
import fnmatch
import os
import re
import stat
import sys

# What places.py up to 1.8.3 made beside the lists: its lock, an index named by 12 hex digits, and one being written.
# A pattern in places/ takes only these, so a file of the user's own that happens to match it stays.
PLACES_INDEX = re.compile(r'\.index\.lock|index-[0-9a-f]{12}\.sqlite(-journal|-shm|-wal)?|\.index-[0-9a-f]{12}\.sqlite\.[0-9]+')
NOT_OURS = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.EACCES)  # gone, a file, a link, or closed to us: it stays


def named(error, path):
    """The same error with the whole path, for the one line the panel shows."""
    return OSError(error.errno, os.strerror(error.errno), path)


def clean(parent, directory, patterns, shown, closed, preview=None):
    """Every lookup is relative to an open folder, so a link put in the way meanwhile is not followed either.
    closed collects the folders that could not be opened. With preview (a list), nothing is removed: the paths that
    would be go into it, and the result says whether this folder would be removed too."""
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    except OSError as error:
        if error.errno in NOT_OURS:
            if error.errno == errno.EACCES:
                closed.append(shown)
            return
        raise named(error, shown) from None
    try:
        try:
            names = os.listdir(fd)
        except OSError as error:
            raise named(error, shown) from None
        files, children = [], {}
        for pattern in patterns:
            head, sep, tail = pattern.partition('/')
            if sep:
                children.setdefault(head, []).append(tail)
            else:
                files.append(head)
        going = set()  # preview: what of this folder would be gone
        for child, members in children.items():
            if clean(fd, child, members, f'{shown}/{child}', closed, preview):
                going.add(child)
        for pattern in files:
            wide = any(sign in pattern for sign in '*?[')
            for name in fnmatch.filter(names, pattern) if wide else [pattern]:
                if wide and directory == 'places' and not PLACES_INDEX.fullmatch(name):
                    continue
                if name in going:
                    continue  # preview: a file two patterns name is looked at once
                try:
                    mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
                    if stat.S_ISREG(mode) or stat.S_ISLNK(mode):
                        if preview is None:
                            os.unlink(name, dir_fd=fd)
                        else:
                            preview.append(f'{shown}/{name}')
                            going.add(name)
                except FileNotFoundError:
                    pass
                except OSError as error:
                    raise named(error, f'{shown}/{name}') from None
        if preview is not None:
            if set(names) <= going:
                preview.append(shown)
                return True
            return False
        try:
            os.rmdir(directory, dir_fd=parent)
        except OSError:
            pass  # not empty: what is left is the user's
    finally:
        os.close(fd)


def main(folder, *files, preview=False):
    if any(part in ('', '.', '..') for file in files for part in file.split('/')):
        sys.exit('cleanup.py: unsafe name')
    # Python leaves compiled copies beside the modules. Only those of 1.9's own modules go, not a whole __pycache__.
    compiled = [os.path.join(os.path.dirname(file), '__pycache__', os.path.basename(file)[:-3] + '.cpython-[0-9]*.pyc')
                for file in files if file.endswith('.py')]
    closed = []
    would = [] if preview else None
    try:
        clean(None, folder, [*compiled, *files], folder, closed, would)
    except OSError as error:
        sys.exit(f'cleanup.py: {error.filename or folder}: {error.strerror}')
    for path in would or ():
        print(f'Would: Remove {path}')
    for path in closed:
        print(f'Note: {path} could not be opened, so it stays as it is. Files of Sunshift 1.9 that may be in it are '
              'not removed; to remove them yourself, make the folder readable and writable first.')
    # The other note only for what could be looked at: a folder that stays for a closed one in it holds no file
    # that is known to be the user's.
    kept = {path[len(folder) + 1:].split('/')[0] for path in closed if path != folder}
    try:
        others = closed != [folder] and set(os.listdir(folder)) - kept
        if would:  # nothing was removed: what would go does not count
            others = others and others - {path[len(folder) + 1:].split('/')[0] for path in would if path != folder}
    except OSError:
        others = False  # gone, or a link or file of that name: nothing of 1.9 was there to tidy
    if others:
        print(f'Note: {folder} holds files Sunshift 1.9 did not put there, so they stay, and so does the folder.')


if __name__ == '__main__':
    arguments = sys.argv[1:]
    preview = arguments[:1] == ['--preview']
    if len(arguments) < 1 + preview:
        sys.exit('Usage: cleanup.py [--preview] <folder> <name or pattern>...')
    main(*arguments[preview:], preview=preview)
