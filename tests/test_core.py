"""Core tests for quickfiles (GUI-free modules only)."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from quickfiles import fileops, guiconfig, places


class TestHumanSize(unittest.TestCase):
    def test_bytes(self):
        self.assertEqual(fileops.human_size(0), "0 B")
        self.assertEqual(fileops.human_size(1023), "1023 B")

    def test_units(self):
        self.assertEqual(fileops.human_size(1536), "1.5 KB")
        self.assertEqual(fileops.human_size(10 * 1024 * 1024), "10 MB")
        self.assertEqual(fileops.human_size(3 * 1024 ** 3), "3.0 GB")

    def test_none(self):
        self.assertEqual(fileops.human_size(None), "")


class TestUniqueName(unittest.TestCase):
    def test_no_collision(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(fileops.unique_name(d, "a.txt"),
                             os.path.join(d, "a.txt"))

    def test_collision_numbering(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "a.txt"), "w").close()
            self.assertEqual(fileops.unique_name(d, "a.txt"),
                             os.path.join(d, "a (2).txt"))
            open(os.path.join(d, "a (2).txt"), "w").close()
            self.assertEqual(fileops.unique_name(d, "a.txt"),
                             os.path.join(d, "a (3).txt"))

    def test_tar_gz(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "x.tar.gz"), "w").close()
            self.assertEqual(fileops.unique_name(d, "x.tar.gz"),
                             os.path.join(d, "x (2).tar.gz"))


class TestTrash(unittest.TestCase):
    def test_manual_trash_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_DATA_HOME"] = d
            victim = os.path.join(d, "doomed.txt")
            with open(victim, "w") as f:
                f.write("bye")
            old_which = fileops.shutil.which
            fileops.shutil.which = lambda *_: None      # force the manual path
            try:
                fileops.trash([victim])
            finally:
                fileops.shutil.which = old_which
                os.environ.pop("XDG_DATA_HOME")
            self.assertFalse(os.path.exists(victim))
            tfiles = os.path.join(d, "Trash", "files")
            tinfo = os.path.join(d, "Trash", "info")
            self.assertEqual(os.listdir(tfiles), ["doomed.txt"])
            info = open(os.path.join(tinfo, "doomed.txt.trashinfo")).read()
            self.assertIn("[Trash Info]", info)
            self.assertIn("Path=", info)
            self.assertIn("DeletionDate=", info)

    def test_missing_raises(self):
        with self.assertRaises(fileops.QuickFilesError):
            fileops.trash(["/no/such/file/anywhere"])


class TestPlanTransfer(unittest.TestCase):
    def test_into_itself_refused(self):
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, "sub")
            os.makedirs(sub)
            with self.assertRaises(fileops.QuickFilesError):
                fileops.plan_transfer([sub], sub)

    def test_collision_reported_not_silently_renamed(self):
        """A name clash is the GUI's decision, not the planner's.

        The planner used to auto-rename every collision, which is why there was
        no way to skip or replace an existing file.  It now keeps the real
        destination and records the clash for the caller to resolve.
        """
        with tempfile.TemporaryDirectory() as d:
            src_dir = os.path.join(d, "src"); os.makedirs(src_dir)
            src = os.path.join(src_dir, "f.txt")
            open(src, "w").close()
            clash = os.path.join(d, "f.txt")
            open(clash, "w").close()
            plan = fileops.plan_transfer([src], d)
            self.assertEqual(plan.ops, [("file", src, clash)])
            self.assertEqual(plan.conflicts, [clash])

    def test_paste_into_own_folder_copies_beside(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "f.txt")
            open(src, "w").close()
            plan = fileops.plan_transfer([src], d)
            self.assertEqual(plan.ops,
                             [("file", src, os.path.join(d, "f (2).txt"))])
            self.assertEqual(plan.conflicts, [])

    def test_tree_is_expanded_with_counts_and_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            deep = os.path.join(d, "tree", "a", "b")
            os.makedirs(deep)
            for i, path in enumerate((os.path.join(d, "tree", "one.bin"),
                                      os.path.join(deep, "two.bin"))):
                with open(path, "wb") as f:
                    f.write(b"x" * (100 * (i + 1)))
            dest = os.path.join(d, "dest"); os.makedirs(dest)
            plan = fileops.plan_transfer([os.path.join(d, "tree")], dest)
            self.assertEqual(plan.files, 2)        # both files, not "1 item"
            self.assertEqual(plan.dirs, 3)         # tree, a, b
            self.assertEqual(plan.total_bytes, 300)
            self.assertIn(("file", os.path.join(deep, "two.bin"),
                           os.path.join(dest, "tree", "a", "b", "two.bin")),
                          plan.ops)


class TestCopyStream(unittest.TestCase):
    def test_copies_content_and_reports_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "s.bin"); dst = os.path.join(d, "t.bin")
            with open(src, "wb") as f:
                f.write(b"a" * 5000)
            seen = []
            self.assertTrue(fileops.copy_stream(src, dst, seen.append))
            self.assertEqual(open(dst, "rb").read(), b"a" * 5000)
            self.assertEqual(sum(seen), 5000)

    def test_cancel_removes_the_partial_file(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "s.bin"); dst = os.path.join(d, "t.bin")
            with open(src, "wb") as f:
                f.write(b"a" * 5000)
            self.assertFalse(
                fileops.copy_stream(src, dst, should_stop=lambda: True))
            self.assertFalse(os.path.exists(dst))   # no truncated leftover


class TestRunOp(unittest.TestCase):
    def test_dir_op_merges_into_existing(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "existing")
            os.makedirs(target)
            keep = os.path.join(target, "keep.txt")
            open(keep, "w").close()
            self.assertTrue(fileops.run_op("dir", os.path.join(d, "src"), target))
            self.assertTrue(os.path.exists(keep))   # merge, never clobber

    def test_link_is_recreated_not_followed(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "real.txt")
            open(target, "w").close()
            link = os.path.join(d, "link"); os.symlink(target, link)
            out = os.path.join(d, "copy")
            self.assertTrue(fileops.run_op("link", link, out))
            self.assertTrue(os.path.islink(out))
            self.assertEqual(os.readlink(out), target)


class TestTypeDescription(unittest.TestCase):
    def test_folder(self):
        self.assertEqual(fileops.type_description(tempfile.gettempdir()), "Folder")

    def test_mime(self):
        self.assertEqual(fileops.type_description("/x/a.png", "image/png"),
                         "PNG image")
        self.assertEqual(fileops.type_description("/x/a.txt", "text/plain"), "Text")

    def test_ext_fallback(self):
        self.assertEqual(fileops.type_description("/x/a.xyz"), "XYZ file")


class TestGuiConfig(unittest.TestCase):
    def test_roundtrip_preserves_unknown_keys(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_CONFIG_HOME"] = d
            try:
                cfg = guiconfig.load()
                cfg["view_mode"] = "icons"
                cfg["future_key"] = {"kept": True}
                guiconfig.save(cfg)
                again = guiconfig.load()
                self.assertEqual(again["view_mode"], "icons")
                self.assertEqual(again["future_key"], {"kept": True})
            finally:
                os.environ.pop("XDG_CONFIG_HOME")


class TestPlaces(unittest.TestCase):
    def test_home_always_present(self):
        labels = [p.label for p in places.standard_places()]
        self.assertIn("Home", labels)

    def test_volumes_root(self):
        vols = places.mounted_volumes()
        self.assertTrue(any(v.path == "/" for v in vols))

    def test_base_disk(self):
        self.assertEqual(places.base_disk("sda3"), "sda")
        self.assertEqual(places.base_disk("nvme0n1p2"), "nvme0n1")
        self.assertEqual(places.base_disk("mmcblk0p1"), "mmcblk0")
        self.assertEqual(places.base_disk("vdb1"), "vdb")

    def test_volume_kinds(self):
        for v in places.mounted_volumes():
            self.assertIn(v.kind, ("device", "usb"))


class TestArchives(unittest.TestCase):
    def test_zip_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, "proj")
            os.makedirs(os.path.join(sub, "inner"))
            with open(os.path.join(sub, "a.txt"), "w") as f:
                f.write("hello")
            open(os.path.join(sub, "inner", "b.txt"), "w").close()
            z = fileops.compress_zip([sub], d)
            self.assertTrue(z.endswith("proj.zip"))
            self.assertTrue(fileops.is_archive(z))
            out = fileops.extract_archive(z, d, into_subdir=True)
            self.assertEqual(os.path.basename(out), "proj (2)")
            self.assertTrue(os.path.isfile(
                os.path.join(out, "proj", "a.txt")))

    def test_stem(self):
        self.assertEqual(fileops.archive_stem("/x/photos.tar.gz"), "photos")
        self.assertEqual(fileops.archive_stem("/x/a.zip"), "a")

    def test_multi_zip_named_after_dest(self):
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "Stuff")
            os.makedirs(dest)
            f1, f2 = os.path.join(d, "1.txt"), os.path.join(d, "2.txt")
            open(f1, "w").close()
            open(f2, "w").close()
            z = fileops.compress_zip([f1, f2], dest)
            self.assertEqual(os.path.basename(z), "Stuff.zip")


class TestShortcut(unittest.TestCase):
    def test_naming(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "report.txt")
            open(target, "w").close()
            link = fileops.make_shortcut(target, d)
            self.assertEqual(os.path.basename(link), "report - Shortcut.txt")
            self.assertTrue(os.path.islink(link))
            link2 = fileops.make_shortcut(target, d)
            self.assertEqual(os.path.basename(link2),
                             "report - Shortcut (2).txt")


class TestTrashRestore(unittest.TestCase):
    def test_find_and_restore(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_DATA_HOME"] = d
            victim = os.path.join(d, "cat.txt")
            with open(victim, "w") as f:
                f.write("meow")
            old_which = fileops.shutil.which
            fileops.shutil.which = lambda *_: None
            try:
                fileops.trash([victim])
                hit = fileops.find_trashed(victim)
                self.assertIsNotNone(hit)
                back = fileops.restore_trashed(hit[0])
            finally:
                fileops.shutil.which = old_which
                os.environ.pop("XDG_DATA_HOME")
            self.assertEqual(back, victim)
            self.assertEqual(open(victim).read(), "meow")

    def test_empty_trash(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_DATA_HOME"] = d
            victim = os.path.join(d, "gone.txt")
            open(victim, "w").close()
            old_which = fileops.shutil.which
            fileops.shutil.which = lambda *_: None
            try:
                fileops.trash([victim])
                n = fileops.empty_trash()
            finally:
                fileops.shutil.which = old_which
                os.environ.pop("XDG_DATA_HOME")
            self.assertEqual(n, 1)
            self.assertEqual(
                os.listdir(os.path.join(d, "Trash", "files")), [])
            self.assertEqual(
                os.listdir(os.path.join(d, "Trash", "info")), [])


class TestSearch(unittest.TestCase):
    def test_finds_nested_case_insensitive(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "sub", "deeper"))
            open(os.path.join(d, "sub", "deeper", "Report-Final.txt"),
                 "w").close()
            open(os.path.join(d, "other.txt"), "w").close()
            hits = list(fileops.search_iter(d, "report"))
            self.assertEqual(len(hits), 1)
            self.assertTrue(hits[0].endswith("Report-Final.txt"))

    def test_skips_hidden_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".git"))
            open(os.path.join(d, ".git", "match.txt"), "w").close()
            self.assertEqual(list(fileops.search_iter(d, "match")), [])
            self.assertEqual(len(list(fileops.search_iter(
                d, "match", include_hidden=True))), 1)


class TestBatchRename(unittest.TestCase):
    def test_extensions_kept(self):
        with tempfile.TemporaryDirectory() as d:
            a = os.path.join(d, "x.jpg")
            b = os.path.join(d, "y.png")
            open(a, "w").close()
            open(b, "w").close()
            plan = fileops.plan_batch_rename([a, b], "Holiday")
            self.assertEqual([os.path.basename(n) for _o, n in plan],
                             ["Holiday (1).jpg", "Holiday (2).png"])

    def test_single_keeps_plain_name(self):
        with tempfile.TemporaryDirectory() as d:
            a = os.path.join(d, "x.jpg")
            open(a, "w").close()
            plan = fileops.plan_batch_rename([a], "Beach")
            self.assertEqual([os.path.basename(n) for _o, n in plan],
                             ["Beach.jpg"])

    def test_slash_refused(self):
        with self.assertRaises(fileops.QuickFilesError):
            fileops.plan_batch_rename(["/x/a.txt"], "a/b")


class TestNetmounts(unittest.TestCase):
    def test_parse_proc_mounts(self):
        from quickfiles import netmounts
        text = ("//nas.local/media /home/u/Network/nas.local/media cifs rw 0 0\n"
                "/dev/sda1 / ext4 rw 0 0\n"
                "//1.2.3.4/backup /mnt/backup smb3 rw 0 0\n")
        ms = netmounts.parse_proc_mounts(text)
        self.assertEqual(len(ms), 2)
        self.assertEqual(ms[0].label, "media on nas.local")
        self.assertEqual(ms[0].url, "smb://nas.local/media")
        self.assertEqual(ms[1].via, "cifs")

    def test_parse_gvfs_entry(self):
        from quickfiles import netmounts
        self.assertEqual(netmounts.parse_gvfs_entry(
            "smb-share:server=nas,share=media"), ("nas", "media"))
        self.assertIsNone(netmounts.parse_gvfs_entry("mtp:host=phone"))

    def test_credentials_roundtrip(self):
        from quickfiles import netmounts
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_CONFIG_HOME"] = d
            try:
                netmounts.save_credentials("nas", "media", "bob", "s3cret",
                                           "WORKGROUP")
                p = netmounts.cred_path("nas", "media")
                self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
                cred = netmounts.load_credentials("nas", "media")
                self.assertEqual(cred, {"username": "bob",
                                        "password": "s3cret",
                                        "domain": "WORKGROUP"})
                netmounts.forget_credentials("nas", "media")
                self.assertFalse(os.path.exists(p))
            finally:
                os.environ.pop("XDG_CONFIG_HOME")


class TestSearchIndex(unittest.TestCase):
    def test_build_query_staleness(self):
        from quickfiles import searchindex
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_CACHE_HOME"] = os.path.join(d, "cache")
            try:
                root = os.path.join(d, "files")
                os.makedirs(os.path.join(root, "docs", ".hiddendir"))
                open(os.path.join(root, "docs", "Annual-Report.pdf"),
                     "w").close()
                open(os.path.join(root, "docs", ".secret.txt"), "w").close()
                n = searchindex.build([root])
                self.assertEqual(n, 2)              # docs dir + the pdf
                self.assertFalse(searchindex.is_stale())
                self.assertTrue(searchindex.covers(
                    os.path.join(root, "docs")))
                self.assertFalse(searchindex.covers("/etc"))
                hits = searchindex.query("report", root)
                self.assertEqual(len(hits), 1)
                self.assertTrue(hits[0].endswith("Annual-Report.pdf"))
                # verify=True drops entries deleted after the build
                os.unlink(hits[0])
                self.assertEqual(searchindex.query("report", root), [])
            finally:
                os.environ.pop("XDG_CACHE_HOME")

    def test_like_wildcards_escaped(self):
        from quickfiles import searchindex
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_CACHE_HOME"] = os.path.join(d, "cache")
            try:
                root = os.path.join(d, "files")
                os.makedirs(root)
                open(os.path.join(root, "100%.txt"), "w").close()
                open(os.path.join(root, "plain.txt"), "w").close()
                searchindex.build([root])
                hits = searchindex.query("0%", root)
                self.assertEqual(len(hits), 1)
                self.assertTrue(hits[0].endswith("100%.txt"))
            finally:
                os.environ.pop("XDG_CACHE_HOME")


class TestSystemPath(unittest.TestCase):
    def test_home_is_not_system(self):
        self.assertFalse(fileops.is_system_path(
            os.path.expanduser("~/Documents/x.txt")))

    def test_etc_is_system(self):
        self.assertTrue(fileops.is_system_path("/etc/hosts"))
        self.assertTrue(fileops.is_system_path("/usr/bin/python3"))

    def test_media_is_not_system(self):
        self.assertFalse(fileops.is_system_path("/media/usb/photo.jpg"))
        self.assertFalse(fileops.is_system_path("/tmp/scratch.txt"))


class TestApps(unittest.TestCase):
    def test_build_command_field_codes(self):
        from quickfiles import apps
        app = apps.DesktopApp("x.desktop", "X", "editor --new %F", "",
                              frozenset(), False)
        cmd = apps.build_command(app, ["/a b.txt", "/c.txt"])
        self.assertEqual(cmd, ["editor", "--new", "/a b.txt", "/c.txt"])

    def test_build_command_appends_when_no_code(self):
        from quickfiles import apps
        app = apps.DesktopApp("x.desktop", "X", "viewer", "",
                              frozenset(), False)
        self.assertEqual(apps.build_command(app, ["/f.png"]),
                         ["viewer", "/f.png"])

    def test_parse_desktop(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.desktop")
            with open(p, "w") as f:
                f.write("[Desktop Entry]\nType=Application\nName=Demo\n"
                        "Name[de]=Demo DE\nExec=demo %f\n"
                        "MimeType=text/plain;\n[Extra]\nName=Nope\n")
            from quickfiles import apps
            e = apps._parse_desktop(p)
            self.assertEqual(e["Name"], "Demo")
            self.assertEqual(e["MimeType"], "text/plain;")


if __name__ == "__main__":
    unittest.main()


class TestHumanDuration(unittest.TestCase):
    def test_scale(self):
        self.assertEqual(fileops.human_duration(3), "a few seconds")
        self.assertEqual(fileops.human_duration(47), "45 seconds")
        self.assertEqual(fileops.human_duration(60), "1 minute")
        self.assertEqual(fileops.human_duration(150), "2 minutes")
        self.assertEqual(fileops.human_duration(3600), "1 hour")
        self.assertEqual(fileops.human_duration(3600 * 2 + 300), "2 hours 5 minutes")

    def test_unknown_is_blank(self):
        self.assertEqual(fileops.human_duration(None), "")
        self.assertEqual(fileops.human_duration(-1), "")


class TestRateEstimator(unittest.TestCase):
    def test_converges_on_a_steady_rate(self):
        r = fileops.RateEstimator()
        t, done = 0.0, 0
        r.update(done, t)
        for _ in range(60):                    # 6 s at 1 MB per 100 ms
            t += 0.1; done += 1_000_000
            r.update(done, t)
        self.assertAlmostEqual(r.rate, 10_000_000, delta=500_000)

    def test_eta_is_withheld_until_there_is_evidence(self):
        r = fileops.RateEstimator()
        r.update(0, 0.0)
        r.update(1_000_000, 0.1)
        self.assertIsNone(r.eta(10_000_000))   # <1 s of samples: no guess
        r.update(20_000_000, 2.0)
        self.assertIsNotNone(r.eta(10_000_000))

    def test_eta_zero_when_nothing_remains(self):
        self.assertEqual(fileops.RateEstimator().eta(0), 0.0)

    def test_no_division_by_zero_on_repeated_timestamps(self):
        r = fileops.RateEstimator()
        r.update(0, 5.0)
        r.update(100, 5.0)                     # same instant
        self.assertEqual(r.rate, 0.0)


class TestRouteGate(unittest.TestCase):
    def test_same_route_shares_one_lock(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a"), os.path.join(d, "b")
            os.makedirs(a); os.makedirs(b)
            self.assertIs(fileops.route_gate(a, b), fileops.route_gate(a, b))
            # order must not matter: it is one route, not two
            self.assertIs(fileops.route_gate(a, b), fileops.route_gate(b, a))

    def test_missing_paths_resolve_to_their_parent_device(self):
        with tempfile.TemporaryDirectory() as d:
            here = os.path.join(d, "does-not-exist-yet", "deeper")
            self.assertIs(fileops.route_gate(d, here), fileops.route_gate(d, d))

    def test_gate_is_taken_once_per_chunk(self):
        class Counting:
            def __init__(self):
                self.acquires = 0
                self.held = 0
                self.max_held = 0

            def acquire(self, timeout=None):
                self.acquires += 1
                self.held += 1
                self.max_held = max(self.max_held, self.held)
                return True

            def release(self):
                self.held -= 1

        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "s.bin"), os.path.join(d, "t.bin")
            chunks = 3
            with open(src, "wb") as f:
                f.write(b"x" * (fileops._CHUNK * chunks))
            g = Counting()
            self.assertTrue(fileops.copy_stream(src, dst, gate=g))
            # one per chunk, plus the final read that returns empty
            self.assertEqual(g.acquires, chunks + 1)
            self.assertEqual(g.held, 0)          # always released
            self.assertEqual(g.max_held, 1)      # never re-entered
            self.assertEqual(os.path.getsize(dst), fileops._CHUNK * chunks)

    def test_cancel_does_not_queue_behind_the_gate(self):
        """A cancelled copy must not wait on a route it is abandoning."""
        import threading as _t
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "s.bin"), os.path.join(d, "t.bin")
            with open(src, "wb") as f:
                f.write(b"x" * (fileops._CHUNK * 2))
            gate = _t.Lock()
            gate.acquire()                        # someone else holds the route
            try:
                start = time.monotonic()
                ok = fileops.copy_stream(src, dst, should_stop=lambda: True,
                                         gate=gate)
                elapsed = time.monotonic() - start
            finally:
                gate.release()
            self.assertFalse(ok)
            self.assertLess(elapsed, 5)           # not the 30 s gate timeout
            self.assertFalse(os.path.exists(dst))


class TestNetworkDetection(unittest.TestCase):
    # a real x-systemd.automount share: autofs trigger, cifs stacked on top,
    # both claiming the same mount point
    STACKED = [
        "25 30 0:24 / / rw shared:1 - ext4 /dev/nvme0n1p6 rw",
        "46 33 0:52 / /mnt/nas-d rw shared:9 - autofs systemd-1 rw",
        "112 46 0:57 / /mnt/nas-d rw shared:9 - cifs //192.168.1.243/D rw",
    ]

    def test_topmost_mount_wins_over_the_automount_trigger(self):
        self.assertEqual(
            fileops._fstype_of("/mnt/nas-d", list(self.STACKED)), "cifs")
        self.assertEqual(
            fileops._fstype_of("/mnt/nas-d/a/b", list(self.STACKED)), "cifs")

    def test_longest_mount_point_wins(self):
        self.assertEqual(fileops._fstype_of("/etc", list(self.STACKED)), "ext4")

    def test_unknown_path_has_no_type(self):
        self.assertEqual(fileops._fstype_of("/x", []), "")

    def test_local_route_is_not_gated(self):
        """Measured: gating two local copies made them slower, not fairer."""
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a"), os.path.join(d, "b")
            os.makedirs(a); os.makedirs(b)
            self.assertIsNone(fileops.route_gate(a, b))

    def test_copy_stream_accepts_no_gate(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "s"), os.path.join(d, "t")
            with open(src, "wb") as f:
                f.write(b"y" * 4096)
            self.assertTrue(fileops.copy_stream(src, dst, gate=None))
            self.assertEqual(os.path.getsize(dst), 4096)


class TestScanSharesTheRoute(unittest.TestCase):
    """The scan must take turns with a running copy, not queue behind it.

    Observed live: a ScanWorker parked in D state on the CIFS client's
    wait_for_response while a bulk copy kept the SMB session busy, so the
    second copy's "Preparing to copy" never advanced.
    """

    class Counting:
        def __init__(self):
            self.acquires = 0
            self.held = 0
            self.max_held = 0

        def acquire(self, timeout=None):
            self.acquires += 1
            self.held += 1
            self.max_held = max(self.max_held, self.held)
            return True

        def release(self):
            self.held -= 1

    def _tree(self, root, dirs=4, per_dir=5):
        src = os.path.join(root, "src")
        for i in range(dirs):
            d = os.path.join(src, f"d{i}")
            os.makedirs(d)
            for j in range(per_dir):
                open(os.path.join(d, f"f{j}.bin"), "w").close()
        return src

    def test_scan_takes_the_gate(self):
        with tempfile.TemporaryDirectory() as d:
            src = self._tree(d)
            dest = os.path.join(d, "dest"); os.makedirs(dest)
            g = self.Counting()
            plan = fileops.plan_transfer([src], dest, gate=g)
            self.assertEqual(plan.files, 20)
            self.assertGreater(g.acquires, 0, "scan never joined the route")
            self.assertEqual(g.held, 0)          # always released
            self.assertEqual(g.max_held, 1)      # never re-entered

    def test_scan_yields_between_directories(self):
        """Holding the route for the whole walk would just move the starvation."""
        with tempfile.TemporaryDirectory() as d:
            src = self._tree(d, dirs=6)
            dest = os.path.join(d, "dest"); os.makedirs(dest)
            g = self.Counting()
            fileops.plan_transfer([src], dest, gate=g)
            # one listing + one stat slice per directory, root included
            self.assertGreaterEqual(g.acquires, 6)

    def test_scan_runs_ungated_when_no_gate_is_given(self):
        with tempfile.TemporaryDirectory() as d:
            src = self._tree(d)
            dest = os.path.join(d, "dest"); os.makedirs(dest)
            self.assertEqual(fileops.plan_transfer([src], dest).files, 20)


class TestFairGate(unittest.TestCase):
    """A copy looping acquire/release must not be able to starve a waiter.

    This is the failure that left the second copy's scan on "0 items found":
    with a plain threading.Lock the copy re-acquired before the waiting scan
    was ever scheduled, and the scan sat in futex_do_wait indefinitely.
    """

    def test_waiter_gets_the_very_next_turn(self):
        import threading as _t
        gate = fileops.FairGate()
        spins = {"n": 0}
        stop = _t.Event()
        started = _t.Event()

        def barger():
            while not stop.is_set():
                gate.acquire()
                spins["n"] += 1
                started.set()
                time.sleep(0.001)             # the "chunk"
                gate.release()

        th = _t.Thread(target=barger)
        th.start()
        try:
            started.wait(5)
            at_request = spins["n"]
            self.assertTrue(gate.acquire(timeout=5), "waiter never got the gate")
            got_after = spins["n"]
            gate.release()
        finally:
            stop.set()
            th.join(5)
        # FIFO handoff: at most the in-flight turn may complete ahead of us
        self.assertLessEqual(got_after - at_request, 2,
                             f"starved for {got_after - at_request} turns")

    def test_fifo_order_is_preserved(self):
        import threading as _t
        gate = fileops.FairGate()
        order, queued = [], []
        gate.acquire()                        # hold it so everyone queues

        def waiter(tag):
            queued.append(tag)
            gate.acquire()
            order.append(tag)
            gate.release()

        threads = []
        for tag in "abc":
            t = _t.Thread(target=waiter, args=(tag,))
            threads.append(t)
            t.start()
            while tag not in queued:
                time.sleep(0.005)
            time.sleep(0.05)                  # let it reach the queue
        gate.release()
        for t in threads:
            t.join(5)
        self.assertEqual(order, ["a", "b", "c"])

    def test_timeout_returns_false_without_losing_the_lock(self):
        gate = fileops.FairGate()
        gate.acquire()
        self.assertFalse(gate.acquire(timeout=0.05))
        gate.release()
        self.assertTrue(gate.acquire(timeout=1))   # still usable afterwards
        gate.release()

    def test_uncontended_acquire_is_immediate(self):
        gate = fileops.FairGate()
        self.assertTrue(gate.acquire(timeout=0))
        gate.release()


class TestFstabNetworkShares(unittest.TestCase):
    """A share configured in fstab must be offered even when not mounted.

    x-systemd.automount keeps it out of /proc/mounts until something touches
    it, and unmounts it again after the idle timeout -- so listing only live
    mounts made a permanently-configured NAS appear and disappear, and while
    hidden there was no way to click it to bring it back.
    """

    FSTAB = """
