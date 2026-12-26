# Handset recording plan

Target a continuous English demonstration of about 100 seconds with a real, consented test caller. The browser walkthrough is a separate silent preview. Only publish the handset cut as competition footage after checking the actual call.

| Time | Camera and voice |
| --- | --- |
| 0–10 s | Show a handset connecting to the dedicated number. Let the greeting begin. Title the shot “DealFlow Voice · A sales brief between meetings.” |
| 10–25 s | “Which deal is slipping?” Keep both sides audible. “What’s behind that score?” Show the three source identifiers as legible captions. |
| 25–40 s | “What if legal clears?” Let the caller hear Beacon move ahead. Overlay “Atlas 82 → 52 · Beacon 54 · What-if only.” |
| 40–55 s | “Put Atlas on hold.” Interrupt the agent during readback with “Wait, what stage is Atlas in?” Ask the stage again if the interruption cancels the draft. Verify Negotiation. |
| 55–75 s | “Set the next step to call legal on Friday.” Let the readback finish. “Actually, make that Monday.” Wait, then “Confirm Atlas.” |
| 75–90 s | “Read back my next step.” Listen for Monday. “What stage is Atlas in?” Listen for Negotiation. |
| 90–105 s | Show the architecture. Explain how ConversationRelay handles voice and interruptions, MiniLM routes questions and SQLite only writes an approved field. |

## Checks before publication

1. Record a test on the actual number. Confirm that an interrupted proposal cannot be saved. Verify an independent second call starts clean.
2. Avoid real customer details, caller identifiers, unrelated marks, secret settings and unlicensed audio. Keep the handset capture audible. Use the actual answers as captions if recognition changes the wording.
3. The browser and phone use independent sessions. Never show a separate browser simulation as a synchronized phone write.
4. Publish a public YouTube video under three minutes. Verify the URL without signing in. Test the judging number again, then review and submit the Devpost entry. Keep the number available for the entire judging period.

## Browser walkthrough

To export the separate captioned UI preview, install ffmpeg and point CHROME_HEADLESS_SHELL at a local chrome-headless-shell executable. Run `MODEL_DIR=.models python scripts/render_preview.py`. The script uses real engine states to render the view and exports PNGs and a silent MP4 to the ignored output directory. It makes no calls.
