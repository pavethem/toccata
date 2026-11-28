"""GTK smoke test: the FIRST real right-click on an album header, an artist row, a
queue row and an album tile opens its menu (user report 2026-11-28: the first one
was ignored). Real pointer input; needs the headless mutter:
    sh tests/gtk/run_headless_mutter.sh tests/gtk/gtk_smoke_rightclick.py
Exits 1 on failure."""
import argparse, os, sys, tempfile, threading
PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="toccata-smoke-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_TMP, "cfg")
os.environ["XDG_CACHE_HOME"] = os.path.join(_TMP, "cache")
MUSIC = os.path.join(_TMP, "music")
sys.path.insert(0, PROJECT)
from tests import lazy_mock
from tests.lazy_mock import LazyHandler

BTN_RIGHT = 273
QUEUE = ["rock/1.flac", "jazz/1.flac"]


class H(LazyHandler):
    def respond(self, a):
        cmd = a[0]
        if cmd == "idle":
            return ""
        if cmd in ("noidle", "currentsong", "replay_gain_status", "tagtypes", "outputs", "listplaylists"):
            return "OK\n"
        if cmd in ("albumart", "readpicture"):
            return "ACK [50@0] {albumart} No file exists\n"
        if cmd == "playlistinfo":
            return "".join(f"file: {u}\nTitle: T{i}\nArtist: Band\nAlbum: Debut\nId: {i + 1}\nPos: {i}\n"
                           for i, u in enumerate(QUEUE)) + "OK\n"
        return super().respond(a)


def main():
    db = lazy_mock.genre_db()
    for s in db:
        os.makedirs(os.path.join(MUSIC, os.path.dirname(s["file"])), exist_ok=True)
    srv, _ = lazy_mock.start(db=db)
    srv.shutdown(); srv.server_close()
    srv = lazy_mock.LazyServer(("127.0.0.1", 0), H)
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
        from gi.repository import Graphene
        from tests.gtk.mutter_input import Input, start
        win = application.props.active_window
        win.fullscreen()
        yield 1500
        inp = Input()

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

        import time as _time

        def right_click(widget, name, x=None):
            n = len(menus)
            pos = at(widget, x)
            t0 = _time.monotonic()
            yield from run(lambda: (inp.move(*pos), inp.button(True, BTN_RIGHT), inp.button(False, BTN_RIGHT)))
            shown = len(menus) > n and menus[-1].get_visible()
            labels = []
            if len(menus) > n:
                m = menus[-1].get_menu_model()
                for i in range(m.get_n_items()):
                    sec = m.get_item_link(i, "section")
                    labels += [sec.get_item_attribute_value(j, "label").get_string() for j in range(sec.get_n_items())]
            check(f"{name}: first right-click opens the menu", shown, True)
            check(f"{name}: menu opened without waiting", _time.monotonic() - t0 < 1.5, True)
            check(f"{name}: has Open in File Manager", "Open in File Manager" in labels, True)
            if len(menus) > n:
                menus[-1].popdown()
            yield 400

        # the music folder behaves like a sleeping autofs/NFS mount: each stat takes 3 s.
        # Nothing may stat it on the UI thread when a menu opens.
        import time as _time
        real_isdir = win.music_probe._isdir
        win.music_probe._isdir = lambda p: (_time.sleep(3), real_isdir(p))[1]
        names = [win.artist_store.get_string(i) for i in range(win.artist_store.get_n_items())]
        win.art_sel.set_selected(names.index("Band"))
        yield 1200
        rows = win._album_rows()
        yield from right_click(rows[0].header, "album header", 60)
        stack, label = [win.art_view], None
        while stack:
            w = stack.pop()
            if isinstance(w, Gtk.Label) and getattr(w, "artist", None) == "Hornist":
                label = w
                break
            c = w.get_last_child()
            while c is not None:
                stack.append(c)
                c = c.get_prev_sibling()
        yield from right_click(label, "artist row")
        qrows = [s.row for s in (win.queue_store.get_item(i) for i in range(win.queue_store.get_n_items()))
                 if getattr(s, "row", None) is not None]
        check("queue rows shown", len(qrows) >= 1, True)
        if qrows:
            launched = []
            win._launch_folder = lambda f: launched.append(os.path.relpath(f, MUSIC))
            yield from right_click(qrows[0], "queue row")
            next(e for e in entries[-1] if e and e[0] == "Open in File Manager")[1]()
            yield 3500  # the lookup stats (3 s here) in the background
            check("queue row: opens the track's folder", launched, ["rock"])
        win.views.set_visible_child_name("albums")
        yield 2500
        tile = next((win.albums_store.get_item(i).tile for i in range(win.albums_store.get_n_items())
                     if win.albums_store.get_item(i).tile is not None), None)
        if tile is not None:
            yield from right_click(tile, "album tile")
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
        return False

    def act(_a):
        nonlocal gen
        if gen is None:
            gen = steps()
            GLib.timeout_add(10, tick)
    application.connect("activate", act)
    application.run([sys.argv[0]])


main()
