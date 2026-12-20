import unittest

from toccata.queuegroups import (collapsed_marks, restore_collapsed, queue_summary, arrow_animates, drop_index, group_runs, header_title, layout, prune_collapsed, shown_row,
                                     track_title)


def s(i, **kw):
    return dict(file=kw.pop("file", f"f{i}.flac"), id=str(i), **kw)


class TestRuns(unittest.TestCase):
    def test_consecutive_tracks_of_an_album_form_one_group(self):
        songs = [s(1, albumartist="A", album="X", duration="60"), s(2, albumartist="A", album="X", duration="30"),
                 s(3, albumartist="B", album="Y")]
        g = group_runs(songs)
        self.assertEqual([(x.start, x.end) for x in g], [(0, 2), (2, 3)])
        self.assertEqual(g[0].duration, 90.0)
        self.assertEqual(g[0].head_id, "1")
        self.assertEqual([x.index for x in g], [0, 1])

    def test_same_album_in_two_places_gives_two_groups(self):
        songs = [s(1, artist="A", album="X"), s(2, artist="B", album="Y"), s(3, artist="A", album="X")]
        self.assertEqual(len(group_runs(songs)), 3)

    def test_album_artist_beats_track_artist(self):
        songs = [s(1, albumartist="VA", artist="A", album="Hits"), s(2, albumartist="VA", artist="B", album="Hits")]
        self.assertEqual(len(group_runs(songs)), 1)

    def test_same_album_name_by_other_artist_is_another_group(self):
        songs = [s(1, artist="A", album="Greatest Hits"), s(2, artist="B", album="Greatest Hits")]
        self.assertEqual(len(group_runs(songs)), 2)

    def test_musicbrainz_id_separates_same_named_albums(self):
        songs = [s(1, artist="A", album="X", musicbrainz_albumid="m1"),
                 s(2, artist="A", album="X", musicbrainz_albumid="m2")]
        self.assertEqual(len(group_runs(songs)), 2)

    def test_streams_group_together(self):
        songs = [s(1, file="http://a"), s(2, file="https://b")]
        g = group_runs(songs)
        self.assertEqual(len(g), 1)
        self.assertEqual(g[0].title, "Streams")

    def test_empty_queue(self):
        self.assertEqual(group_runs([]), [])


class TestTexts(unittest.TestCase):
    def test_header(self):
        self.assertEqual(header_title(s(1, albumartist="A", album="X", date="1999-05-01")), "A – X (1999)")
        self.assertEqual(header_title(s(1, artist="A", album="X")), "A – X")
        self.assertEqual(header_title(s(1, artist="A")), "A")
        self.assertEqual(header_title(s(1)), "Unknown")

    def test_summary(self):
        g = group_runs([s(1, album="X", duration="3000"), s(2, album="X", duration="61")])[0]
        self.assertEqual(g.summary(), "2 Tracks (51:01)")
        one = group_runs([s(1, album="X")])[0]
        self.assertEqual(one.summary(), "1 Track")

    def test_track_title(self):
        self.assertEqual(track_title(s(1, title="Song", track="3/12", artist="A")), "03  Song")
        # the artist is never repeated in the title (the second line shows it)
        self.assertEqual(track_title(s(1, title="Song", track="3", artist="Guest")), "03  Song")
        self.assertEqual(track_title(s(1, title="Song")), "Song")
        self.assertEqual(track_title(s(1, file="dir/x.flac")), "x.flac")


class TestCollapse(unittest.TestCase):
    def setUp(self):
        self.songs = [s(1, album="X"), s(2, album="X"), s(3, album="X"), s(4, album="Y")]
        self.groups = group_runs(self.songs)

    def test_layout_open(self):
        self.assertEqual(layout(self.groups, set()), [(False, False)] * 4)

    def test_layout_collapsed_keeps_first_as_summary(self):
        self.assertEqual(layout(self.groups, {"1"}),
                         [(False, True), (True, False), (True, False), (False, False)])

    def test_prune(self):
        self.assertEqual(prune_collapsed({"1", "99"}, self.groups), {"1"})

    def test_drop_on_collapsed_album(self):
        g = self.groups[0]
        self.assertEqual(drop_index(g, 0, 0, {"1"}), 0)   # upper half: before the album
        self.assertEqual(drop_index(g, 0, 1, {"1"}), 3)   # lower half: after the album
        self.assertEqual(drop_index(g, 0, 1, set()), 1)   # open album: between its tracks
        self.assertEqual(drop_index(self.groups[1], 3, 4, {"1"}), 4)


