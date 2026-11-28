"""Which folder "Open in File Manager" opens for an album or an artist. No GTK.

Songs are mapped into the local music folder (covers.song_folder: missing folders,
streams and paths that leave the music folder are ignored). One folder is chosen:
  - the songs' common folder, unless that is the music folder itself
    (Artist/Album/CD1 + Artist/Album/CD2 -> Artist/Album; Artist/A + Artist/B -> Artist);
  - otherwise, for an artist (e.g. one with an album in "Compilations"), the
    parent folder holding most of the songs, if that is not the music folder;
  - otherwise (and always for one album) the folder holding most of the songs.
"""
import os
from collections import Counter

from .covers import song_folder


def folder_to_open(music_dir, uris, album=False):
    """Absolute folder to show for these songs (one album if `album`, else an artist
    or several albums), or None if none is in the music folder."""
    counts = Counter()
    for uri in uris:
        folder = song_folder(music_dir, uri)
        if folder is not None:
            counts[folder] += 1
    if not counts:
        return None
    if len(counts) == 1:
        return next(iter(counts))
    root = os.path.realpath(music_dir)
    common = os.path.commonpath(list(counts))
    if common != root:
        return common
    if album:
        return _most(counts)
    parents = Counter()
    for folder, n in counts.items():
        parents[os.path.dirname(folder)] += n
    best = _most(parents)
    if best != root:
        return best
    return _most(counts)


def _most(counter):
    """Key with the highest count; ties: the first in path order (stable result)."""
    return min(counter, key=lambda k: (-counter[k], k))


class FolderProbe:
    """Whether a folder exists, checked off the UI thread and remembered. A stat of an
    automounted / NFS music folder can block for seconds (it mounts or wakes the
    server), and doing that while opening a menu swallowed the first right-click
    (user report 2026-11-28). check(path) starts a background check; `ok` stays
    False until it has answered yes for that very path. One check at a time: a hung
    mount does not pile up threads.
    dispatch(fn) runs fn on the UI thread; spawn(fn) runs fn in the background."""

    def __init__(self, dispatch, spawn, isdir=os.path.isdir):
        self._dispatch, self._spawn, self._isdir = dispatch, spawn, isdir
        self.path = None
        self._ok = False
        self._busy = False

    def available(self, path):
        """The last answer for `path` (False if none yet); also starts a fresh check, so
        a folder mounted or unmounted later is seen next time."""
        ok = bool(path) and path == self.path and self._ok
        self.check(path)
        return ok

    def check(self, path):
        if path != self.path:
            self.path, self._ok = path, False
        if not path or self._busy:
            return
        self._busy = True

        def work():
            try:
                ok = self._isdir(path)
            except OSError:
                ok = False
            self._dispatch(lambda: self._done(path, ok))
        self._spawn(work)

    def _done(self, path, ok):
        self._busy = False
        if path == self.path:
            self._ok = ok
        else:
            self.check(self.path)  # the folder changed while the old one was checked
