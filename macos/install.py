"""Build Sift Live, or run an isolated HUD check with synthetic data."""

import argparse
import hashlib
import os
import platform
import plistlib
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from build import build
from codex_sift import __version__

bundle_id = "local.codexsift.SiftLive"


def requirement(app):
    result = subprocess.run(
        ["codesign", "-d", "-r-", str(app)], check=True, capture_output=True, text=True
    )
    for line in (result.stdout + result.stderr).splitlines():
        line = line.removeprefix("# ")
        if line.startswith("designated => "):
            return line.split(" => ", 1)[1]
    sys.exit("Unable to verify the installed app's signing requirement.")


def signing_plan(app, identity, temp):
    if not app.exists() and not app.is_symlink():
        return identity or "-", None
    info = app / "Contents/Info.plist"
    if (
        app.is_symlink()
        or not info.is_file()
        or plistlib.loads(info.read_bytes()).get("CFBundleIdentifier") != bundle_id
    ):
        sys.exit("Destination belongs to another app")
    subprocess.run(["codesign", "--verify", "--strict", str(app)], check=True)
    old = requirement(app)
    if old.startswith("cdhash "):
        return identity or "-", None
    # Never silently downgrade a certificate-signed install to ad hoc signing.
    if identity is None:
        prefix = temp / "cert"
        subprocess.run(
            ["codesign", "-d", f"--extract-certificates={prefix}", str(app)],
            check=True,
        )
        leaf = temp / "cert0"
        if not leaf.exists():
            sys.exit("No signing certificate found. Specify --identity.")
        identity = hashlib.sha1(leaf.read_bytes()).hexdigest().upper()
    return identity, old


def run_self_check(program, temp, snapshots):
    # Launch by path so Launch Services cannot reuse a running Sift instance.
    # Only the synthetic HUD check is allowed to request a render destination.
    home = temp / "home"
    home.mkdir()
    env = {
        "PATH": os.defpath,
        "HOME": str(home),
        "CFFIXED_USER_HOME": str(home),
        "CODEX_HOME": str(home / ".codex"),
        "XDG_STATE_HOME": str(home / ".local/state"),
        "TMPDIR": str(temp),
    }
    if snapshots is not None:
        render = temp / "renders"
        render.mkdir()
        env["SIFT_TEST_RENDER"] = str(render)
    subprocess.run(
        [str(program), "--self-check"], check=True, cwd=home, env=env, timeout=90
    )
    if snapshots is None:
        return
    images = sorted(render.glob("*.png"))
    expected = {
        f"{state}-{view}.png"
        for state in ("normal", "draft", "expanded", "warning")
        for view in ("panel", "ring")
    }
    missing = expected.difference(image.name for image in images)
    if missing:
        sys.exit("Missing HUD snapshots: " + ", ".join(sorted(missing)))
    for image in images:
        if image.is_symlink() or not image.is_file():
            sys.exit(f"Unexpected snapshot path: {image.name}")
        with image.open("rb") as source:
            if source.read(8) != b"\x89PNG\r\n\x1a\n":
                sys.exit(f"Invalid HUD snapshot: {image.name}")
    # Swift renders inside private staging. Never let it replace a user file.
    snapshots.mkdir(parents=True, exist_ok=True)
    for image in images:
        target = snapshots / image.name
        with target.open("xb") as output:
            output.write(image.read_bytes())
        print(target)


