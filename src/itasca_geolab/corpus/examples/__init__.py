"""Official example-script catalog: loader for the ``examples_docs`` index.

This is a *pointer* corpus. The 896 official example scripts stay in the
Itasca install (``exe64/doc/docDataFiles/``); the corpus holds one catalog
entry per script -- file name, engine, dimension, dialect, the manual page
that shows it, and the install path to read. Nothing here reads a script's
bytes as part of indexing, so the corpus is engine-independent and no
install is required to build or search it.
"""

from itasca_geolab.corpus.examples.loader import ExamplesLoader

__all__ = ["ExamplesLoader"]
