"""Information about the playing song (the "Info" view, like Cantata's context view):
Wikipedia text on the album artist and the album, similar artists (Last.fm), lyrics.

No GTK. Network access goes through an injected `get(url) -> bytes` (urllib in the
app, canned answers in tests), on a worker thread.

Finding the right Wikipedia article (English, lead section only; the interface is
English-only, user 2026-11-11), without MusicBrainz (user 2026-11-30: "way too long";
its servers answered 503 to nearly every request, each retry cost seconds):
1. MusicBrainz ids in the file's tags (Picard writes them): the Wikidata item with that
   id (P434 artist, P436 release group), its sitelinks name the article.
2. Else a Wikipedia search as in Cantata, with checks (see "Wikipedia search" below).
Nothing found: "no article". Only artist and album names (or MusicBrainz ids) are sent;
requests identify as Toccata (coversearch.USER_AGENT).

Lyrics (own design, 2026-11-11; Cantata's lyrics fetching is broken): the file's own
tags (tags.read_lyrics), a .lrc / .txt file next to it, then LRCLIB (lrclib.net:
free, no key; often time-synced LRC, so the current line can follow the song).
"""
import hashlib
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse

from . import lastfm
from .coversearch import http_get

TEXT_MAX = 2 * 1024 * 1024
class _NoArticle:
    """Wikidata has the artist / album, but no article in a wanted language. False
    like None."""
    __slots__ = ()

    def __bool__(self):
        return False


NO_ARTICLE = _NoArticle()


def get_text(url):
    """The app's get(): bytes of a page; None when the server says 404."""
    try:
        return http_get(url, max_bytes=TEXT_MAX)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


# -- names ------------------------------------------------------------------------------

def norm(name):
    """For comparing names: case, accents, punctuation and "the" ignored."""
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = text.replace("&", " and ")
    text = re.sub(r"[^\w]+", " ", text).strip()
    return re.sub(r"^the ", "", text)


def song_artist(song):
    return song.get("albumartist") or song.get("artist") or ""


def first_tag(song, *keys):
    for key in keys:
        value = song.get(key)
        if isinstance(value, list):
            value = value[0] if value else ""
        if value:
            return value
    return ""


# -- Wikidata / Wikipedia ---------------------------------------------------------------

_MBID = re.compile(r"[0-9a-fA-F-]{36}")
WIKIDATA_PROPS = {"artist": "P434", "album": "P436"}  # MusicBrainz artist / release group ID


def wikidata_by_mbid_url(prop, mbid):
    return "https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "list": "search", "srsearch": f"haswbstatement:{prop}={mbid}", "srprop": "",
         "srlimit": 5, "format": "json", "formatversion": 2})


def parse_wikidata_search(data):
    """Item ids (Q...) of a Wikidata search, best first."""
    return [p["title"] for p in (json.loads(data).get("query") or {}).get("search") or []
            if re.fullmatch(r"Q\d+", p.get("title", ""))]


def wikidata_url(qid):
    return "https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "wbgetentities", "ids": qid, "props": "sitelinks", "format": "json"})


def parse_sitelinks(data, qid):
    """{lang: article title} from a Wikidata item's sitelinks (Wikipedias only)."""
    links = ((json.loads(data).get("entities") or {}).get(qid) or {}).get("sitelinks") or {}
    out = {}
    for site, link in links.items():
        m = re.fullmatch(r"([a-z_]+)wiki", site)
        if m and m.group(1) not in ("commons", "species", "meta"):
            out[m.group(1).replace("_", "-")] = link.get("title", "")
    return out


def pick_article(titles, langs):
    """(lang, title) in the first wanted language that has an article, else None."""
    for lang in langs:
        if titles.get(lang):
            return lang, titles[lang]
    return None


def wikipedia_url(lang, title):
    return f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1,
         "redirects": 1, "format": "json", "formatversion": 2, "titles": title})


def article_link(lang, title):
    return f"https://{lang}.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"), safe="()',:!")


