"""Keep the files of the old program that the user changed, before finish-update.sh removes them (cleanup.py).

changed.py [--preview] <list> <folder to keep them in> <program folder>...   The list (program-of-1-9.sha256) names each
file of the program and the SHA-256 it had in each release. A file with another one gets a second name in the folder,
at the same place in it, or with .1, .2 … behind it when that is taken. When one cannot be kept, the names made so far
go again and the run ends (exit 1).

A second name (a hard link), not a copy: the file is whole under it at every moment, and a run that was cut off finds
what an earlier one kept. A link of the user's own is made anew there, leading where it led.

--preview writes nothing: it prints "Would: Keep your changed version of <file> as <name>" for each."""
import filecmp
import hashlib
import os
import stat
import sys


def releases(path):
    """For each file of the program: its digests in the releases of 1.9 and before."""
    known = {}
    with open(path, encoding='utf-8') as stream:
        for line in stream:
            if not line.startswith('#'):
                digest, name = line.rstrip('\n').split('  ', 1)
                known.setdefault(name, set()).add(digest)
    return known


def changed(folder, known):
    """The program's files in this folder that are not as a release had them. What lies behind a link or in a folder
    that cannot be opened stays where it is (cleanup.py), so it is not looked at."""
    for name, digests in known.items():
        path = f'{folder}/{name}'
        parts = name.split('/')
        if any(os.path.islink('/'.join([folder, *parts[:n]])) for n in range(1, len(parts))):
            continue
        try:
            mode = os.lstat(path).st_mode
        except OSError:
            continue
        if stat.S_ISREG(mode):
            try:
                with open(path, 'rb') as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() in digests:
                        continue
            except OSError:
                pass  # not readable, so nobody can say that it is a release's
            yield name
        elif stat.S_ISLNK(mode):
            yield name


def target(link):
    """Where a link leads, said so that it holds from another folder too, and once this one is gone."""
    folder, name = os.path.split(os.path.join(os.path.realpath(os.path.dirname(link)), os.readlink(link)))
    # Only the folder is resolved: `..` after a link is the folder above the link's target.
    return os.path.join(os.path.realpath(folder), name) if name not in ('', '.', '..') else os.path.realpath(link)


def same(one, two):
    if os.path.islink(one) or os.path.islink(two):
        return os.path.islink(one) and os.path.islink(two) and target(one) == target(two)
    try:
        return os.path.isfile(two) and (os.path.samefile(one, two) or filecmp.cmp(one, two, shallow=False))
    except OSError:
        return False


def keep(known, to, folders, preview=False):
    kept, rooms, made = {}, [], []  # kept: the file under each name
    try:
        for folder in folders:
            for name in changed(folder, known):
                source, place, number = f'{folder}/{name}', f'{to}/{name}', 0
                while (place in kept or os.path.lexists(place)) and not same(source, kept.get(place, place)):
                    number += 1
                    place = f'{to}/{name}.{number}'
                if preview:
                    print(f'Would: Keep your changed version of {source} as {place}')
                elif not os.path.lexists(place):
                    rooms.append(os.path.dirname(place))
                    os.makedirs(rooms[-1], exist_ok=True)
                    if os.path.islink(source):
                        os.symlink(target(source), place)
                    else:
                        os.link(source, place)
                    made.append(place)
                kept[place] = source
    except OSError:
        for place in made:
            os.unlink(place)
        for room in rooms:
            try:
                os.removedirs(room)  # each folder that is empty again
            except OSError:
                pass
        raise


if __name__ == '__main__':
    arguments = sys.argv[1:]
    preview = arguments[:1] == ['--preview']
    if len(arguments) < 3 + preview:
        sys.exit('Usage: changed.py [--preview] <list> <folder to keep them in> <program folder>...')
    digests, to, *folders = arguments[preview:]
    try:
        keep(releases(digests), to, folders, preview)
    except OSError as error:
        sys.exit(f'changed.py: {error.filename2 or error.filename}: {error.strerror}')
