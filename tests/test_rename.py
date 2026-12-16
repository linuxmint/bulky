"""Exercise the real Gio rename worker and its main-loop callback."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "usr/lib/bulky"))
import bulky
from gi.repository import Gio, GLib, Gtk


class BatchRenameTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

        # Only the model and the main loop are needed, no display or settings.
        self.window = bulky.MainWindow.__new__(bulky.MainWindow)
        self.window.model = Gtk.ListStore(Gio.Icon, str, str, object, object)
        self.window.uris = set()
        self.window.window = Mock()
        self.window.window.get_focus.return_value = None
        self.window.headerbar = Mock()
        self.window.content_box = Mock()
        self.window.rename_button = Mock()
        self.window.error_label = Mock()
        self.window.infobar = Mock()
        self.window.busy = self.window.preview_again = self.window.busy_shown = False

    def add_file(self, name):
        path = self.folder / name
        path.write_text(name)
        self.add_row(path, "new-" + name)

    def add_row(self, path, target):
        obj = bulky.FileObject(str(path), 1)
        self.window.uris.add(obj.uri)
        self.window.model.append([obj.icon, obj.name, target, obj, None])

    def rename(self):
        self.window.on_rename_button(None)
        loop = GLib.MainContext.default()
        expired = False

        def timeout():
            nonlocal expired
            expired = True

        timer = GLib.timeout_add_seconds(5, timeout)
        while self.window.busy and not expired:
            loop.iteration(True)
        self.assertFalse(expired, "Rename worker did not finish")
        GLib.source_remove(timer)

    def test_collision_does_not_stop_later_renames(self):
        for name in ("a", "b", "c"):
            self.add_file(name)
        conflict = self.folder / "new-b"
        conflict.write_text("keep me")

        self.rename()

        self.assertEqual(conflict.read_text(), "keep me")
        self.assertEqual((self.folder / "b").read_text(), "b")
        self.assertEqual((self.folder / "new-a").read_text(), "a")
        self.assertTrue((self.folder / "new-c").is_file())
        self.assertEqual((self.folder / "new-c").read_text(), "c")
        self.assertEqual({row[bulky.COL_NAME] for row in self.window.model},
                         {"new-a", "b", "new-c"})
        self.assertEqual(self.window.uris, {(self.folder / name).as_uri()
                                           for name in ("new-a", "b", "new-c")})
        self.window.infobar.show.assert_called_once()
        self.window.rename_button.set_sensitive.assert_called_with(True)

        # After resolving the conflict, retry only the unchanged row.
        conflict.rename(self.folder / "saved")
        self.window.infobar.hide.reset_mock()
        self.rename()
        self.assertEqual(conflict.read_text(), "b")
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()),
                         ["new-a", "new-b", "new-c", "saved"])
        self.window.infobar.hide.assert_called_once()
        self.window.rename_button.set_sensitive.assert_called_with(False)

    def test_retry_after_selected_parent_directories_move(self):
        outer = self.folder / "outer"
        inner = outer / "inner"
        inner.mkdir(parents=True)
        (inner / "a").write_text("original")
        (inner / "new-a").write_text("keep me")
        (inner / "b").write_text("unchanged")
        for path in (outer, inner, inner / "a", inner / "b"):
            target = path.name if path.name == "b" else "new-" + path.name
            self.add_row(path, target)

        self.rename()

        moved = self.folder / "new-outer" / "new-inner"
        self.assertEqual((moved / "new-a").read_text(), "keep me")
        expected = (moved.parent, moved, moved / "a", moved / "b")
        self.assertEqual(self.window.uris, {path.as_uri() for path in expected})
        (moved / "new-a").rename(moved / "saved")
        self.rename()
        self.assertEqual((moved / "new-a").read_text(), "original")
        self.assertEqual((moved / "b").read_text(), "unchanged")

    def test_multiple_failures_are_reported_together(self):
        for name in ("a", "b", "c"):
            self.add_file(name)
            (self.folder / ("new-" + name)).write_text("existing")

        self.rename()

        self.window.error_label.set_text.assert_called_once()
        message = self.window.error_label.set_text.call_args.args[0]
        first = self.window.model[0][bulky.COL_FILE]
        self.assertIn(first.get_path_or_uri_for_display(), message)
        self.assertGreater(len(message.splitlines()), 1)
        self.assertIn("2", message.splitlines()[-1])
        self.assertEqual({row[bulky.COL_NAME] for row in self.window.model},
                         {"a", "b", "c"})


if __name__ == "__main__":
    unittest.main()