def install(
    app, identity, build_only, *, self_check=False, snapshots=None, stage_only=False
):
    isolated = self_check or stage_only
    parent = None if self_check else app.parent
    if parent is not None:
        parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".sift-stage-") as d:
        temp = Path(d)
        if isolated:
            signer, old = "-", None
            identifier = f"{bundle_id}.preview-{uuid.uuid4().hex}"
            staged = temp / (
                "Sift Live Check.app" if self_check else "Sift Live Preview.app"
            )
        else:
            signer, old = signing_plan(app, identity, temp)
            identifier = bundle_id
            staged = temp / app.name
        contents = staged / "Contents"
        program = contents / "MacOS/SiftLive"
        resources = contents / "Resources"
        program.parent.mkdir(parents=True)
        resources.mkdir()
        subprocess.run(
            [
                "swiftc",
                "-target",
                f"{platform.machine()}-apple-macosx13.0",
                "-parse-as-library",
                *(
                    str(root / "macos" / f)
                    for f in (
                        "SiftLive.swift",
                        "ComposerHUD.swift",
                        "HUDViews.swift",
                        "ModelPicker.swift",
                        "DraftPreview.swift",
                    )
                ),
                "-o",
                str(program),
            ],
            check=True,
        )
        iconset = temp / "Sift.iconset"
        iconset.mkdir()
        subprocess.run(
            ["swift", str(root / "macos/tools/MakeIcon.swift"), str(iconset)],
            check=True,
        )
        subprocess.run(
            [
                "iconutil",
                "-c",
                "icns",
                "-o",
                str(resources / "Sift.icns"),
                str(iconset),
            ],
            check=True,
        )
        if isolated:
            cli = build(temp / "codex-sift")
        else:
            subprocess.run([sys.executable, str(root / "build.py")], check=True)
            cli = root / "dist/codex-sift"
        (resources / "codex-sift").write_bytes(cli.read_bytes())
        (contents / "Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleIdentifier": identifier,
                    "CFBundlePackageType": "APPL",
                    "CFBundleExecutable": "SiftLive",
                    "CFBundleName": staged.stem,
                    "CFBundleIconFile": "Sift.icns",
                    "CFBundleVersion": "6",
                    "CFBundleShortVersionString": __version__,
                    "LSUIElement": True,
                    "LSMinimumSystemVersion": "13.0",
                    "NSHighResolutionCapable": True,
                }
            )
        )
        if signer == "-" and not isolated:
            print(
                "Ad hoc signing may require renewed Accessibility approval after updates.",
                file=sys.stderr,
            )
        subprocess.run(
            ["codesign", "--force", "--sign", signer, "--timestamp=none", str(staged)],
            check=True,
        )
        verify = ["codesign", "--verify", "--strict"]
        if old:
            verify += ["-R", "=" + old]
        subprocess.run([*verify, str(staged)], check=True)
        if signer != "-" and requirement(staged).startswith("cdhash "):
            sys.exit("Expected certificate signing.")
        if self_check:
            run_self_check(program, temp, snapshots)
            return
        if stage_only:
            # Reserve a brand new destination after verification. On macOS
            # rename can replace our empty directory, never a nonempty bundle.
            app.mkdir()
            staged.rename(app)
            print(app)
            return
        if build_only:
            print("Verified staged build. Installed app unchanged.")
            return
        subprocess.run(
            [sys.executable, str(root / "build.py"), "--install"], check=True
        )
        backup = temp / "previous.app"
        if app.exists():
            app.rename(backup)
        try:
            staged.rename(app)
        except BaseException:
            if backup.exists():
                backup.rename(app)
            raise
    print(app)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Example: python3 macos/install.py --self-check --snapshots ./hud-preview",
    )
    parser.add_argument(
        "--start", action="store_true", help="Open Sift after installation"
    )
    parser.add_argument("--project", type=Path)
    parser.add_argument(
        "--identity", help="Local signing certificate SHA-1 fingerprint"
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--build-only", action="store_true", help="Check signing without installing"
    )
    modes.add_argument(
        "--self-check",
        action="store_true",
        help="Build and run a temporary ad hoc signed app. No install or Accessibility access.",
    )
    modes.add_argument(
        "--stage",
        type=Path,
        metavar="NEW.app",
        help="Save a separate ad hoc signed preview with its own bundle ID. No launch, install or CLI changes.",
    )
    parser.add_argument(
        "--snapshots",
        type=Path,
        metavar="DIR",
        help="Save synthetic HUD panel and ring PNGs in a new or empty folder during --self-check.",
    )
    args = parser.parse_args(argv)
    if (args.self_check or args.stage is not None) and (
        args.start or args.identity is not None or args.project is not None
    ):
        parser.error(
            "--self-check and --stage cannot be combined with --start, --identity or --project"
        )
    if args.snapshots is not None:
        if not args.self_check:
            parser.error("--snapshots requires --self-check")
        folder = args.snapshots
        if folder.is_symlink() or (
            folder.exists() and (not folder.is_dir() or any(folder.iterdir()))
        ):
            parser.error(
                "--snapshots needs a new or empty directory, not a symbolic link"
            )
    if args.identity and not re.fullmatch("[A-Fa-f0-9]{40}", args.identity):
        parser.error("--identity requires a full certificate fingerprint")
    destination = Path.home() / "Applications/Sift Live.app"
    if args.stage is not None:
        requested = args.stage.expanduser()
        if (
            requested.suffix.lower() != ".app"
            or requested.is_symlink()
            or requested.exists()
        ):
            parser.error("--stage requires a new, unused .app path")
        preview = requested.resolve()
        if str(preview).casefold() == str(destination.resolve()).casefold() or any(
            parent.suffix.lower() == ".app" for parent in preview.parents
        ):
            parser.error("--stage requires a separate path outside any installed app")
        destination = preview
    install(
        destination,
        args.identity,
        args.build_only,
        self_check=args.self_check,
        snapshots=args.snapshots,
        stage_only=args.stage is not None,
    )
    if args.start and not args.build_only:
        folder = (args.project or Path.cwd()).resolve()
        checkout = next(
            (p for p in (folder, *folder.parents) if (p / ".git").exists()), folder
        )
        subprocess.run(
            ["open", "-g", str(destination), "--args", "--project", str(checkout)],
            check=True,
        )


if __name__ == "__main__":
    main()
