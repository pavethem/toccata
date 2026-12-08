"""GTK smoke test: Ctrl+click in the artist list shows several artists' albums
together (user request 2026-11-29); Shift+click does not select a range (the user:
too many MPD queries). Real pointer and keyboard input; needs the headless mutter:
    sh tests/gtk/run_headless_mutter.sh tests/gtk/gtk_smoke_artistmulti.py
Exits 1 on failure."""
import argparse, os, sys, tempfile, threading
PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="toccata-smoke-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_TMP, "cfg")
os.environ["XDG_CACHE_HOME"] = os.path.join(_TMP, "cache")
sys.path.insert(0, PROJECT)
from tests import lazy_mock
from tests.lazy_mock import LazyHandler

KEY_LEFTSHIFT = 42
COMMANDS = []


class H(LazyHandler):
    def respond(self, a):
        cmd = a[0]
        COMMANDS.append(a)
        if cmd == "idle":
            return ""
        if cmd in ("noidle", "currentsong", "replay_gain_status", "tagtypes", "outputs", "listplaylists",
                   "playlistinfo", "add", "command_list_begin", "command_list_end"):
            return "OK\n"
        return super().respond(a)


def main():
    db = lazy_mock.genre_db()
    for song in db:  # Hornist's "Loud" between Band's Debut (2019) and Second (2021); "Blue" has no year
        if song.get("Album") == "Loud":
            song["Date"] = "2020"
    srv, _ = lazy_mock.start(db=db)
    srv.shutdown(); srv.server_close()
    srv = lazy_mock.LazyServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    import gi
    gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
    from gi.repository import GLib, Gtk
    from toccata import app as appmod
    appmod.APP_ID = "io.github.toccata.smoke"
    entries = []
    appmod._context_menu = lambda w, x, y, e: entries.append(e)
    application = appmod.App(argparse.Namespace(host="127.0.0.1", port=srv.server_address[1], password=None,
                                                music_dir=None, no_covers=True, no_highlight=False))
    failures = []

    def check(name, got, want):
        ok = got == want
        print("ok  " if ok else "FAIL", name, got, "" if ok else f"(wanted {want})", flush=True)
        if not ok:
            failures.append(name)

    def steps():
        from gi.repository import Graphene
        from tests.gtk.mutter_input import BTN_LEFT, KEY_LEFTCTRL, Input, start
        win = application.props.active_window
        win.fullscreen()
        win.views.set_visible_child_name("library")
        yield 2000
        inp = Input()

        def at(widget, dx=None, dy=None):
            x = widget.get_width() / 2 if dx is None else dx
            y = widget.get_height() / 2 if dy is None else dy
            ok, p = widget.compute_point(win, Graphene.Point().init(x, y))
            k = win.get_surface().get_scale()
            return p.x * k, p.y * k

        def run(fn):
            t = start(fn)
            while t.is_alive():
                yield 50
            yield 600

        def label_of(name):
            stack = [win.art_view]
            while stack:
                w = stack.pop()
                if isinstance(w, Gtk.Label) and getattr(w, "artist", None) == name:
                    return w
                c = w.get_last_child()
                while c is not None:
                    stack.append(c)
                    c = c.get_prev_sibling()
            return None

        def click(name, key=None, dx=None, dy=None):
            # an offset is from the row's corner (the row, not the label: the old label had margins)
            pos = at(label_of(name).get_parent() if (dx, dy) != (None, None) else label_of(name), dx, dy)
            import time

            def go():
                inp.move(*pos)
                if key is not None:
                    inp.key(True, key)
                    time.sleep(0.3)  # a modifier reaches GTK late (mutter_input)
                inp.button(True, BTN_LEFT)
                inp.button(False, BTN_LEFT)
                if key is not None:
                    time.sleep(0.1)
                    inp.key(False, key)
            yield from run(go)

        def shot(name):
            p = Gtk.WidgetPaintable.new(win); snap = Gtk.Snapshot()
            p.snapshot(snap, win.get_width(), win.get_height())
            tex = win.get_renderer().render_texture(snap.to_node(), None)
            path = os.path.join(_TMP, name + ".png")
            tex.save_to_png(path)
            print("screenshot", path, flush=True)

        def selected():
            item = win.art_sel.get_selected_item()
            return item.get_string() if item is not None else None

        def albums():
            return [(r.album.artist, r.album.title) for r in win._album_rows()]

        def marked():
            return sorted(lbl.artist for lbl in win._artist_labels
                          if lbl.get_parent() is not None and lbl.get_parent().has_css_class("artist-chosen"))

        yield from run(lambda: inp.move(5, 5))
        for _ in range(20):
            if label_of("Band") is not None:
                break
            yield 200
        names = [win.artist_store.get_string(i) for i in range(win.artist_store.get_n_items())]
        yield from click("Band")  # a plain click first: the window gets the keyboard focus
        yield from run(lambda: (inp.key(True, KEY_LEFTSHIFT), inp.key(False, KEY_LEFTSHIFT)))  # and a key
        check("plain click selects Band", selected(), "Band")
        BAND = [("Band", "Debut"), ("Band", "Second")]
        HORNIST = [("Hornist", "Loud"), ("Hornist", "Blue")]
        # both together: by date across the artists (user request 2026-11-29), no year last
        BOTH = [("Band", "Debut"), ("Hornist", "Loud"), ("Band", "Second"), ("Hornist", "Blue")]
        check("Band's albums", albums(), BAND)

        def finds(name):
            return sum(1 for c in COMMANDS if c[0] == "find" and any(name in x for x in c[1:]))
        n_band, n_horn = finds("Band"), finds("Hornist")
        yield from click("Hornist", KEY_LEFTCTRL)
        check("Ctrl+click: chosen", win._chosen_artists, ["Band", "Hornist"])
        check("Ctrl+click: the list's selection stays on Band", selected(), "Band")
        check("Ctrl+click: both rows marked", marked(), ["Band", "Hornist"])
        check("Ctrl+click: both artists' albums, by date", albums(), BOTH)
        check("Ctrl+click: Hornist asked of MPD, Band (cached) not again",
              (finds("Hornist") > n_horn, finds("Band") - n_band), (True, 0))
        subtitle = win._album_rows()[1].get_subtitle()
        check("album subtitles name the artist", subtitle.startswith("Hornist"), True)
        both_files = sorted(t["file"] for t in win._shown_artist.tracks())
        check("shown artist's tracks: all of both", len(both_files), 8)

        shot("chosen")
        # drag and right-click act on both
        check("drag carries both", (win._drag_artist("Hornist"), win._drag)[1], ("artist", ["Band", "Hornist"]))
        inserted = []
        real_insert, win._insert_tracks = win._insert_tracks, lambda tracks, at: inserted.append(tracks)
        win._on_queue_drop(None, None, 10, 10)
        yield 500
        win._insert_tracks = real_insert
        check("dropping them on the queue inserts both artists' tracks",
              [sorted(t["file"] for t in ts) for ts in inserted], [both_files])
        win._artist_menu(label_of("Band"), 5, 5)
        yield 300
        n_add = len([c for c in COMMANDS if c[0] == "add"])
        next(e for e in entries[-1] if e and e[0] == "Add to Queue")[1]()
        yield 800
        added = [c[1] for c in COMMANDS if c[0] == "add"][n_add:]
        check("menu Add to Queue adds both artists' tracks", sorted(added), both_files)
        win._artist_menu(label_of(names[0] if names[0] not in ("Band", "Hornist") else "Quiet"), 5, 5)
        yield 300
        check("right-click outside the chosen ones keeps them", win._chosen_artists, ["Band", "Hornist"])

        # Shift+click: no range, just that artist
        other = next(n for n in names if n not in ("Band", "Hornist"))
        yield from click(other, KEY_LEFTSHIFT)
        check("Shift+click selects only that artist", (selected(), win._chosen_artists), (other, []))
        check("Shift+click: no rows marked", marked(), [])

        # Ctrl+click twice takes it out again; Ctrl+click on the selected one passes the selection on
        yield from click("Hornist", KEY_LEFTCTRL)
        yield from click("Band", KEY_LEFTCTRL)
        check("three chosen", win._chosen_artists, [other, "Hornist", "Band"])
        yield from click(other, KEY_LEFTCTRL)
        check("Ctrl+click on the selected one: the next one is selected",
              (selected(), win._chosen_artists), ("Hornist", ["Hornist", "Band"]))
        check("albums of the two left", albums(), BOTH)
        yield from click("Band", KEY_LEFTCTRL)
        check("down to one: single again", (selected(), win._chosen_artists), ("Hornist", []))
        check("Hornist's albums only, no artist in the subtitle",
              (albums(), win._album_rows()[0].get_subtitle().startswith("Hornist")),
              (HORNIST, False))
        yield from click("Hornist", KEY_LEFTCTRL)
        check("the last one cannot be taken out", (selected(), win._chosen_artists), ("Hornist", []))

        # plain click on one of several chosen: only it (on release)
        yield from click("Band", KEY_LEFTCTRL)
        yield from click("Band")
        check("plain click on a chosen one: only it", (selected(), win._chosen_artists, albums()),
              ("Band", [], BAND))
        yield from click("Hornist", KEY_LEFTCTRL)
        yield from click("Hornist")
        check("plain click on the other chosen one: only it", (selected(), win._chosen_artists),
              ("Hornist", []))

        # Ctrl+click on the row's edge, outside the text (user report 2026-12-08: "sometimes
        # holding ctrl does not register"; the label's margins and the row's padding had no handler)
        yield from click("Band", KEY_LEFTCTRL, dy=2)
        check("Ctrl+click on the row's top edge", (selected(), win._chosen_artists), ("Hornist", ["Hornist", "Band"]))
        yield from click("Band", KEY_LEFTCTRL, dx=3)
        check("Ctrl+click on the row's left edge", (selected(), win._chosen_artists), ("Hornist", []))
        band = label_of("Band")
        yield from click("Band", KEY_LEFTCTRL, dy=band.get_parent().get_height() - 2)
        check("Ctrl+click on the row's bottom edge", (selected(), win._chosen_artists), ("Hornist", ["Hornist", "Band"]))
        yield from click("Band")
        check("(setup) only Band", (selected(), win._chosen_artists), ("Band", []))
        yield from click("Hornist", KEY_LEFTCTRL)
        yield from click("Hornist", dy=2)
        check("plain click on a chosen one's row edge: only it", (selected(), win._chosen_artists), ("Hornist", []))

        # right-click on the row's edge opens the artist's menu
        def right_click(name, dx=None, dy=None):
            pos = at(label_of(name).get_parent(), dx, dy)
            yield from run(lambda: (inp.move(*pos), inp.button(True, 273), inp.button(False, 273)))
        for where, dx, dy in (("above", None, 2), ("left of", 3, None)):
            n_menus = len(entries)
            yield from right_click("Band", dx, dy)
            check(f"right-click on the row {where} the text opens the menu", len(entries), n_menus + 1)
        label = label_of("Band")
        ok, b = label.compute_bounds(label.get_parent())  # with padding (get_width() is without)
        check("the label covers its whole row", (b.get_x(), b.get_y(), b.get_width(), b.get_height()),
              (0, 0, label.get_parent().get_width(), label.get_parent().get_height()))

        # a database reload keeps them; the artist filter drops the hidden one
        yield from click("Band", KEY_LEFTCTRL)
        win.reload_library()
        yield 1500
        check("after a reload: still both", (selected(), win._chosen_artists), ("Hornist", ["Hornist", "Band"]))
        check("after a reload: both artists' albums", albums(), BOTH)
        win._set_artist_filter("horn")
        yield 800
        check("filter hides Band: only Hornist", (selected(), win._chosen_artists, albums()),
              ("Hornist", [], HORNIST))
        win._set_artist_filter("")
        yield 500
        print("FAILED" if failures else "PASSED", failures, flush=True)
        application.quit()
        if failures:
            os._exit(1)

    gen = None

    def tick():
        nonlocal gen
        try:
            GLib.timeout_add(next(gen), tick)
        except StopIteration:
            pass
        except Exception:
            import traceback
            traceback.print_exc()
            failures.append("exception")
            application.quit()
            os._exit(1)
        return False

    def act(_a):
        nonlocal gen
        if gen is None:
            gen = steps()
            GLib.timeout_add(10, tick)
    application.connect("activate", act)
    application.run([sys.argv[0]])


main()
