#!/usr/bin/python3
"""Starts Sunshift from the plugin's own folder: /usr/bin/python3 -P run.py <command> ...

The bar's service and panel start Python anew for every click, key press and look of the panel. Imported from here,
the program's compiled form is used again (a script run directly is compiled on every start). The compiled files go
to Sunshift's cache folder, never into the plugin's folder: `omarchy plugin update` and `omarchy plugin remove` find
it exactly as git made it."""
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
if not sys.dont_write_bytecode and not sys.pycache_prefix:
    cache = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
    sys.pycache_prefix = os.path.join(cache, 'sunshift', 'pycache')
sys.path.insert(0, here)
sys.argv[0] = 'sunshift'

import sunshift  # noqa: E402

sunshift.main()
