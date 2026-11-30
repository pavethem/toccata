import json
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.parse

from toccata import info
from toccata.tags import lyrics_from_items, read_lyrics


def j(obj):
    return json.dumps(obj).encode()


class FakeGet:
    """get(url) answering from {(host+path, frozenset of some params): bytes}."""

    def __init__(self, answers):
        self.answers, self.urls = answers, []

    def __call__(self, url):
        self.urls.append(url)
        for match, data in self.answers:
            if match(url):
                return data
        return None


def q(url):
    p = urllib.parse.urlparse(url)
    return p.netloc + p.path, dict(urllib.parse.parse_qsl(p.query))


SITELINKS = j({"entities": {"Q1137498": {"sitelinks": {
    "enwiki": {"title": "Low (band)"}, "dewiki": {"title": "Low (Band)"}, "commonswiki": {"title": "x"},
    "zh_yuewiki": {"title": "y"}}}}})
EXTRACT = j({"query": {"pages": [{"title": "Low (band)", "extract":
    "Low was an American band.\nThey formed in 1993.\n\n== History ==\nFirst years.\n=== Early ===\nDetails.\n"
    "== References ==\nRef 1.\n=== Sub of refs ===\nMore refs.\n== Legacy ==\nInfluential.\n== Weblinks ==\nlink"}]}})
MISSING = j({"query": {"pages": [{"title": "Nope", "missing": True}]}})


class TestParsers(unittest.TestCase):
    def test_norm(self):
        self.assertEqual(info.norm("The Beatles"), info.norm("beatles"))
        self.assertEqual(info.norm("Sigur Rós"), info.norm("sigur ros"))
        self.assertEqual(info.norm("Simon & Garfunkel"), info.norm("Simon and Garfunkel"))
        self.assertNotEqual(info.norm("Low"), info.norm("Lower"))

    def test_sitelinks(self):
        self.assertEqual(info.parse_sitelinks(SITELINKS, "Q1137498"),
                         {"en": "Low (band)", "de": "Low (Band)", "zh-yue": "y"})

    def test_pick_article_by_language(self):
        titles = {"en": "A", "de": "B"}
        self.assertEqual(info.pick_article(titles, ["de", "en"]), ("de", "B"))
        self.assertEqual(info.pick_article(titles, ["fr", "en"]), ("en", "A"))
        self.assertIsNone(info.pick_article({}, ["en"]))

    def test_extract_is_the_lead_only(self):
        self.assertEqual(info.parse_extract(EXTRACT), ["Low was an American band.", "They formed in 1993."])
        self.assertEqual(info.parse_extract(MISSING), [])
        _, params = q(info.wikipedia_url("en", "Low (band)"))
        self.assertEqual((params["exintro"], params["explaintext"], params["titles"]), ("1", "1", "Low (band)"))

    def test_lastfm_similar(self):
        data = j({"similarartists": {"artist": [{"name": "Codeine", "match": "1"}, {"name": "Red House Painters"}]}})
        self.assertEqual(info.parse_lastfm_similar(data), ["Codeine", "Red House Painters"])
        with self.assertRaises(ValueError):
            info.parse_lastfm_similar(j({"error": 10, "message": "Invalid API key"}))
        _, params = q(info.lastfm_similar_url("Low", "KEY"))
        self.assertEqual((params["method"], params["artist"], params["api_key"], params["limit"]),
                         ("artist.getsimilar", "Low", "KEY", "100"))


LRC = "[ar:Low]\n[00:01.50]First line\n[00:05.00][01:00.00]Chorus\n[00:09.25] Third \nno time\n"