def parse_extract(data):
    """The article's lead section (the text before the first heading; Wikipedia is
    asked for just that, exintro) as a list of paragraphs. [] when the page does not
    exist. The full article is a link in the view."""
    pages = (json.loads(data).get("query") or {}).get("pages") or []
    if not pages or pages[0].get("missing") or not pages[0].get("extract"):
        return []
    out = []
    for block in pages[0]["extract"].split("\n"):
        block = block.strip()
        if re.fullmatch(r"=+.*=+", block):
            break  # a heading: the lead is over
        if block:
            out.append(block)
    return out


# -- Wikipedia search (Cantata's way) -----------------------------------------------------
# Without MusicBrainz ids in the tags (or no Wikidata item for them), the article is
# found as Cantata does (context/wikipediaengine.cpp): a Wikipedia full-text search,
# then an exact title, "Name (band)" style first. Cantata then takes a plain "Name" as
# well, which tried live (2026-11-21) gave a name page for "James" and the wrong
# "Embrace" for Low's album; so a page is only taken if it is no disambiguation page
# and its lead looks right (`plausible`).

SEARCH_PATTERNS = {"artist": ("artist", "band", "singer", "vocalist", "musician"),  # Cantata's order
                   "album": ("album", "score", "soundtrack")}
SEARCH_TRIES = 3  # candidate pages fetched at most
_MUSIC_WORDS = re.compile(r"\b(band|singer|musician|rapper|songwriter|composer|vocalist|guitarist|pianist|"
                          r"drummer|bassist|duo|trio|orchestra|ensemble|dj|record producer|musical group)\b")
_RELEASE_WORDS = re.compile(r"\b(album|ep|soundtrack|score|mixtape|compilation|record|recording)\b")


def wikipedia_search_url(lang, text):
    return f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "list": "search", "srsearch": text, "srprop": "", "srlimit": 20,
         "format": "json", "formatversion": 2})


def parse_search_titles(data):
    return [p["title"] for p in (json.loads(data).get("query") or {}).get("search") or [] if p.get("title")]


def _simple(text):
    return " ".join((text or "").split()).casefold()


def search_candidates(titles, artist, album=None):
    """The titles Cantata would take, in its order of preference (Cantata takes only
    the first): for an album "Album (Artist album)", then for "Artist Album" and
    "Album" each "... (album)" and the plain title; for an artist "Name (band)" etc.
    and the plain name. Each query also without dots (A.S.A.P.) and with "-" as "/"
    (AC-DC)."""
    by_simple = {}
    for t in titles:
        by_simple.setdefault(_simple(t), t)
    kind = "album" if album else "artist"
    words = [artist, album] if album else [artist]
    wanted = []
    if album:
        wanted += [f"{album} ({artist} {p})" for p in SEARCH_PATTERNS["album"]]
    while words:
        q = " ".join(words)
        for variant in dict.fromkeys([q, q.replace(".", ""), q.replace("-", "/")]):
            wanted += [f"{variant} ({p})" for p in SEARCH_PATTERNS[kind]] + [variant]
        words = words[1:]
    out = []
    for w in wanted:
        t = by_simple.get(_simple(w))
        if t and t not in out:
            out.append(t)
    return out


def wikipedia_page_url(lang, title):
    """Like wikipedia_url, but also asks whether the page is a disambiguation page."""
    return f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "prop": "extracts|pageprops", "ppprop": "disambiguation", "exintro": 1,
         "explaintext": 1, "redirects": 1, "format": "json", "formatversion": 2, "titles": title})


def is_disambiguation(data):
    pages = (json.loads(data).get("query") or {}).get("pages") or []
    return bool(pages) and "disambiguation" in (pages[0].get("pageprops") or {})


def page_title(data, default):
    """The page's title after redirects."""
    pages = (json.loads(data).get("query") or {}).get("pages") or []
    return (pages[0].get("title") if pages else None) or default