class ArrowAnimatesTest(unittest.TestCase):
    def test_same_album_toggled(self):
        self.assertTrue(arrow_animates(("7", False), "7", True))
        self.assertTrue(arrow_animates(("7", True), "7", False))

    def test_same_album_unchanged(self):
        self.assertFalse(arrow_animates(("7", True), "7", True))

    def test_reused_for_another_album(self):
        self.assertFalse(arrow_animates(("7", False), "8", True))

    def test_first_bind(self):
        self.assertFalse(arrow_animates(None, "7", True))


if __name__ == "__main__":
    unittest.main()


class TestShownRow(unittest.TestCase):
    class Row:
        def __init__(self, group=None, summary=False):
            self.group, self.summary = group, summary

    def test_own_row(self):
        R = self.Row
        g = object()
        header, a, b = R(g), R(g), R(g)
        self.assertEqual(shown_row([header, a, b], b), 2)

    def test_collapsed_album_gives_its_summary_row(self):
        R = self.Row
        g = object()
        other, header, summary, hidden = R(), R(g), R(g, summary=True), R(g)
        self.assertEqual(shown_row([other, header, summary], hidden), 2)

    def test_only_the_header_left_gives_the_header(self):
        R = self.Row
        g = object()
        header, other_track, hidden = R(g), R(g), R(g)
        self.assertEqual(shown_row([R(), header, other_track], hidden), 1)

    def test_not_shown(self):
        R = self.Row
        self.assertIsNone(shown_row([R(), R()], R()))
        self.assertIsNone(shown_row([R(object())], R(object())))


class TestQueueSummary(unittest.TestCase):
    def test_total(self):
        songs = [{"duration": "200.5"}, {"time": "3400"}, {"file": "http://stream"}]
        self.assertEqual(queue_summary(songs), "3 Tracks (1:00:00)")

    def test_one_and_empty(self):
        self.assertEqual(queue_summary([{"duration": "65"}]), "1 Track (1:05)")
        self.assertEqual(queue_summary([{"file": "http://stream"}]), "1 Track")
        self.assertEqual(queue_summary([]), "")


class TestCollapsedMemory(unittest.TestCase):
    def songs(self, *albums):
        out, i = [], 0
        for artist, album in albums:
            for _ in range(2):
                i += 1
                out.append({"id": str(i), "file": f"{artist}/{album}/{i}.flac", "albumartist": artist, "album": album})
        return out

    def test_marks_round_trip_into_new_song_ids(self):
        old = group_runs(self.songs(("A", "x"), ("B", "y"), ("C", "z")))
        marks = collapsed_marks(old, {old[0].head_id, old[2].head_id})
        self.assertEqual(marks, [["album", "A", "x", 0], ["album", "C", "z", 0]])
        new = group_runs([dict(s, id=str(100 + i)) for i, s in enumerate(self.songs(("A", "x"), ("B", "y"), ("C", "z")))])
        self.assertEqual(restore_collapsed(new, marks), {new[0].head_id, new[2].head_id})

    def test_the_same_album_queued_twice_is_told_apart(self):
        groups = group_runs(self.songs(("A", "x"), ("B", "y"), ("A", "x")))
        marks = collapsed_marks(groups, {groups[2].head_id})  # only the second copy
        self.assertEqual(marks, [["album", "A", "x", 1]])
        self.assertEqual(restore_collapsed(groups, marks), {groups[2].head_id})

    def test_album_no_longer_in_the_queue_is_ignored(self):
        groups = group_runs(self.songs(("A", "x")))
        self.assertEqual(restore_collapsed(groups, [["album", "Z", "gone", 0]]), set())

    def test_streams(self):
        groups = group_runs([{"id": "1", "file": "http://radio/stream"}])
        marks = collapsed_marks(groups, {"1"})
        self.assertEqual(marks, [["stream", 0]])
        self.assertEqual(restore_collapsed(groups, marks), {"1"})
