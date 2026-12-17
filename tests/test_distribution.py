import hashlib
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import build
from codex_sift.logs import LIMIT, capture
from codex_sift.store import Store
from macos import install as mac_install
from measure import samples


class PackageTests(unittest.TestCase):
    def test_bundle_in_an_empty_project(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / ".git").mkdir()
            cli = build.build(root / "tool")
            env = dict(os.environ, CODEX_HOME=d, XDG_STATE_HOME=str(root / "state"))

            def run(*args):
                return subprocess.check_output(
                    [sys.executable, str(cli), *args], env=env, cwd=d, text=True
                ).strip()

            self.assertIn("No readable", run("status"))
            self.assertIn("sample data", run("demo", "--hud", "try.html"))
            self.assertIn('id="ring"', (root / "try.html").read_text(encoding="utf-8"))
            draft = subprocess.check_output(
                [sys.executable, str(cli), "preview", "--json"],
                input="Add a PRIVATE_DRAFT widget",
                env=env,
                cwd=d,
                text=True,
            )
            self.assertIn('"basis": "unavailable"', draft)
            self.assertNotIn("PRIVATE_DRAFT", draft)
            self.assertIn(
                '"reason": "missing"',
                run("watch", "--project-root", d, "--once", "--json"),
            )
            run("handoff", "--goal", "Personal goal", "--next", "Keep it local")
            page = Path(run("report"))
            self.assertIn("Personal goal", page.read_text())
            run("handoff", "--clear")
            self.assertNotIn("Personal goal", page.read_text())
            with ZipFile(cli) as files:
                self.assertIn("codex_sift/report.html", files.namelist())
                self.assertNotIn("build.py", files.namelist())

    def test_build_does_not_replace_user_program(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "existing"
            target.write_text("previous")
            with self.assertRaises(ValueError):
                build.build(target)
            self.assertEqual(target.read_text(), "previous")

    def test_sample_diagnostics(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(base=Path(d))
            for name, data, expected in samples():
                with self.subTest(name=name):
                    stream = BytesIO()
                    capture(store, [], LIMIT, stdin=BytesIO(data), stdout=stream)
                    self.assertIn(expected, stream.getvalue())
                    self.assertLessEqual(len(stream.getvalue()), min(LIMIT, len(data)))


class ReleaseChecks(unittest.TestCase):
    def test_build_includes_license_demo_and_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = build.build(Path(tmp) / "sift-cli")
            with ZipFile(app) as archive:
                names = set(archive.namelist())
                self.assertTrue(
                    {
                        "codex_sift/demo.py",
                        "codex_sift/hud_demo.html",
                        "codex_sift/report.html",
                        "codex_sift/panel.html",
                        "LICENSE",
                    }
                    <= names
                )
                self.assertEqual(
                    archive.read("LICENSE"), (build.ROOT / "LICENSE").read_bytes()
                )
            first = app.read_bytes()
            self.assertEqual(build.build(app).read_bytes(), first)

    def test_source_allowlist_is_complete(self):
        allowed = set(build.SOURCES)
        self.assertEqual(len(allowed), len(build.SOURCES))
        for name in ("LICENSE", "build.py", "pyproject.toml", "README.md"):
            self.assertIn(name, allowed)
        for folder, ext in (
            ("tests", "py"),
            ("codex_sift", "py"),
            ("codex_sift", "html"),
            ("macos", "swift"),
            ("macos/tools", "swift"),
        ):
            for path in (build.ROOT / folder).glob("*." + ext):
                self.assertIn(path.relative_to(build.ROOT).as_posix(), allowed)
        for name in allowed:
            self.assertTrue((build.ROOT / name).is_file(), name)


class MacPackagingTests(unittest.TestCase):
    """Verify staging on any runner without launching Swift, codesign or an app."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.events = []
        self.images = {
            f"{state}-{view}.png"
            for state in ("normal", "expanded", "draft", "warning")
            for view in ("panel", "ring")
        } | {"extra-ring.png"}

    def simulate(self, argv, *, check, **kwargs):
        self.assertTrue(check)
        if argv[0] == "swiftc":
            self.events.append("compile")
            self.assertIn(str(build.ROOT / "macos/HUDViews.swift"), argv)
            Path(argv[-1]).write_bytes(b"test app")
        elif argv[0] == "swift":
            self.assertIn(str(build.ROOT / "macos/tools/MakeIcon.swift"), argv)
            self.assertTrue(Path(argv[-1]).is_dir())
        elif argv[0] == "iconutil":
            Path(argv[argv.index("-o") + 1]).write_bytes(b"icns")
        elif argv[0] == "codesign":
            if "--sign" in argv:
                self.assertEqual(argv[argv.index("--sign") + 1], "-")
                self.events.append("sign")
            else:
                self.assertIn("--verify", argv)
                self.assertIn("--strict", argv)
                self.events.append("verify")
        else:
            self.events.append("check")
            self.assertEqual(argv[1:], ["--self-check"])
            program = Path(argv[0])
            self.stage = program.parents[3]
            contents = program.parents[1]
            info = plistlib.loads((contents / "Info.plist").read_bytes())
            self.assertNotEqual(info["CFBundleIdentifier"], mac_install.bundle_id)
            with ZipFile(contents / "Resources/codex-sift") as archive:
                self.assertIn("codex_sift/cli.py", archive.namelist())
            env = kwargs["env"]
            self.assertEqual(kwargs["cwd"], Path(env["HOME"]))
            for key in ("HOME", "CFFIXED_USER_HOME", "CODEX_HOME", "XDG_STATE_HOME"):
                self.assertIn(self.stage, Path(env[key]).parents)
            if "SIFT_TEST_RENDER" in env:
                render = Path(env["SIFT_TEST_RENDER"])
                self.assertIn(self.stage, render.parents)
                for name in self.images:
                    (render / name).write_bytes(b"\x89PNG\r\n\x1a\nsynthetic")

    def test_isolated_self_check_and_optional_snapshots(self):
        existing = self.base / "Applications/Sift Live.app"
        existing.mkdir(parents=True)
        marker = existing / "marker"
        marker.write_text("untouched")
        inherited = self.base / "unrelated"
        for render in (False, True):
            output = self.base / "new snapshots"
            args = ["--self-check"]
            if render:
                args.extend(["--snapshots", str(output)])
            self.events.clear()
            with (
                self.subTest(render=render),
                patch.object(Path, "home", return_value=self.base),
                patch.dict(os.environ, SIFT_TEST_RENDER=str(inherited)),
                patch.object(mac_install.subprocess, "run", side_effect=self.simulate),
                redirect_stdout(StringIO()) as stdout,
            ):
                mac_install.main(args)
                self.assertEqual(self.events, ["compile", "sign", "verify", "check"])
                self.assertFalse(self.stage.exists())
                self.assertEqual(marker.read_text(), "untouched")
                self.assertFalse(inherited.exists())
                self.assertEqual(output.exists(), render)
                if render:
                    self.assertEqual({p.name for p in output.iterdir()}, self.images)
                    self.assertIn("extra-ring.png", stdout.getvalue())

    def test_incomplete_render_never_publishes_a_partial_set(self):
        output = self.base / "snapshots"
        self.images.remove("normal-ring.png")
        with (
            patch.object(mac_install.subprocess, "run", side_effect=self.simulate),
            self.assertRaisesRegex(SystemExit, "normal-ring.png"),
        ):
            mac_install.main(["--self-check", "--snapshots", str(output)])
        self.assertFalse(output.exists())
        self.assertFalse(self.stage.exists())

    def test_stage_exports_separate_bundle_with_runnable_cli(self):
        app = self.base / "preview" / "Sift Preview.app"
        with (
            patch.object(Path, "home", return_value=self.base),
            patch.object(mac_install.subprocess, "run", side_effect=self.simulate),
            redirect_stdout(StringIO()),
        ):
            mac_install.main(["--stage", str(app)])
        self.assertEqual(self.events, ["compile", "sign", "verify"])
        self.assertFalse((self.base / "Applications").exists())
        self.assertFalse((self.base / ".local").exists())
        contents = app / "Contents"
        info = plistlib.loads((contents / "Info.plist").read_bytes())
        self.assertNotEqual(info["CFBundleIdentifier"], mac_install.bundle_id)
        self.assertEqual(info["CFBundleVersion"], "6")
        self.assertEqual(
            (contents / "Resources" / info["CFBundleIconFile"]).read_bytes(), b"icns"
        )
        self.assertEqual(info["CFBundleShortVersionString"], mac_install.__version__)
        # Match the Swift client's isolated interpreter invocation.
        result = subprocess.check_output(
            [
                sys.executable,
                "-I",
                str(contents / "Resources/codex-sift"),
                "preview",
                "--json",
            ],
            input="Fix a typo in the README",
            text=True,
            env=dict(
                os.environ,
                CODEX_HOME=str(self.base / "codex"),
                XDG_STATE_HOME=str(self.base / "state"),
            ),
            cwd=self.base,
        )
        self.assertEqual(json.loads(result)["task"], "docs")

    def test_build_only_preserves_legacy_signing_requirement(self):
        app = self.base / "Applications/Sift Live.app"
        contents = app / "Contents"
        contents.mkdir(parents=True)
        legacy = plistlib.dumps(
            {
                "CFBundleIdentifier": mac_install.bundle_id,
                "CFBundleVersion": "5",
                "CFBundleShortVersionString": "0.8.0",
            }
        )
        (contents / "Info.plist").write_bytes(legacy)
        requirement = f'identifier "{mac_install.bundle_id}" and anchor apple generic'
        certificate = b"fake signing certificate"
        fingerprint = hashlib.sha1(certificate).hexdigest().upper()

        def run(argv, **kwargs):
            self.assertNotIn("--install", argv)
            if argv[0] == "swiftc":
                Path(argv[-1]).touch()
            elif argv[0] in ("swift", "iconutil"):
                pass
            elif argv[0] == sys.executable:
                cli = self.base / "dist/codex-sift"
                cli.parent.mkdir()
                cli.write_bytes(b"test zipapp")
            elif "-r-" in argv:
                return subprocess.CompletedProcess(
                    argv, 0, "", f"designated => {requirement}"
                )
            elif argv[2].startswith("--extract-certificates="):
                Path(argv[2].partition("=")[2] + "0").write_bytes(certificate)
            elif "--sign" in argv:
                self.assertEqual(argv[argv.index("--sign") + 1], fingerprint)
                self.events.append("reuse certificate")
            elif "-R" in argv:
                self.assertEqual(argv[argv.index("-R") + 1], "=" + requirement)
                self.events.append("verify previous requirement")
            else:
                self.assertEqual(argv, ["codesign", "--verify", "--strict", str(app)])

        with (
            patch.object(mac_install, "root", self.base),
            patch.object(mac_install.subprocess, "run", side_effect=run),
            redirect_stdout(StringIO()),
        ):
            mac_install.install(app, None, True)
        self.assertEqual(
            self.events, ["reuse certificate", "verify previous requirement"]
        )
        self.assertEqual((contents / "Info.plist").read_bytes(), legacy)

    def test_unsafe_or_ambiguous_flags_fail_before_building(self):
        existing = self.base / "normal-ring.png"
        existing.write_bytes(b"existing")
        used = self.base / "Existing.app"
        used.mkdir()
        free = self.base / "Preview.app"
        for args in (
            ["--snapshots", str(self.base / "new")],
            ["--self-check", "--snapshots", str(self.base)],
            ["--self-check", "--start"],
            ["--self-check", "--build-only"],
            ["--self-check", "--identity", "a" * 40],
            ["--self-check", "--project", str(self.base)],
            ["--stage", str(used)],
            ["--stage", str(used / "Contents/Preview.app")],
            ["--stage", str(self.base / "Applications/Sift Live.app")],
            ["--stage", str(self.base / "no-suffix")],
            ["--stage", str(free), "--identity", "a" * 40],
            ["--stage", str(free), "--start"],
            ["--stage", str(free), "--build-only"],
            ["--stage", str(free), "--self-check"],
        ):
            with (
                self.subTest(args=args),
                patch.object(Path, "home", return_value=self.base),
                patch.object(mac_install, "install") as install,
                patch.object(mac_install.subprocess, "run") as run,
                redirect_stderr(StringIO()),
                self.assertRaises(SystemExit),
            ):
                mac_install.main(args)
            install.assert_not_called()
            run.assert_not_called()
        self.assertEqual(existing.read_bytes(), b"existing")
