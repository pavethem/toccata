#
# spec file for package toccata (openSUSE Leap 16.x / Tumbleweed)
# Built from the local source tree: run ./make-package.sh (it makes the
# tarball, fills in the version and calls rpmbuild).
#
Name:           toccata
Version:        1.0.13
Release:        1
Summary:        GTK4/libadwaita MPD client with Cantata-style tag editing
License:        GPL-2.0-or-later
Group:          Productivity/Multimedia/Sound/Players
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch
# the program lives in /usr/share/toccata, not in site-packages, so the
# generic python dependency generators and bytecompile hooks must stay out
%global __brp_python_bytecompile %{nil}
%global __pythondist_requires %{nil}
%global __python_requires %{nil}
%global __python_provides %{nil}
%if 0%{?suse_version}
BuildRequires:  python3
BuildRequires:  python3-mutagen
%endif
Requires:       python3 >= 3.11
Requires:       python3-gobject
Requires:       python3-gobject-Gdk
Requires:       python3-mutagen
Requires:       libadwaita-1-0 >= 1.5
Requires:       typelib-1_0-Adw-1
Requires:       typelib-1_0-Gtk-4_0
Requires:       typelib-1_0-GdkPixbuf-2_0
Requires:       typelib-1_0-Graphene-1_0
Requires:       typelib-1_0-Pango-1_0
Requires:       hicolor-icon-theme
Suggests:       mpd

%description
Toccata is an MPD client for GNOME written in Python with GTK 4 and
libadwaita. It includes the tag editing of Cantata (track, album,
artist, genre, renaming of files).

%prep
%setup -q

%build
sed 's|^Exec=.*|Exec=toccata %%U|' data/io.github.toccata.desktop.in > io.github.toccata.desktop

%install
install -d %{buildroot}%{_datadir}/%{name}
cp -r toccata data %{buildroot}%{_datadir}/%{name}/
find %{buildroot}%{_datadir}/%{name} -name __pycache__ -prune -exec rm -rf {} +
%if 0%{?suse_version}
# pyc files only when built on openSUSE: they must match its python3
python3 -m compileall -q -o 0 -o 1 -s %{buildroot} -p / %{buildroot}%{_datadir}/%{name}/toccata
%endif

# launcher; -P: a "toccata" folder in the current directory cannot shadow it
install -d %{buildroot}%{_bindir}
cat > %{buildroot}%{_bindir}/%{name} <<END
#!/bin/sh
export PYTHONPATH=%{_datadir}/%{name}\${PYTHONPATH:+:\$PYTHONPATH}
exec /usr/bin/python3 -P -m toccata "\$@"
END
chmod 755 %{buildroot}%{_bindir}/%{name}

install -Dm644 io.github.toccata.desktop -t %{buildroot}%{_datadir}/applications
install -Dm644 data/icons/hicolor/scalable/apps/io.github.toccata.svg \
    -t %{buildroot}%{_datadir}/icons/hicolor/scalable/apps
install -Dm644 data/icons/hicolor/symbolic/apps/io.github.toccata-symbolic.svg \
    -t %{buildroot}%{_datadir}/icons/hicolor/symbolic/apps

%check
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t . -q

%files
%doc README.md
%{_bindir}/%{name}
%{_datadir}/%{name}
%{_datadir}/applications/io.github.toccata.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.toccata.svg
%{_datadir}/icons/hicolor/symbolic/apps/io.github.toccata-symbolic.svg

%changelog
* Tue Dec 08 2026 Tino
- 1.0.13: Artist and playlist lists: Ctrl+click, drag and right-click work on
  the whole row, not only on the name's text

* Mon Dec 07 2026 Tino
- 1.0.12: Last.fm removed (its API now needs a Pro subscription); similar
  artists come from ListenBrainz and Deezer (no keys), up to 100, sorted A-Z

* Thu Dec 03 2026 Tino
- 1.0.11: The queue shows its total, like Cantata ("345 Tracks (23:45:10)"),
  next to its title

* Wed Dec 02 2026 Tino
- 1.0.10: Show the playing track works right after a touchpad fling (the
  kinetic glide made the queue flicker and stop in the wrong place)

* Tue Dec 01 2026 Tino
- 1.0.9: Playlists view: the Add to queue / Play bar sits under the track
  list, aligned with the playlist (as in the Artists view)

* Mon Nov 30 2026 Tino
- 1.0.8: Info view finds Wikipedia articles without MusicBrainz (Wikidata
  for MusicBrainz ids in the tags, else Wikipedia's search): well under a
  second instead of 13-28 s; User-Agent with the project URL (Wikipedia
  throttled the old one)

* Sun Nov 29 2026 Tino
- 1.0.7: Ctrl+click in the artist list shows several artists' albums
  together, sorted by date; drag and the right-click menu act on all of
  them (no Shift+click ranges)

* Sun Nov 29 2026 Tino
- 1.0.6: album collapse arrows in the queue and playlists look like the
  Artists view's (down / blue up, turning when toggled) instead of a
  play-like triangle; the Artists view's arrow is clickable and dimmed
  only while the pointer is off the album

* Sun Nov 29 2026 Tino
- 1.0.5: the Playlists view shows the playlist of the last run again
  (per collection) and centres it in the list

* Sat Nov 28 2026 Tino
- 1.0.4: "Open in File Manager" in the artist, album, queue, search and
  playlist menus (needs the music folder here; checked in the background);
  right-click menus in the Playlists view (playlist names, tracks, album
  headers)

* Sat Nov 28 2026 Tino
- 1.0.3: Albums view covers load quickly after a jump when not sorted by
  "Recently added" (only tiles near the view ask MPD, on-screen ones first)

* Fri Nov 27 2026 Tino
- 1.0.2: the artist list no longer jumps to the bottom after a database
  update while the window was covered by other windows

* Fri Nov 27 2026 Tino
- 1.0.1: album hover buttons no longer appear on an empty-space click;
  the artist list scrolls to the new artist after an update made in another view

* Sun Nov 15 2026 Tino
- local build from the source tree
