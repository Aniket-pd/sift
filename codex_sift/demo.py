"""Walk through a real preview and lookup using an isolated, generated log."""

from importlib.resources import files
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from .logs import LIMIT, capture, show
from .project import executable
from .store import Store


def hud_demo(filename):
    """Render the real panel with synthetic input, without the live connection."""
    target = Path(filename).expanduser()
    if target.suffix.lower() != ".html":
        raise ValueError("Choose a new .html file, for example sift-hud.html")
    package = files("codex_sift")
    panel = package.joinpath("panel.html").read_text(encoding="utf-8")
    page = package.joinpath("hud_demo.html").read_text(encoding="utf-8")
    for slot, start, end in (
        ("/* PANEL_CSS */", "<style>", "</style>"),
        ("<!-- PANEL -->", "<main>", "</main>"),
        ("/* PANEL_RENDER */", "<script>", "// Live connection"),
    ):
        _, found, after = panel.partition(start)
        body, stop, _ = after.partition(end)
        if not found or not stop or page.count(slot) != 1:
            raise ValueError(
                "Cannot assemble the HUD preview. Check the Sift installation."
            )
        page = page.replace(slot, body.strip())
    try:
        with target.open("x", encoding="utf-8", newline="\n") as output:
            output.write(page)
    except FileExistsError:
        raise ValueError(f"{target} already exists. Choose a new .html file.") from None
    print(f"Open {target} in a browser. The demo uses sample data and works offline.")


def demo():
    lines = [f"tests/test_cart.py::test_item_{i:03d} PASSED" for i in range(180)]
    lines += [
        "tests/test_cart.py:28: AssertionError: expected $90, got $100",
        "------- Captured stdout call -------",
        "pricing cart #42",
        "coupon SAVE10 expired yesterday",
        "checkout complete",
        "===== short test summary info =====",
        "FAILED tests/test_cart.py::test_discount",
        "1 failed, 180 passed in 0.47s",
    ]
    raw = ("\n".join(lines) + "\n").encode()
    cmd = executable()
    with TemporaryDirectory(prefix="sift-demo-") as root:
        store = Store(exact_root=root, base=root)
        output = BytesIO()
        capture(store, [], LIMIT, stdin=BytesIO(raw), stdout=output)
        preview = output.getvalue()
        key = next(store.rows())["id"]
        print("Sift demo · synthetic test log · temporary ID")
        print(
            f"\n1. Filter a {len(raw):,}-byte log to a {len(preview):,}-byte preview.\n"
        )
        print(preview.decode(), end="")
        print("\n2. Why was the discount missing? Search the saved log.\n")
        print(f"$ {cmd} show {key} --find coupon")
        show(store, key, None, "coupon", False, LIMIT)
    print("\nDemo log and ID removed. Try a noninteractive test in your project.\n")
    print(f"  {cmd} run -- python3 -m unittest -v")
    print("  For shortened output, use the new ID in the same checkout.")
