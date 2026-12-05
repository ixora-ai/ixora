"""
File systems
============

The files a manifest agent reads and writes across runs (``filesystem`` in its
manifest): agno's shared Company file tree and an agno ``FileSystem`` store of
its own, user, or shared by name. :mod:`filesystems.attach` builds the tools,
:mod:`filesystems.stores` holds who owns a shared store and whether it is
private, and :mod:`filesystems.router` serves ``/file-stores``. See
``docs/filesystems.md``.
"""
