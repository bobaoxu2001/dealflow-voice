"""Offline frame export from real Engine responses and the browser view.

Needs a local chrome-headless-shell renderer and ffmpeg. No mic, audio, remote
browser, credentials, or live Twilio number. The edit is a captioned walkthrough.
"""

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voice import semantic  # noqa: E402
from voice.engine import Engine  # noqa: E402

OUT = ROOT / "output"
PUBLIC = ROOT / "public"
SCENES = [
    (
        "",
        4,
        "01   /   BRIEF",
        "Five minutes between meetings. Which deal needs a call first?",
    ),
    (
        "Which deal is slipping?",
        6,
        "02   /   PRIORITIZE",
        "Atlas leads the risk queue. A $180,000 deal is waiting on legal.",
    ),
    (
        "Show me the evidence",
        8,
        "03   /   TRACE",
        "Three records explain all 82 points. Each signal has a source.",
    ),
    (
        "What if legal clears?",
        7,
        "04   /   SIMULATE",
        "Atlas falls to 52. Beacon now comes first at 54. No CRM write.",
    ),
    (
        "Put Atlas on hold",
        5,
        "05   /   READ BACK",
        "The agent reads back the proposed stage. It has not been saved.",
    ),
    (
        "Actually, set the next step to call legal on Friday",
        7,
        "06   /   CORRECT",
        "A correction replaces the draft. Only the follow-up is pending.",
    ),
    (
        "Confirm Atlas",
        6,
        "07   /   COMMIT",
        "One field changed. The stage is still Negotiation.",
    ),
    (
        "Read back my next step",
        5,
        "08   /   VERIFY",
        "Ask again to check the saved next step. No screen required.",
    ),
    (
        "Undo that",
        6,
        "09   /   UNDO",
        "Undo also requires confirmation. A casual yes cannot change the deal.",
    ),
    (
        "Confirm Atlas",
        5,
        "10   /   RESTORE",
        "The original follow-up is back. The activity log keeps both changes.",
    ),
]
STYLES = """
.frame{max-width:1290px}nav{height:60px}.heading{margin:18px auto 16px}h1{font-size:36px}
.heading p{margin-top:3px}.workspace{gap:24px}.assistant,.record{min-height:522px}
#wave{max-height:160px}.conversation{min-height:122px}#reply{font-size:24px}
#ideas{margin:16px 0}.welcome #reply{font-size:37px}.profile{padding:26px}
footer.row{display:none}.nav-items>*{display:none}.nav-items:after{content:"BROWSER DEMO     /     SAMPLE CRM";font:13px Menlo,monospace;letter-spacing:1.7px;color:#5d6c61}
aside{position:fixed;left:0;bottom:0;right:0;display:flex;align-items:center;background:#16251f;color:white;gap:38px;font-size:25px;letter-spacing:-.4px;height:94px;justify-content:center}
aside b{color:#d0fc82;font:15px Menlo,monospace;letter-spacing:1.6px;white-space:pre}
"""


def export(shell, folder, stem, markup, width=1440, height=810, scale=1.33333334):
    file = folder / (stem + ".html")
    file.write_text(markup)
    subprocess.run(
        [
            shell,
            "--headless",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--force-device-scale-factor=" + str(scale),
            "--window-size=" + str(width) + "," + str(height),
            "--screenshot=" + str(OUT / (stem + ".png")),
            file.as_uri(),
        ],
        check=True,
        capture_output=True,
        timeout=25,
    )


def main():
    shell = os.environ.get("CHROME_HEADLESS_SHELL") or shutil.which(
        "chrome-headless-shell"
    )
    if not shell:
        raise SystemExit(
            "Set CHROME_HEADLESS_SHELL to your local headless renderer path."
        )
    OUT.mkdir(exist_ok=True)
    semantic.load()
    db = Engine(":memory:")
    page = (PUBLIC / "index.html").read_text()
    css = (PUBLIC / "style.css").read_text()
    js = (PUBLIC / "app.js").read_text()
    js = js[: js.rindex("wave(0);")].replace(
        "if(!reduced.matches)requestAnimationFrame(wave);", ""
    )
    logo = (
        "data:image/svg+xml;base64,"
        + base64.b64encode((PUBLIC / "mark.svg").read_bytes()).decode()
    )
    page = (
        page.replace("/mark.svg", logo)
        .replace(
            '<link rel="stylesheet" href="/style.css">', "<style>" + css + "</style>"
        )
        .replace('<script src="/app.js" defer></script>', "")
    )
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        ff = []
        for i, (question, secs, label, caption) in enumerate(SCENES):
            state = db.turn("movie", question) if question else db.start("movie")
            print(i, state["intent"], state["reply"], flush=True)
            if i == 3:
                assert state["scenario"]["score"] == 52
            if i == 6:
                assert (
                    state["deals"][0]["next_step"] == "Call legal on Friday"
                    and state["deals"][0]["stage"] == "Negotiation"
                )
            if i == 9:
                assert state["deals"][0]["version"] == 3
            scene = page.replace(
                "</body>",
                "<script>"
                + js
                + "\nrender("
                + json.dumps(state)
                + ');status("Ready");wave('
                + str(1000 + i * 225)
                + ")</script></body>",
            )
            if i in (0, 3, 5, 6):
                export(shell, folder, "gallery-" + str(i), scene, 1350, 900, 1)
            scene = scene.replace(
                "</head>", "<style>" + STYLES + "</style></head>"
            ).replace("</body>", f"<aside><b>{label}</b>{caption}</aside></body>")
            export(shell, folder, "frame-" + str(i), scene)
            ff += [f"file 'frame-{i}.png'", f"duration {secs}"]
        diagram = (ROOT / "docs" / "architecture.svg").read_text()
        end = (
            "<style>body{margin:0;background:#f4f5f1}svg{width:100%;height:auto}</style>"
            + diagram
        )
        export(shell, folder, "architecture", end, 1600, 900, 1.2)
        ff += ["file 'architecture.png'", "duration 8", "file 'architecture.png'"]
        (OUT / "frames.txt").write_text("\n".join(ff) + "\n")
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "1",
                "-i",
                str(OUT / "frames.txt"),
                "-vf",
                "scale=1920:1080,fps=24,format=yuv420p",
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "17",
                "-movflags",
                "+faststart",
                str(OUT / "DealFlow-Voice-browser-preview.mp4"),
            ],
            check=True,
        )
    db.close()


if __name__ == "__main__":
    main()
