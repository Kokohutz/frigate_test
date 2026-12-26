"""The last thing that the fork server loads, see frigate/__main__.py.

The processes that it starts share the memory of everything it has loaded, until they
write to it. The garbage collector writes to every object that it looks at, which would
leave each process with a copy of its own. So it doesn't look at these any more.
"""

import gc

gc.freeze()