class TestLyrics(unittest.TestCase):
    def test_parse_lrc(self):
        got = info.parse_lrc(LRC)
        self.assertEqual(got, [(1.5, "First line"), (5.0, "Chorus"), (9.25, "Third"), (60.0, "Chorus")])
        self.assertEqual(info.parse_lrc("just text\nno times"), [])

    def test_current_line(self):
        lines = info.parse_lrc(LRC)
        self.assertEqual([info.current_line(lines, t) for t in (0, 1.5, 4.9, 5, 30, 61)], [-1, 0, 0, 1, 2, 3])
        self.assertEqual(info.current_line([], 10), -1)

    def test_lyrics_result_plain_and_synced(self):
        r = info.lyrics_result(LRC, "tag")
        self.assertEqual(r["plain"], "First line\nChorus\nThird\nChorus")
        self.assertEqual(len(r["synced"]), 4)
        r = info.lyrics_result("Just words", "file")
        self.assertEqual((r["plain"], r["synced"]), ("Just words", []))

    def test_lrclib_get_and_search(self):
        self.assertEqual(info.parse_lrclib(j({"plainLyrics": "a\nb", "syncedLyrics": "[00:01.00]a"})), ("a\nb", "[00:01.00]a"))
        self.assertEqual(info.parse_lrclib(j({"instrumental": True})), ("[Instrumental]", ""))
        self.assertEqual(info.parse_lrclib(None), ("", ""))
        found = j([
            {"trackName": "Words", "artistName": "Low", "duration": 300, "plainLyrics": "far off"},
            {"trackName": "Words", "artistName": "Other", "duration": 200, "syncedLyrics": "[00:01]x"},
            {"trackName": "Words", "artistName": "Low", "duration": 201, "plainLyrics": "plain"},
            {"trackName": "Words", "artistName": "LOW", "duration": 199, "plainLyrics": "p", "syncedLyrics": "[00:01.00]s"}])
        self.assertEqual(info.pick_lrclib(found, "Low", "Words", 200), ("p", "[00:01.00]s"))
        self.assertEqual(info.pick_lrclib(found, "Low", "Nope", 200), ("", ""))
        only_far = j([{"trackName": "Words", "artistName": "Low", "duration": 300, "plainLyrics": "other version"}])
        self.assertEqual(info.pick_lrclib(only_far, "Low", "Words", 200), ("", ""))  # 100 s longer: not this one
        self.assertEqual(info.pick_lrclib(only_far, "Low", "Words", None), ("other version", ""))
        _, params = q(info.lrclib_get_url("Low", "Words", "Album", "200.4"))
        self.assertEqual(params, {"artist_name": "Low", "track_name": "Words", "album_name": "Album", "duration": "200"})

    def test_sidecar(self):
        d = tempfile.mkdtemp()
        try:
            song = os.path.join(d, "01 Song.flac")
            self.assertEqual(info.sidecar_lyrics(song), ("", ""))
            with open(os.path.join(d, "01 Song.lrc"), "w") as f:
                f.write("[00:01.00]hi\n")
            self.assertEqual(info.sidecar_lyrics(song), ("[00:01.00]hi", "01 Song.lrc"))
        finally:
            shutil.rmtree(d)

    def test_lyrics_from_items(self):
        class Frame:
            def __init__(self, text):
                self.text = text
        self.assertEqual(lyrics_from_items([("title", ["x"]), ("LYRICS", ["la la"])]), "la la")
        self.assertEqual(lyrics_from_items([("USLT::eng", Frame("words"))]), "words")
        self.assertEqual(lyrics_from_items([("©lyr", ["mp4 words"])]), "mp4 words")
        self.assertEqual(lyrics_from_items([("SYLT::eng", Frame([("one", 1500), ("two", 61000)]))]),
                         "[00:01.50]one\n[01:01.00]two")
        self.assertEqual(lyrics_from_items([("title", ["x"])]), "")


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class TestLyricsInRealFiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def make(self, name):
        path = os.path.join(self.dir, name)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                        "-t", "0.2", path], check=True)
        return path

    def test_flac_vorbis_lyrics(self):
        from mutagen.flac import FLAC
        path = self.make("a.flac")
        f = FLAC(path)
        f["LYRICS"] = "flac words"
        f.save()
        self.assertEqual(read_lyrics(path), "flac words")

    def test_mp3_uslt(self):
        from mutagen.id3 import ID3, USLT
        path = self.make("a.mp3")
        tags = ID3()
        tags.add(USLT(encoding=3, lang="eng", desc="", text="mp3 words"))
        tags.save(path)
        self.assertEqual(read_lyrics(path), "mp3 words")

    def test_no_lyrics_or_no_file(self):
        self.assertEqual(read_lyrics(self.make("b.flac")), "")
        self.assertEqual(read_lyrics(os.path.join(self.dir, "missing.flac")), "")


