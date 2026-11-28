import os
import shutil
import tempfile
import unittest

from toccata.folders import folder_to_open


class FolderToOpenTest(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        for d in ("Artist/Album/CD1", "Artist/Album/CD2", "Artist/Other", "Compilations/Mix",
                  "Loose1", "Loose2"):
            os.makedirs(os.path.join(self.root, d))

    def tearDown(self):
        shutil.rmtree(self.root)

    def p(self, rel):
        return os.path.join(self.root, rel)

    def test_single_folder(self):
        self.assertEqual(folder_to_open(self.root, ["Artist/Other/1.flac", "Artist/Other/2.flac"]),
                         self.p("Artist/Other"))

    def test_multi_disc_album_opens_album_folder(self):
        self.assertEqual(folder_to_open(self.root, ["Artist/Album/CD1/1.flac", "Artist/Album/CD2/1.flac"]),
                         self.p("Artist/Album"))

    def test_artist_with_several_albums(self):
        self.assertEqual(folder_to_open(self.root, ["Artist/Album/CD1/1.flac", "Artist/Other/1.flac"]),
                         self.p("Artist"))
        # the common folder wins even when most songs are deeper down
        uris = ["Artist/Album/CD1/1.flac", "Artist/Album/CD1/2.flac", "Artist/Other/1.flac"]
        self.assertEqual(folder_to_open(self.root, uris), self.p("Artist"))

    def test_artist_with_compilation_track_opens_artist_folder(self):
        uris = ["Artist/Album/CD1/1.flac", "Artist/Other/1.flac", "Artist/Other/2.flac",
                "Compilations/Mix/1.flac"]
        self.assertEqual(folder_to_open(self.root, uris), self.p("Artist"))

    def test_album_in_unrelated_folders_opens_the_main_one(self):
        uris = ["Artist/Other/1.flac", "Artist/Other/2.flac", "Compilations/Mix/1.flac"]
        self.assertEqual(folder_to_open(self.root, uris, album=True), self.p("Artist/Other"))
        self.assertEqual(folder_to_open(self.root, uris), self.p("Artist"))
        # one album split over subfolders still opens the common folder
        self.assertEqual(folder_to_open(self.root, ["Artist/Album/CD1/1.flac", "Artist/Album/CD2/1.flac"],
                                        album=True), self.p("Artist/Album"))

    def test_folders_directly_in_music_folder(self):
        uris = ["Loose1/1.flac", "Loose2/1.flac", "Loose2/2.flac"]
        self.assertEqual(folder_to_open(self.root, uris), self.p("Loose2"))

    def test_songs_in_music_folder_itself(self):
        self.assertEqual(folder_to_open(self.root, ["a.flac"]), self.root)

    def test_nothing_local(self):
        self.assertIsNone(folder_to_open(self.root, ["http://radio/x", "Missing/1.flac", "../x.flac"]))
        self.assertIsNone(folder_to_open(None, ["Artist/Other/1.flac"]))
        self.assertIsNone(folder_to_open(self.root, []))

    def test_ignores_unavailable_songs(self):
        self.assertEqual(folder_to_open(self.root, ["Gone/1.flac", "Artist/Other/1.flac"]),
                         self.p("Artist/Other"))


if __name__ == "__main__":
    unittest.main()


class FolderProbeTest(unittest.TestCase):
    def setUp(self):
        from toccata.folders import FolderProbe
        self.jobs, self.ui, self.asked = [], [], []
        self.dirs = {"/music"}

        def isdir(p):
            self.asked.append(p)
            return p in self.dirs
        self.probe = FolderProbe(self.ui.append, self.jobs.append, isdir=isdir)

    def finish(self):
        """Run the background jobs, then what they dispatched to the UI thread."""
        while self.jobs or self.ui:
            while self.jobs:
                self.jobs.pop(0)()
            while self.ui:
                self.ui.pop(0)()

    def test_never_checks_on_the_calling_thread(self):
        self.assertFalse(self.probe.available("/music"))
        self.assertEqual(self.asked, [])  # only queued
        self.finish()
        self.assertEqual(self.asked, ["/music"])
        self.assertTrue(self.probe.available("/music"))

    def test_missing_folder(self):
        self.probe.check("/gone")
        self.finish()
        self.assertFalse(self.probe.available("/gone"))
        self.assertFalse(self.probe.available(None))
        self.assertFalse(self.probe.available(""))

    def test_answer_is_for_that_path_only(self):
        self.probe.check("/music")
        self.finish()
        self.assertFalse(self.probe.available("/other"))
        self.finish()
        self.assertFalse(self.probe.available("/music"))  # path changed: unknown again
        self.finish()
        self.assertTrue(self.probe.available("/music"))

    def test_one_check_at_a_time(self):
        self.probe.check("/music")
        self.probe.check("/music")
        self.probe.available("/music")
        self.assertEqual(len(self.jobs), 1)  # a hung mount does not pile up threads

    def test_path_changed_during_check_is_checked_afterwards(self):
        self.probe.check("/gone")
        self.probe.check("/music")  # busy: not started yet
        self.assertEqual(len(self.jobs), 1)
        self.finish()
        self.assertEqual(self.asked, ["/gone", "/music"])
        self.assertTrue(self.probe.available("/music"))

    def test_folder_unmounted_later(self):
        self.probe.check("/music")
        self.finish()
        self.dirs.clear()
        self.assertTrue(self.probe.available("/music"))  # last answer, recheck queued
        self.finish()
        self.assertFalse(self.probe.available("/music"))

    def test_oserror_means_unavailable(self):
        from toccata.folders import FolderProbe

        def boom(p):
            raise OSError("stale NFS handle")
        probe = FolderProbe(self.ui.append, self.jobs.append, isdir=boom)
        probe.check("/music")
        self.finish()
        self.assertFalse(probe.available("/music"))