def plausible(paragraphs, kind, artist):
    """Does an article's lead fit? An artist's says what kind of musician (band,
    singer, ...); an album's names the artist and says album, EP, soundtrack, ..."""
    lead = " " + norm(" ".join(paragraphs)) + " "
    if kind == "artist":
        return bool(_MUSIC_WORDS.search(lead))
    name = norm(artist)
    return bool(name) and f" {name} " in lead and bool(_RELEASE_WORDS.search(lead))


# -- Last.fm (similar artists) ----------------------------------------------------------

def lastfm_similar_url(artist, api_key, limit=100):
    # 100: Last.fm's default, what Cantata gets (it sends no limit; 20 was too few, user 2026-11-11)
    return "https://ws.audioscrobbler.com/2.0/?" + urllib.parse.urlencode(
        {"method": "artist.getsimilar", "artist": artist, "api_key": api_key, "format": "json",
         "limit": limit, "autocorrect": 1})


def parse_lastfm_similar(data):
    """Names of similar artists, most similar first. ValueError when Last.fm
    answers with an error (e.g. a bad key)."""
    doc = json.loads(data)
    if "error" in doc:
        raise ValueError(doc.get("message") or f"Last.fm error {doc['error']}")
    return [a.get("name", "") for a in (doc.get("similarartists") or {}).get("artist") or [] if a.get("name")]


SIMILAR_LINK = "toccata-artist:"


def similar_markup(names, library_names):
    """Pango markup "A, B, C" for the similar artists: those in the library (compared
    with norm) are links to SIMILAR_LINK + the library's spelling of the name, the
    others plain text (user: links, not buttons, 2026-11-11)."""
    by_norm = {norm(n): n for n in library_names}
    parts = []
    for name in names:
        mine = by_norm.get(norm(name))
        text = _xml(name)
        if mine is not None:
            href = _xml(SIMILAR_LINK + urllib.parse.quote(mine, safe=""))
            parts.append(f'<a href="{href}" title="Show in Artists">{text}</a>')
        else:
            parts.append(text)
    return ", ".join(parts)


def _xml(text):
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&apos;"))


# -- lyrics -----------------------------------------------------------------------------

def lrclib_get_url(artist, title, album="", duration=None):
    params = {"artist_name": artist, "track_name": title}
    if album:
        params["album_name"] = album
    if duration:
        params["duration"] = int(round(float(duration)))
    return "https://lrclib.net/api/get?" + urllib.parse.urlencode(params)


def lrclib_search_url(artist, title):
    return "https://lrclib.net/api/search?" + urllib.parse.urlencode({"artist_name": artist, "track_name": title})


def parse_lrclib(data):
    """(plain, synced) of an LRCLIB record; ("", "") for none, ("[instrumental]", "") too."""
    if not data:
        return "", ""
    doc = json.loads(data)
    if isinstance(doc, dict) and doc.get("instrumental"):
        return "[Instrumental]", ""
    if not isinstance(doc, dict):
        return "", ""
    return (doc.get("plainLyrics") or "").strip(), (doc.get("syncedLyrics") or "").strip()


def pick_lrclib(data, artist, title, duration=None):
    """The best record of an LRCLIB search: same title and artist (as norm), length
    within 3 s when known; synced ones first. (plain, synced) or ("", "")."""
    best = None
    for rec in json.loads(data or b"[]") or []:
        if norm(rec.get("trackName", "")) != norm(title) or norm(rec.get("artistName", "")) != norm(artist):
            continue
        if duration and rec.get("duration") and abs(float(rec["duration"]) - float(duration)) > 3:
            continue
        rank = (0 if rec.get("syncedLyrics") else 1, 0 if rec.get("plainLyrics") else 1)
        if best is None or rank < best[0]:
            best = (rank, rec)
    return parse_lrclib(json.dumps(best[1]).encode()) if best else ("", "")


_LRC_TIME = re.compile(r"\[(\d+):(\d+(?:[.:]\d+)?)\]")