class TestLookup(unittest.TestCase):
    def test_unknown_artist_gives_no_wiki(self):
        look = info.Lookup(get=FakeGet([(lambda u: True, j({"query": {"search": []}}))]))
        self.assertEqual(look.artist_wiki({"albumartist": "Nobody"}), {"wiki": None})

    def test_cache_used_and_none_cached(self):
        d = tempfile.mkdtemp()
        try:
            cache = info.Cache(d)
            get = WikiGet(search_answer("Low (band)"), {"Low (band)": page_answer("Low (band)", "Low was a band.")})
            look = info.Lookup(get=get, cache=cache)
            song = {"albumartist": "Low"}
            first = look.artist_wiki(song)
            n = len(get.urls)
            again = look.artist_wiki(song)
            self.assertEqual(len(get.urls), n)  # all from the cache
            self.assertEqual(json.loads(json.dumps(first)), again)
            look2 = info.Lookup(get=FakeGet([(lambda u: True, j({"query": {"search": []}}))]), cache=cache)
            self.assertEqual(look2.artist_wiki({"albumartist": "Nobody"})["wiki"], None)
            self.assertIsNotNone(cache.get(("artist-wiki", 3, "nobody", "", ("en",)), ttl=10))  # the miss is cached
        finally:
            shutil.rmtree(d)

    def test_cache_expiry(self):
        import time as _t
        d = tempfile.mkdtemp()
        try:
            cache = info.Cache(d)

            def store(key, value, age_days):
                cache.put(key, value)
                path = cache._path(key)
                with open(path) as f:
                    entry = json.load(f)
                entry["time"] = _t.time() - age_days * 86400
                with open(path, "w") as f:
                    json.dump(entry, f)
            store("found", {"a": 1}, 20)
            store("found-old", {"a": 1}, 40)
            store("missing", None, 3)
            store("missing-old", None, 8)
            self.assertEqual(cache.get("found", ttl=30 * 86400).value, {"a": 1})
            self.assertIsNone(cache.get("found-old", ttl=30 * 86400))
            self.assertIsNone(cache.get("missing", ttl=30 * 86400).value)  # a cached "nothing found"
            self.assertIsNone(cache.get("missing-old", ttl=30 * 86400))      # asked again after a week
        finally:
            shutil.rmtree(d)

    def test_similar_needs_a_key(self):
        look = info.Lookup(get=FakeGet([]))
        self.assertIsNone(look.similar("Low"))
        get = FakeGet([(lambda u: "audioscrobbler" in u, j({"similarartists": {"artist": [{"name": "Codeine"}]}}))])
        self.assertEqual(info.Lookup(get=get, lastfm_key="K").similar("Low"), ["Codeine"])

    def test_online_lyrics_get_then_search(self):
        get = FakeGet([(lambda u: "/api/get?" in u, None),
                       (lambda u: "/api/search?" in u, j([{"trackName": "Words", "artistName": "Low", "duration": 200,
                                                           "syncedLyrics": "[00:02.00]hello"}]))])
        got = info.Lookup(get=get).online_lyrics({"artist": "Low", "title": "Words", "duration": "200.1"})
        self.assertEqual(got, {"plain": "hello", "synced": [(2.0, "hello")], "source": "LRCLIB"})
        none = info.Lookup(get=FakeGet([])).online_lyrics({"artist": "Low", "title": "Nothing"})
        self.assertIsNone(none)


if __name__ == "__main__":
    unittest.main()


def search_answer(*titles):
    return j({"query": {"search": [{"ns": 0, "title": t} for t in titles]}})


def page_answer(title, lead, disambiguation=False):
    page = {"title": title, "extract": lead + "\n== History ==\nmore"}
    if disambiguation:
        page["pageprops"] = {"disambiguation": ""}
    return j({"query": {"pages": [page]}})


class WikiGet(FakeGet):
    """Wikipedia search + pages (and what `extra` answers)."""

    def __init__(self, search, pages, extra=()):
        super().__init__(list(extra) + [
            (lambda u: "wikipedia.org" in u and q(u)[1].get("list") == "search", search)])
        self.pages = pages

    def __call__(self, url):
        got = super().__call__(url)
        params = q(url)[1]
        if "pageprops" in params.get("prop", "") and params.get("titles") in self.pages:
            return self.pages[params["titles"]]
        return got

    def fetched_pages(self):
        return [q(u)[1]["titles"] for u in self.urls if "pageprops" in q(u)[1].get("prop", "")]