# a comment
UUID=1810-D6CA /boot/efi vfat defaults 0 2
//192.168.1.243/D  /mnt/nas-d  cifs  credentials=/etc/samba/credentials/nas-243,uid=1000,_netdev,nofail,x-systemd.automount,x-systemd.idle-timeout=600  0  0
//fileserver/Public  /mnt/pub  smb3  guest  0  0
/dev/nvme0n1p4 /storage ntfs3 defaults 0 0
"""

    def test_finds_cifs_and_smb3_entries(self):
        from quickfiles import netmounts
        got = netmounts.parse_fstab(self.FSTAB)
        self.assertEqual([m.path for m in got], ["/mnt/nas-d", "/mnt/pub"])
        self.assertEqual(got[0].label, "D on 192.168.1.243")
        self.assertEqual(got[0].url, "smb://192.168.1.243/D")
        self.assertEqual(got[0].via, "fstab")

    def test_ignores_comments_and_non_smb_lines(self):
        from quickfiles import netmounts
        got = netmounts.parse_fstab(self.FSTAB)
        self.assertNotIn("/storage", [m.path for m in got])
        self.assertNotIn("/boot/efi", [m.path for m in got])

    def test_blank_and_malformed_lines_are_skipped(self):
        from quickfiles import netmounts
        self.assertEqual(netmounts.parse_fstab("\n\n   \n# only comments\n"), [])
        self.assertEqual(netmounts.parse_fstab("garbage cifs\n"), [])
        # an SMB line whose device is not //server/share is not usable
        self.assertEqual(netmounts.parse_fstab("notashare /mnt/x cifs rw 0 0\n"), [])

    def test_a_live_mount_wins_over_the_fstab_entry(self):
        """No duplicate row when the share is actually mounted."""
        from quickfiles import netmounts
        live = netmounts.parse_proc_mounts(
            "//192.168.1.243/D /mnt/nas-d cifs rw 0 0\n")
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0].via, "cifs")
        merged = {m.path: m for m in live}
        for m in netmounts.parse_fstab(self.FSTAB):
            merged.setdefault(m.path, m)
        self.assertEqual(merged["/mnt/nas-d"].via, "cifs")   # live one kept
        self.assertEqual(len(merged), 2)                     # plus /mnt/pub
