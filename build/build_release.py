"""Build a release: compiled exe (Nuitka -> C, no .py source shipped) zipped to the Desktop.

    py build/build_release.py

Ships only the app, the UI and the game trainers: never tools/ (key generator) or dev files.
"""
import os, re, shutil, subprocess, sys, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
B = os.path.join(ROOT, "build")
STAGE, DIST = os.path.join(B, "stage"), os.path.join(B, "dist")
VERSION = re.search(r'VERSION = "([\d.]+)"', open(os.path.join(ROOT, "strikemod", "app.py")).read()).group(1)
DEV_ONLY_TRAINERS = {"practice-target.json"}  # needs tools/practice_game.py

def stage():
    shutil.rmtree(STAGE, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "ui"), os.path.join(STAGE, "ui"),
                    ignore=shutil.ignore_patterns("practice-target"))
    os.makedirs(os.path.join(STAGE, "trainers"))
    for f in os.listdir(os.path.join(ROOT, "trainers")):
        if f.endswith(".json") and f not in DEV_ONLY_TRAINERS:
            shutil.copy(os.path.join(ROOT, "trainers", f), os.path.join(STAGE, "trainers"))

def build():
    subprocess.check_call([sys.executable, os.path.join(B, "make_icon.py")])
    v4 = ".".join((VERSION.split(".") + ["0"] * 4)[:4])
    cmd = [sys.executable, "-m", "nuitka", os.path.join(B, "StrikeMod.py"),
           "--standalone", "--assume-yes-for-downloads", "--remove-output",
           f"--output-dir={DIST}", "--output-filename=StrikeMod.exe",
           "--windows-console-mode=disable", f"--windows-icon-from-ico={os.path.join(B, 'strikemod.ico')}",
           "--company-name=StrikeMod", "--product-name=StrikeMod", "--file-description=StrikeMod",
           f"--file-version={v4}", f"--product-version={v4}", "--copyright=Copyright (c) 2026 StrikeMod",
           "--include-package=strikemod",
           "--include-package-data=webview", "--include-package-data=pythonnet",
           "--include-package-data=clr_loader",
           f"--include-data-dir={os.path.join(STAGE, 'ui')}=ui",
           f"--include-data-dir={os.path.join(STAGE, 'trainers')}=trainers",
           "--nofollow-import-to=tkinter,unittest,pydoc,test"]
    subprocess.check_call(cmd, cwd=ROOT, env={**os.environ, "PYTHONPATH": ROOT})

def package():
    src = os.path.join(DIST, "StrikeMod.dist")
    leaks = [f for d, _, fs in os.walk(src) for f in fs
             if f.endswith((".py", ".pyc")) and "strikemod" in os.path.join(d, f).lower()]
    assert not leaks, f"source leaked into the build: {leaks}"
    desk = os.path.join(os.path.expanduser("~"), "Desktop")
    out = os.path.join(desk, f"StrikeMod-{VERSION}-win64.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for d, _, fs in os.walk(src):
            for f in fs:
                p = os.path.join(d, f)
                z.write(p, os.path.join("StrikeMod", os.path.relpath(p, src)))
        z.writestr("StrikeMod/README.txt", README.format(v=VERSION))
    print("wrote", out, f"{os.path.getsize(out) / 1e6:.1f} MB")

README = """StrikeMod {v}

1. Unzip this whole folder anywhere (don't run it from inside the zip).
2. Run StrikeMod.exe.
3. Start a game, then pick it under Games, or use the Scanner for any other game.

If Windows shows "Windows protected your PC": click "More info", then "Run anyway".
Some games need StrikeMod to run as administrator (there's a button for it in the app).
Needs Windows 10/11 64-bit with the Microsoft Edge WebView2 Runtime (already on most PCs).
Single-player games only.
"""

if __name__ == "__main__":
    stage(); build(); package()