class TestWikipediaSearch(unittest.TestCase):
    def test_candidates_in_cantatas_order(self):
        titles = ["Low", "Lower (band)", "Low (band)", "Low (singer)"]
        self.assertEqual(info.search_candidates(titles, "low"), ["Low (band)", "Low (singer)", "Low"])
        titles = ["Fire", "Low Fire (album)", "Fire (album)", "Fire (Low album)", "Fire (Other album)"]
        self.assertEqual(info.search_candidates(titles, "Low", "Fire"),
                         ["Fire (Low album)", "Low Fire (album)", "Fire (album)", "Fire"])
        self.assertEqual(info.search_candidates(["AC/DC", "ASAP (band)"], "AC-DC"), ["AC/DC"])
        self.assertEqual(info.search_candidates(["ASAP (band)"], "A.S.A.P."), ["ASAP (band)"])
        self.assertEqual(info.search_candidates(["Lower"], "Low"), [])

    def test_search_url(self):
        host, params = q(info.wikipedia_search_url("en", "Low Embrace"))
        self.assertEqual((host, params["list"], params["srsearch"]), ("en.wikipedia.org/w/api.php", "search", "Low Embrace"))
        self.assertEqual(info.parse_search_titles(search_answer("A", "B")), ["A", "B"])
        self.assertEqual(info.parse_search_titles(j({"query": {"pages": []}})), [])

    def test_plausible(self):
        self.assertTrue(info.plausible(["Low was an American indie rock band."], "artist", "Low"))
        self.assertTrue(info.plausible(["Prince was an American singer, songwriter and musician."], "artist", "Prince"))
        self.assertFalse(info.plausible(["James is a common English given name and surname."], "artist", "James"))
        self.assertTrue(info.plausible(["Things We Lost in the Fire is the fifth album by Low."], "album", "Low"))
        self.assertTrue(info.plausible(["Abbey Road is the 11th studio album by the Beatles."], "album", "The Beatles"))
        self.assertFalse(info.plausible(["Embrace is the debut album by Thrice."], "album", "Low"))
        self.assertFalse(info.plausible(["Lowland is a region. Low lies there."], "album", "Low"))  # no release word
        self.assertFalse(info.plausible(["Lower is an album by Lower Dens."], "album", "Low"))  # whole words only

    def test_disambiguation_page(self):
        self.assertTrue(info.is_disambiguation(page_answer("Embrace", "Embrace may refer to:", disambiguation=True)))
        self.assertFalse(info.is_disambiguation(page_answer("Low (band)", "Low was a band.")))

    def test_found_by_search(self):
        get = WikiGet(search_answer("James", "James (band)"), {
            "James (band)": page_answer("James (band)", "James are an English rock band from Manchester.")})
        got = info.Lookup(get=get).artist_wiki({"albumartist": "James"})
        self.assertEqual((got["wiki"]["title"], got["wiki"]["url"]),
                         ("James (band)", "https://en.wikipedia.org/wiki/James_(band)"))
        self.assertEqual(got["wiki"]["paragraphs"], ["James are an English rock band from Manchester."])
        self.assertEqual(get.fetched_pages(), ["James (band)"])  # the plain "James" not needed

    def test_wrong_pages_are_skipped(self):
        get = WikiGet(search_answer("James (singer)", "James"), {
            "James (singer)": page_answer("James (singer)", "James may refer to: James (band), an English rock band",
                                          disambiguation=True),  # (would pass plausible())
            "James": page_answer("James (band)", "James are an English rock band.")})  # (a redirect)
        got = info.Lookup(get=get).artist_wiki({"albumartist": "James"})
        self.assertEqual(got["wiki"]["title"], "James (band)")
        get = WikiGet(search_answer("James"), {"James": page_answer("James", "James is a given name.")})
        self.assertIsNone(info.Lookup(get=get).artist_wiki({"albumartist": "James"})["wiki"])

    def test_at_most_three_pages(self):
        titles = ["X (artist)", "X (band)", "X (singer)", "X (vocalist)", "X"]
        get = WikiGet(search_answer(*titles), {t: page_answer(t, "X is a town.") for t in titles})
        self.assertIsNone(info.Lookup(get=get).artist_wiki({"albumartist": "X"})["wiki"])
        self.assertEqual(get.fetched_pages(), titles[:info.SEARCH_TRIES])

    def test_album_of_another_artist_is_not_taken(self):
        get = WikiGet(search_answer("Embrace", "Embrace (album)"), {
            "Embrace (album)": page_answer("Embrace (album)", "Embrace is the debut album by Thrice."),
            "Embrace": page_answer("Embrace", "Embrace may refer to:", disambiguation=True)})
        got = info.Lookup(get=get).album_wiki({"albumartist": "Low", "album": "Embrace"})
        self.assertEqual(got, {"wiki": None})
        get = WikiGet(search_answer("Embrace (Low EP)", "Embrace"), {
            "Embrace (Low EP)": page_answer("Embrace (Low EP)", "Embrace is an EP by the American band Low.")})
        got = info.Lookup(get=get).album_wiki({"albumartist": "Low", "album": "Embrace"})
        self.assertIsNone(got["wiki"])  # "(Low EP)" is no pattern: Cantata would not take it either
        get = WikiGet(search_answer("Embrace (Low album)"), {
            "Embrace (Low album)": page_answer("Embrace (Low album)", "Embrace is an album by the American band Low.")})
        got = info.Lookup(get=get).album_wiki({"albumartist": "Low", "album": "Embrace"})
        self.assertEqual(got["wiki"]["title"], "Embrace (Low album)")
        self.assertEqual(q(next(u for u in get.urls if "list=search" in u))[1]["srsearch"], "Low Embrace")

    def test_musicbrainz_is_never_asked(self):
        # user 2026-11-30: MusicBrainz (503 nearly always) made the view slow; taken out
        get = WikiGet(search_answer("James (band)", "Laid (album)", "Nothing"), {
            "James (band)": page_answer("James (band)", "James are a band."),
            "Laid (album)": page_answer("Laid (album)", "Laid is the fifth album by James.")})
        look = info.Lookup(get=get)
        got = look.artist_wiki({"albumartist": "James", "album": "Laid"})
        self.assertEqual(got, {"wiki": {"lang": "en", "title": "James (band)", "url": "https://en.wikipedia.org/wiki/James_(band)",
                                        "paragraphs": ["James are a band."]}})
        self.assertEqual(look.album_wiki({"albumartist": "James", "album": "Laid"})["wiki"]["title"], "Laid (album)")
        self.assertEqual(look.album_wiki({"albumartist": "James", "album": "Nothing Here"}), {"wiki": None})
        self.assertEqual(look.artist_wiki({"albumartist": "Nobody"}), {"wiki": None})
        self.assertFalse(any("musicbrainz" in u for u in get.urls))

    def test_wikipedia_failing_is_raised(self):
        import urllib.error

        def failing(url):
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", None, None)
        d = tempfile.mkdtemp()
        try:
            look = info.Lookup(get=failing, cache=info.Cache(d))
            with self.assertRaises(urllib.error.HTTPError):
                look.artist_wiki({"albumartist": "Low"})
            self.assertEqual(os.listdir(d), [])  # not cached as "nothing found"
        finally:
            shutil.rmtree(d)

