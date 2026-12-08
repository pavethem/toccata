"""GTK smoke test: right-click menus of the Playlists view (playlist names, tracks,
album headers) and "Open in File Manager" in the search results menu. Real pointer
input; needs the headless mutter:
    sh tests/gtk/run_headless_mutter.sh tests/gtk/gtk_smoke_plmenu.py
Exits 1 on failure."""
import argparse, os, sys, tempfile, threading
PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="toccata-smoke-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_TMP, "cfg")
os.environ["XDG_CACHE_HOME"] = os.path.join(_TMP, "cache")
MUSIC = os.path.join(_TMP, "music")
sys.path.insert(0, PROJECT)
from tests import search_mock  # noqa: E402
from tests.lazy_mock import render  # noqa: E402

BTN_RIGHT = 273
SENT = []  # commands the app sent


class H(search_mock.Handler):
    def respond(self, a):
        cmd, rest = a[0], a[1:]
        SENT.append(list(a))
        if cmd == "idle":
            return ""
        if cmd in ("noidle", "currentsong", "replay_gain_status", "outputs", "play", "albumart", "readpicture"):
            return "OK\n" if cmd not in ("albumart", "readpicture") else "ACK [50@0] {albumart} No file exists\n"
        if cmd == "clear":
            search_mock.Handler.queue[:] = []
            return "OK\n"
        if cmd == "playlistinfo":
            by = {s["file"]: s for s in self.db}
            return "".join(render(dict(by.get(u, {"file": u}), Id=str(i + 1), Pos=str(i)))
                           for i, u in enumerate(search_mock.Handler.queue)) + "OK\n"
        if cmd == "add":
            search_mock.Handler.queue.append(rest[0])
            return "OK\n"
        return super().respond(a)