def parse_lrc(text):
    """Synced lyrics: [(seconds, line)] sorted by time ([] if not LRC). A line may
    carry several times; tags such as [ar:...] are skipped."""
    out = []
    for raw in (text or "").splitlines():
        times = list(_LRC_TIME.finditer(raw))
        if not times:
            continue
        line = _LRC_TIME.sub("", raw).strip()
        for m in times:
            out.append((int(m.group(1)) * 60 + float(m.group(2).replace(":", ".")), line))
    return sorted(out, key=lambda t: t[0])


def lrc_plain(synced):
    return "\n".join(line for _, line in synced)


def current_line(synced, elapsed):
    """Index of the line being sung at `elapsed` seconds, -1 before the first."""
    lo, hi = 0, len(synced)
    while lo < hi:
        mid = (lo + hi) // 2
        if synced[mid][0] <= elapsed:
            lo = mid + 1
        else:
            hi = mid
    return lo - 1


def sidecar_lyrics(audio_path):
    """Lyrics from a file next to the song: same name with .lrc or .txt."""
    base = os.path.splitext(audio_path)[0]
    for ext in (".lrc", ".LRC", ".txt"):
        try:
            with open(base + ext, encoding="utf-8", errors="replace") as f:
                text = f.read(TEXT_MAX).strip()
        except OSError:
            continue
        if text:
            return text, os.path.basename(base + ext)
    return "", ""


def lyrics_result(text, source):
    """{"plain", "synced": [(s, line)], "source"} from tag / file / LRCLIB text."""
    synced = parse_lrc(text)
    return {"plain": lrc_plain(synced) if synced else text, "synced": synced, "source": source}


# -- the lookups (run on a worker thread) ------------------------------------------------