RADIOHEAD = "a74b1b7f-71a5-4011-9441-d0b5e4122711"
OK_COMPUTER = "b1392450-e666-3926-a536-22c65f834433"


class TestWikidataByMbid(unittest.TestCase):
    """MusicBrainz ids from the tags: Wikidata's item with that id, no MusicBrainz."""

    def get(self, items, sitelinks, search=None):
        def wd_search(u):
            return "wikidata.org" in u and q(u)[1].get("list") == "search"
        return WikiGet(search or search_answer(), {}, [
            (lambda u: wd_search(u) and q(u)[1]["srsearch"] in items,
             lambda u: j({"query": {"search": [{"title": t} for t in items[q(u)[1]["srsearch"]]]}})),
            (wd_search, j({"query": {"search": []}})),
            (lambda u: "wbgetentities" in u, j({"entities": {k: {"sitelinks": v} for k, v in sitelinks.items()}})),
            (lambda u: "en.wikipedia.org" in u and "prop=extracts&" in u,
             lambda u: j({"query": {"pages": [{"title": q(u)[1]["titles"], "extract": "Lead of " + q(u)[1]["titles"]}]}}))])

    @staticmethod
    def call(get):
        def answer(url):
            got = get(url)
            return got(url) if callable(got) else got
        answer.urls = get.urls
        return answer

    def test_artist_and_album(self):
        get = self.get({f"haswbstatement:P434={RADIOHEAD}": ["Q44190"],
                        f"haswbstatement:P436={OK_COMPUTER}": ["Q1", "Q202996"]},
                       {"Q44190": {"enwiki": {"title": "Radiohead"}}, "Q1": {"dewiki": {"title": "Nur"}},
                        "Q202996": {"enwiki": {"title": "OK Computer"}}})
        look = info.Lookup(get=self.call(get))
        got = look.artist_wiki({"albumartist": "Radiohead", "musicbrainz_albumartistid": RADIOHEAD})
        self.assertEqual((got["wiki"]["title"], got["wiki"]["paragraphs"]), ("Radiohead", ["Lead of Radiohead"]))
        got = look.album_wiki({"albumartist": "Radiohead", "album": "OK Computer",
                               "musicbrainz_releasegroupid": OK_COMPUTER.upper()})
        self.assertEqual(got["wiki"]["title"], "OK Computer")
        self.assertFalse(any("musicbrainz.org" in u or "wikipedia.org" in u and "list=search" in u for u in get.urls))
        self.assertIn("ids=Q1%7CQ202996", "".join(get.urls))  # both items in one request

    def test_item_without_english_article_means_no_search(self):
        get = self.get({f"haswbstatement:P434={RADIOHEAD}": ["Q5"]}, {"Q5": {"dewiki": {"title": "Nur"}}},
                       search=search_answer("X (band)"))
        got = info.Lookup(get=self.call(get)).artist_wiki(
            {"albumartist": "X", "musicbrainz_artistid": RADIOHEAD})
        self.assertEqual(got, {"wiki": None})
        self.assertFalse(any("wikipedia.org" in u for u in get.urls))  # a search would find a namesake

    def test_not_on_wikidata_then_search(self):
        get = self.get({}, {}, search=search_answer("X (band)"))
        get.pages = {"X (band)": page_answer("X (band)", "X is a band.")}
        got = info.Lookup(get=self.call(get)).artist_wiki(
            {"albumartist": "X", "musicbrainz_artistid": RADIOHEAD})
        self.assertEqual(got["wiki"]["title"], "X (band)")

    def test_wikidata_failing_then_search(self):
        import urllib.error
        wiki = WikiGet(search_answer("X (band)"), {"X (band)": page_answer("X (band)", "X is a band.")})

        def get(url):
            if "wikidata.org" in url:
                raise urllib.error.HTTPError(url, 500, "oops", None, None)
            return wiki(url)
        got = info.Lookup(get=get).artist_wiki({"albumartist": "X", "musicbrainz_artistid": RADIOHEAD})
        self.assertEqual(got["wiki"]["title"], "X (band)")

    def test_no_or_odd_id_is_not_sent(self):
        for mbid in ("", "x", "a74b1b7f AND haswbstatement:P31=Q5 0000000000000"):
            get = FakeGet([])
            self.assertIsNone(info.Lookup(get=get).wiki_by_wikidata("artist", mbid))
            self.assertEqual(get.urls, [])


class TestSimilarMarkup(unittest.TestCase):
    def test_library_artists_are_links_others_text(self):
        got = info.similar_markup(["Codeine", "the beatles", "Nobody <&> Else"], ["Beatles, The", "The Beatles", "Codeine"])
        self.assertEqual(got, '<a href="toccata-artist:Codeine" title="Show in Artists">Codeine</a>, '
                              '<a href="toccata-artist:The%20Beatles" title="Show in Artists">the beatles</a>, '
                              'Nobody &lt;&amp;&gt; Else')

    def test_names_with_quotes_and_slashes_stay_intact(self):
        import urllib.parse
        got = info.similar_markup(['AC/DC "x"'], ['AC/DC "x"'])
        href = got.split('href="')[1].split('"')[0]
        self.assertEqual(urllib.parse.unquote(href[len(info.SIMILAR_LINK):]), 'AC/DC "x"')
        self.assertEqual(info.similar_markup([], ["A"]), "")
