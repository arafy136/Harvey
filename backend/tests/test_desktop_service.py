import os
import tempfile
import unittest
from pathlib import Path

from app.db import database
from app.db.schema import initialize_database
from app.services import desktop_service as desk
from app.services.agent_tools import ToolError, run_tool


class DesktopServiceTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1]
        self.temp = tempfile.TemporaryDirectory(dir=base)
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        self.root = Path(self.temp.name) / "Clients"
        (self.root / "Acme").mkdir(parents=True)
        (self.root / "Acme" / "brief.txt").write_text("Logo redesign for Acme Bakery", encoding="utf-8")
        (self.root / ".env").write_text("SECRET=1", encoding="utf-8")
        (self.root / "passwords.txt").write_text("nope", encoding="utf-8")
        self.outside = Path(self.temp.name) / "Outside"
        self.outside.mkdir()
        (self.outside / "private.txt").write_text("not for Harvey", encoding="utf-8")
        self.folder = desk.add_folder(str(self.root), "Clients", "read_write")["id"]

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def test_list_read_write_and_restore(self):
        listing = desk.list_dir(self.folder, "")
        names = {e["name"] for e in listing["entries"]}
        self.assertEqual(names, {"Acme"})  # .env and passwords.txt are invisible
        self.assertIn("Acme Bakery", desk.read_file(self.folder, "Acme/brief.txt")["content"])
        desk.write_file(self.folder, "Acme/brief.txt", "New brief", "overwrite")
        self.assertEqual((self.root / "Acme" / "brief.txt").read_text(encoding="utf-8"), "New brief")
        versions = desk.list_versions(self.folder, "Acme/brief.txt")
        self.assertEqual(len(versions), 1)
        desk.restore_version(versions[0]["id"])
        self.assertIn("Acme Bakery", (self.root / "Acme" / "brief.txt").read_text(encoding="utf-8"))
        desk.write_file(self.folder, "Acme/notes.md", "# Notes\n")
        with self.assertRaises(desk.DesktopError):
            desk.write_file(self.folder, "Acme/notes.md", "again")  # create refuses to overwrite
        desk.make_folder(self.folder, "Reports")
        self.assertTrue((self.root / "Reports").is_dir())
        self.assertEqual(desk.find_files(self.folder, "brief")["matches"][0]["path"], "Acme/brief.txt")

    def test_paths_cannot_escape_or_reach_private_files(self):
        for bad in ("../Outside/private.txt", "..\\Outside\\private.txt", str(self.outside / "private.txt"),
                    "C:/Windows/win.ini", ".env", "passwords.txt", "Acme/../../Outside/private.txt"):
            with self.subTest(bad=bad), self.assertRaises(desk.DesktopError):
                desk.read_file(self.folder, bad)

    def test_junctions_inside_a_folder_are_refused(self):
        if os.name != "nt":
            self.skipTest("Windows junctions only")
        import _winapi
        _winapi.CreateJunction(str(self.outside), str(self.root / "link"))
        self.assertNotIn("link", {e["name"] for e in desk.list_dir(self.folder, "")["entries"]})
        with self.assertRaises(desk.DesktopError):
            desk.read_file(self.folder, "link/private.txt")
        with self.assertRaises(desk.DesktopError):
            desk.write_file(self.folder, "link/new.txt", "x")
        self.assertFalse((self.outside / "new.txt").exists())

    def test_programs_scripts_and_read_only_folders_are_refused(self):
        for name in ("run.bat", "tool.exe", "script.ps1", "page.html", "x.lnk"):
            with self.subTest(name=name), self.assertRaises(desk.DesktopError):
                desk.write_file(self.folder, name, "echo hi")
        for name in ("CON.txt", "bad:name.txt", "trailing.txt."):
            with self.subTest(name=name), self.assertRaises(desk.DesktopError):
                desk.write_file(self.folder, name, "x")
        desk.update_folder(self.folder, access="read")
        with self.assertRaises(desk.DesktopError):
            desk.write_file(self.folder, "Acme/new.txt", "x")
        desk.update_folder(self.folder, enabled=False)
        with self.assertRaises(desk.DesktopError):
            desk.list_dir(self.folder, "")
        (self.root / "Acme" / "setup.exe").write_bytes(b"MZ")
        desk.update_folder(self.folder, enabled=True)
        with self.assertRaises(desk.DesktopError):
            desk.open_file(self.folder, "Acme/setup.exe")

    def test_risky_roots_and_apps_are_refused(self):
        for bad in (Path(self.root.anchor), Path.home(), Path(os.environ.get("SystemRoot", r"C:\Windows")),
                    self.root / "Acme", "relative/path"):
            with self.subTest(bad=str(bad)), self.assertRaises(desk.DesktopError):
                desk.add_folder(str(bad))
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        for program in ("cmd.exe", "WindowsPowerShell/v1.0/powershell.exe"):
            if (system / program).exists():
                with self.subTest(program=program), self.assertRaises(desk.DesktopError):
                    desk.add_app(str(system / program))
        with self.assertRaises(desk.DesktopError):
            desk.launch_app("not-on-the-list")

    def test_agent_tools_use_folder_names_and_are_audited(self):
        result = run_tool("read_file", {"folder": "clients", "path": "Acme/brief.txt"}, {"agent_id": 7})
        self.assertIn("Acme Bakery", result["content"])
        with self.assertRaises(ToolError):
            run_tool("read_file", {"folder": "Clients", "path": "../Outside/private.txt"}, {"agent_id": 7})
        with self.assertRaises(ToolError):
            run_tool("list_folder", {"folder": "Somewhere else"}, {"agent_id": 7})
        actions = desk.list_desktop_actions()
        self.assertEqual(actions[0]["status"], "refused")
        self.assertTrue(any(a["actor_type"] == "agent" and a["actor_id"] == 7 and a["status"] == "completed"
                            for a in actions))
        connection = database.get_connection()
        try:
            with self.assertRaises(Exception):
                connection.execute("DELETE FROM desktop_actions")
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