class Lookup:
    """One lookup context: get(), the cache."""

    def __init__(self, get=get_text, cache=None, langs=("en",), lastfm_key="", lastfm_guard=None):
        # langs: Wikipedia languages to try; English only (the interface is English, user 2026-11-11)
        self.get, self.cache = get, cache
        self.langs, self.lastfm_key = list(langs), lastfm_key
        self.lastfm_guard = lastfm_guard or lastfm.GUARD

    def _cached(self, key, compute, ttl):
        if self.cache is not None:
            hit = self.cache.get(key, ttl)
            if hit is not None:
                return hit.value
        value = compute()
        if self.cache is not None:
            self.cache.put(key, value)
        return value

    def _article(self, titles):
        """The lead of the first wanted language's article in {lang: title}, or None."""
        pick = pick_article(titles, self.langs)
        if not pick:
            return None
        lang, title = pick
        page = self.get(wikipedia_url(lang, title))
        paragraphs = parse_extract(page) if page else []
        if not paragraphs:
            return None
        return {"lang": lang, "title": title, "url": article_link(lang, title), "paragraphs": paragraphs}

    def wiki_by_wikidata(self, kind, mbid):
        """The article of the Wikidata item that carries this MusicBrainz id (~0.2 s). None when Wikidata has no such item (or fails),
        NO_ARTICLE when it has one without an article in a wanted language."""
        if not mbid or not _MBID.fullmatch(mbid):
            return None
        try:
            data = self.get(wikidata_by_mbid_url(WIKIDATA_PROPS[kind], mbid.lower()))
            qids = parse_wikidata_search(data)[:3] if data else []
            if not qids:
                return None
            wd = self.get(wikidata_url("|".join(qids)))
        except (OSError, ValueError):  # (urllib errors are OSErrors) Wikidata down: the next way
            return None
        if not wd:
            return None
        for qid in qids:  # (OK Computer has two items: the album and a reissue)
            wiki = self._article(parse_sitelinks(wd, qid))
            if wiki:
                return wiki
        return NO_ARTICLE

    def wiki_by_search(self, kind, song):
        """The article found Cantata's way (see search_candidates), checked; or None."""
        artist = song_artist(song)
        album = song.get("album", "") if kind == "album" else None
        if not artist or (kind == "album" and not album):
            return None
        for lang in self.langs:
            data = self.get(wikipedia_search_url(lang, f"{artist} {album}" if album else artist))
            titles = parse_search_titles(data) if data else []
            for title in search_candidates(titles, artist, album)[:SEARCH_TRIES]:
                page = self.get(wikipedia_page_url(lang, title))
                if not page or is_disambiguation(page):
                    continue
                paragraphs = parse_extract(page)
                if paragraphs and plausible(paragraphs, kind, artist):
                    title = page_title(page, title)
                    return {"lang": lang, "title": title, "url": article_link(lang, title), "paragraphs": paragraphs}
        return None

    def _find(self, kind, song, tag_id):
        """{"wiki": article or None}: Wikidata by the tag's MusicBrainz id, else the
        search. Errors (Wikipedia unreachable) are raised, not cached."""
        wiki = self.wiki_by_wikidata(kind, tag_id)
        if wiki is NO_ARTICLE:  # known, but no English article: a search would find a namesake
            return {"wiki": None}
        return {"wiki": wiki or self.wiki_by_search(kind, song)}

    def artist_wiki(self, song):
        tag_id = first_tag(song, "musicbrainz_albumartistid", "musicbrainz_artistid")
        key = ("artist-wiki", 3, norm(song_artist(song)), tag_id, tuple(self.langs))
        return self._cached(key, lambda: self._find("artist", song, tag_id), ttl=30 * 86400)

    def album_wiki(self, song):
        key = ("album-wiki", 4, norm(song_artist(song)), norm(song.get("album", "")),
               first_tag(song, "musicbrainz_releasegroupid", "musicbrainz_albumid"), tuple(self.langs))
        return self._cached(key, lambda: self._find("album", song, first_tag(song, "musicbrainz_releasegroupid")),
                            ttl=30 * 86400)

    def similar(self, artist):
        if not self.lastfm_key:
            return None  # no key: nothing to ask
        key = ("similar", 2, norm(artist))  # 2: lists cached with the old limit of 20 are not reused
        url = lastfm_similar_url(artist, self.lastfm_key)
        # lastfm.fetch: spaced out, and lastfm.Limited (not cached) while Last.fm is paused
        return self._cached(key, lambda: parse_lastfm_similar(lastfm.fetch(self.get, url, self.lastfm_key, self.lastfm_guard) or b"{}"),
                            ttl=14 * 86400)

    def online_lyrics(self, song):
        artist = song.get("artist") or song_artist(song)
        title = song.get("title", "")
        if not artist or not title:
            return None
        duration = song.get("duration") or song.get("time")
        key = ("lyrics", norm(artist), norm(title), int(float(duration)) if duration else 0)

        def compute():
            plain, synced = parse_lrclib(self.get(lrclib_get_url(artist, title, song.get("album", ""), duration)))
            if not (plain or synced):
                plain, synced = pick_lrclib(self.get(lrclib_search_url(artist, title)), artist, title, duration)
            if not (plain or synced):
                return None
            return lyrics_result(synced or plain, "LRCLIB")
        return self._cached(key, compute, ttl=30 * 86400)


class Cache:
    """JSON files in a directory, one per key; entries older than their ttl are
    ignored. "Nothing found" (None) is cached too, for a week, so a missing
    article is not asked for on every song."""
    NONE_TTL = 7 * 86400

    def __init__(self, directory):
        self.dir = directory

    def _path(self, key):
        return os.path.join(self.dir, hashlib.sha1(json.dumps(key).encode()).hexdigest() + ".json")

    def get(self, key, ttl):
        try:
            with open(self._path(key), encoding="utf-8") as f:
                entry = json.load(f)
        except (OSError, ValueError):
            return None
        age = time.time() - entry.get("time", 0)
        value = entry.get("value")
        if age > (self.NONE_TTL if value is None else ttl):
            return None
        return _Hit(value)

    def put(self, key, value):
        try:
            os.makedirs(self.dir, exist_ok=True)
            tmp = self._path(key) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"time": time.time(), "value": value}, f)
            os.replace(tmp, self._path(key))
        except OSError:
            pass  # a cache that cannot be written is only slower


class _Hit:
    """A cache hit (also when the cached value is None)."""
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value
