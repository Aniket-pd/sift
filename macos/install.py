"""Build and verify Sift Live before replacing the installed app."""

import argparse
import hashlib
import platform
import plistlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from codex_sift import __version__  # noqa: E402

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


def install(app, identity, build_only):
    app.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=app.parent, prefix=".sift-stage-") as d:
        temp = Path(d)
        signer, old = signing_plan(app, identity, temp)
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
                        "ModelPicker.swift",
                        "DraftPreview.swift",
                    )
                ),
                "-o",
                str(program),
            ],
            check=True,
        )
        subprocess.run([sys.executable, str(root / "build.py")], check=True)
        (resources / "codex-sift").write_bytes((root / "dist/codex-sift").read_bytes())
        (contents / "Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleIdentifier": bundle_id,
                    "CFBundlePackageType": "APPL",
                    "CFBundleExecutable": "SiftLive",
                    "CFBundleName": "Sift Live",
                    "CFBundleVersion": "5",
                    "CFBundleShortVersionString": __version__,
                    "LSUIElement": True,
                    "LSMinimumSystemVersion": "13.0",
                    "NSHighResolutionCapable": True,
                }
            )
        )
        if signer == "-":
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--start", action="store_true", help="Open Sift after installation"
    )
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument(
        "--identity", help="Local signing certificate SHA-1 fingerprint"
    )
    parser.add_argument(
        "--build-only", action="store_true", help="Check signing without installing"
    )
    args = parser.parse_args()
    if args.identity and not re.fullmatch("[A-Fa-f0-9]{40}", args.identity):
        parser.error("--identity requires a full certificate fingerprint")
    destination = Path.home() / "Applications/Sift Live.app"
    install(destination, args.identity, args.build_only)
    if args.start and not args.build_only:
        folder = args.project.resolve()
        checkout = next(
            (p for p in (folder, *folder.parents) if (p / ".git").exists()), folder
        )
        subprocess.run(
            ["open", "-g", str(destination), "--args", "--project", str(checkout)],
            check=True,
        )