def main():
    search_mock.start()
    for s in search_mock.Handler.db:
        os.makedirs(os.path.join(MUSIC, os.path.dirname(s["file"])), exist_ok=True)
    search_mock.Handler.playlists.update({
        "Mix": ["rock/a1.flac", "rock/a2.flac", "jazz/b1.flac"],
        "Evening": ["jazz/b1.flac", "rock/a1.flac", "jazz/b1.flac", "gone/x.flac"],
    })
    search_mock.Handler.queue[:] = []
    srv = search_mock.Server(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    import gi
    gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
    from gi.repository import GLib, Gtk
    from toccata import app as appmod
    appmod.APP_ID = "io.github.toccata.smoke"
    menus, entries = [], []
    real_menu = appmod._context_menu
    appmod._context_menu = lambda w, x, y, e: (entries.append(e), menus.append(real_menu(w, x, y, e)))[1] or menus[-1]
    application = appmod.App(argparse.Namespace(host="127.0.0.1", port=srv.server_address[1], password=None,
                                                music_dir=MUSIC, no_covers=True, no_highlight=False))
    failures = []

    def check(name, got, want):
        ok = got == want
        print("ok  " if ok else "FAIL", name, got, "" if ok else f"(wanted {want})", flush=True)
        if not ok:
            failures.append(name)

    def steps():
        import time
        from gi.repository import Graphene
        from tests.gtk.mutter_input import Input, start
        win = application.props.active_window
        win.fullscreen()
        yield 1500
        inp = Input()
        launched = []
        win._launch_folder = lambda f: launched.append(os.path.relpath(f, MUSIC))

        def at(widget, x=None, y=None):
            ok, p = widget.compute_point(win, Graphene.Point().init(
                widget.get_width() / 2 if x is None else x, widget.get_height() / 2 if y is None else y))
            k = win.get_surface().get_scale()
            return p.x * k, p.y * k

        def run(fn):
            t = start(fn)
            while t.is_alive():
                yield 50
            yield 400

        def labels():
            return [e[0] if e else "---" for e in entries[-1]]

        def right_click(widget, name, x=None, y=None):
            """Real right-click; checks the menu shows on the first one."""
            n = len(menus)
            pos = at(widget, x, y)
            yield from run(lambda: (inp.move(*pos), inp.button(True, BTN_RIGHT), inp.button(False, BTN_RIGHT)))
            check(f"{name}: first right-click opens a menu", len(menus) > n and menus[-1].get_visible(), True)

        def choose(label):
            menus[-1].popdown()
            next(e for e in entries[-1] if e and e[0] == label)[1]()

        def find(root, pred):
            stack = [root]
            while stack:
                w = stack.pop()
                if pred(w):
                    return w
                c = w.get_last_child()
                while c is not None:
                    stack.append(c)
                    c = c.get_prev_sibling()

        win.views.set_visible_child_name("playlists")
        yield 1000
        def pl_label(name):
            return find(win.pl_view, lambda w: isinstance(w, Gtk.Label) and getattr(w, "playlist", None) == name)

        def pl_select(name):
            win.pl_sel.set_selected([win.pl_names.get_string(i) for i in range(win.pl_names.get_n_items())].index(name))

        # 0. right-click on a row's edge, outside the name's text (user report 2026-12-08:
        # the label had margins, the row's edges had no menu)
        pl_select("Evening")
        yield 500
        yield from right_click(pl_label("Mix").get_parent(), "playlist row's top-left edge", 3, 2)
        check("edge menu is the playlist's", labels()[0], "Add to Queue")
        menus[-1].popdown()
        yield 300

        # 1. right-click on a playlist name does not show (load) it: menu for the whole playlist
        pl_select("Evening")
        yield 500
        label = pl_label("Mix")
        check("playlist label found", label is not None, True)
        SENT.clear()
        yield from right_click(label, "playlist name")
        check("playlist name menu", labels(), ["Add to Queue", "Play", "---", "Rename…", "Remove Duplicates",
                                               "Remove Invalid Tracks", "---", "Delete Playlist…"])
        check("right-click does not show that playlist",
              (win._pl_name, win.pl_sel.get_selected_item().get_string()), ("Evening", "Evening"))
        check("right-click sends nothing to MPD", [c for c in SENT if c[0] not in ("idle", "noidle")], [])
        choose("Add to Queue")
        yield 800
        check("Add to Queue loads the playlist", search_mock.Handler.queue,
              ["rock/a1.flac", "rock/a2.flac", "jazz/b1.flac"])
        # the other entries act on the right-clicked playlist, not the shown one
        search_mock.Handler.playlists["Other"] = ["rock/a1.flac", "rock/a1.flac", "gone/y.flac", "jazz/b1.flac"]
        win.refresh_playlists()
        yield 500
        yield from right_click(pl_label("Other"), "other playlist")
        choose("Remove Duplicates")
        yield 1000
        check("Remove Duplicates on the right-clicked playlist", search_mock.Handler.playlists["Other"],
              ["rock/a1.flac", "gone/y.flac", "jazz/b1.flac"])
        check("shown playlist untouched", search_mock.Handler.playlists["Evening"],
              ["jazz/b1.flac", "rock/a1.flac", "jazz/b1.flac", "gone/x.flac"])
        yield from right_click(pl_label("Other"), "other playlist again")
        choose("Remove Invalid Tracks")
        yield 1000
        check("Remove Invalid Tracks on it", search_mock.Handler.playlists["Other"], ["rock/a1.flac", "jazz/b1.flac"])
        real_ask, real_confirm = appmod._ask_name, appmod._confirm
        appmod._ask_name = lambda parent, heading, body, initial, verb, on_name, problem=None, **k: on_name("Renamed")
        appmod._confirm = lambda parent, heading, body, verb, on_confirm: on_confirm()
        yield from right_click(pl_label("Other"), "other playlist, rename")
        choose("Rename…")
        yield 800
        check("renamed", sorted(search_mock.Handler.playlists), ["Evening", "Mix", "Renamed"])
        check("still shows Evening", win._pl_name, "Evening")
        pl_select("Mix")  # not the first: a refresh with nothing shown falls back to the first
        yield 500
        yield from right_click(pl_label("Renamed"), "renamed playlist, delete")
        choose("Delete Playlist…")
        yield 800
        check("deleted", sorted(search_mock.Handler.playlists), ["Evening", "Mix"])
        check("still shows Mix after delete", win._pl_name, "Mix")
        appmod._ask_name, appmod._confirm = real_ask, real_confirm
        pl_select("Mix")
        yield 500
        # 2. a track row (ungrouped): selects it, menu for it
        win._set_pl_grouped(False)
        yield 500
        rows = [o.row for o in win._pl_objs if o.row is not None]
        check("track rows shown", len(rows), 3)
        yield from right_click(rows[2], "playlist track", 40)
        check("track menu", labels(), ["Add to Queue", "Play", "Add to Playlist…", "---", "Show in Artists",
                                       "Show in Albums", "Edit Tags…", "Open in File Manager", "---",
                                       "Remove from Playlist"])
        check("right-click selects that track", win._pl_selected_positions(), [2])
        choose("Open in File Manager")
        yield 600
        check("track Open in File Manager", launched[-1:], ["jazz"])
        # 3. right-click inside a two-track selection: menu for both
        appmod._select_like_click(win.pl_songs_view, 0)
        appmod._select_like_click(win.pl_songs_view, 1, extend=True)
        yield 300
        rows = [o.row for o in win._pl_objs if o.row is not None]
        yield from right_click(rows[1], "selected tracks", 40)
        check("selection kept", win._pl_selected_positions(), [0, 1])
        check("remove label counts", labels()[-1], "Remove 2 from Playlist")
        choose("Remove 2 from Playlist")
        yield 800
        check("removed from the stored playlist", search_mock.Handler.playlists["Mix"], ["jazz/b1.flac"])
        # 4. album header (grouped): menu for the whole album
        search_mock.Handler.playlists["Mix"] = ["rock/a1.flac", "rock/a2.flac", "jazz/b1.flac"]
        win.refresh_playlists()
        win._set_pl_grouped(True)
        yield 800
        header = next((it.widget for it in win._pl_album_items.values()
                       if it.widget is not None and it.group.start == 0), None)
        check("album header shown", header is not None, True)
        if header is not None:
            yield from right_click(header, "album header", 30)
            check("header menu ends with", labels()[-1], "Remove 2 from Playlist")
            check("header selects the album", win._pl_selected_positions(), [0, 1])
            choose("Play")
            yield 800
            check("header Play", search_mock.Handler.queue, ["rock/a1.flac", "rock/a2.flac"])
        # 5. search results menu
        songs = [appmod.Song(s) for s in search_mock.Handler.db[:2]]
        win.views.set_visible_child_name("search")
        win.search_store.splice(0, win.search_store.get_n_items(), songs)
        win.search_stack.set_visible_child_name("results")
        yield 500
        win._search_menu(songs[0], win.search_view, 10, 10)
        check("search menu has Open in File Manager", labels()[-1], "Open in File Manager")
        choose("Open in File Manager")
        yield 600
        check("search Open in File Manager", launched[-1:], ["rock"])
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
