# DealFlow Voice

[Open the browser demo](https://dealflow-voice-seven.vercel.app/) · [Phone setup](docs/telephony.md) · [Architecture](docs/architecture.svg) · [MIT license](LICENSE)

**Which customer should I call first if legal clears the Atlas contract?**

Atlas is a $180,000 deal with 82 risk points. Removing the legal blocker takes it to 52. Beacon has 54. The answer changes in one sentence, and all three CRM records stay untouched.

DealFlow Voice is a sales assistant for the minutes between meetings. Ask for a brief, trace a score to a source, rehearse a decision, or update one field after a readback. Every session gets its own fictional CRM.

![A what-if question reverses the risk ranking while the saved CRM stays unchanged.](docs/what-if.png)

## Try it in a minute

The public link runs the browser version. Tap a prompt, type, or use the microphone in a browser with English speech recognition. The speaker toggles spoken replies. Browser speech services vary by device and may send audio to the browser vendor. Use sample details only.

| Say | Check |
| --- | --- |
| Which deal is slipping? | Atlas, $180,000 in Negotiation. |
| Show me the evidence. | Contract note 41, email log 12 and deal history 8 contribute 30, 28 and 24 points. |
| What if legal clears? | Beacon overtakes Atlas. The 52 is temporary. |
| Put Atlas on hold. | Wait for the proposed stage change. |
| Actually, set the next step to call legal on Friday. | The old draft is discarded. |
| Yes. | Nothing is saved. |
| Confirm Atlas. | One new version. The stage stays in Negotiation. |
| Read back my next step. | Call legal on Friday. |
| Undo that. Then, in a separate turn, confirm Atlas. | The previous next step returns. |

The **Activity** panel shows the event trail. Tap any source row to inspect the evidence. Try Beacon or Cedar for a different set of blockers. The score is an additive review rubric, not a calibrated loss probability.

## Two ways in, one decision engine

![Twilio and browser channels, intent routing, risk and approved write path](docs/architecture.svg)

- **Phone** — A Twilio number posts to `/twilio/voice`. Signed TwiML setup hands off to ConversationRelay over `/twilio/relay`. Final transcripts, DTMF and interruption events drive turns. Audio stays with Twilio. The app does not record calls. Use one always-on worker for the one-use ticket store. See the [full runbook](docs/telephony.md).
- **Browser** — Web Speech and text feed the same Python engine over HTTPS. The public demo uses signed, expiring state carried in the current tab so different workers can serve successive questions. Each request reconstructs its private SQLite simulation. Replaying a checkpoint can only fork that simulation. Never use this preview mechanism for shared customer records.
- **Understanding** — A TF-IDF nearest-neighbor model trained on 219 synthetic examples routes questions. With model assets installed, a local quantized [MiniLM encoder](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) helps resolve paraphrases. Inference runs on CPU, with no remote model API. Each spoken score and source comes from a structured record.
- **Writes** — The model has no write tool. A separate grammar can draft a stage or next-step change. A matching confirmation or the physical 1 key on a call commits the pending version in a SQLite transaction. A mismatched name, interruption or 90-second timeout disarms it. Press 2 to cancel. Undo requires its own confirmation.

**Test status.** The browser is deployed. Automated tests exercise signed HTTP and WebSocket exchanges with synthetic Twilio events. A funded number, a handset call and an end-to-end audio test are still required. The hosted browser sandbox is independent of the phone deployment.

## Run locally

Use Python 3.11 or 3.12. No account is needed for the browser.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python scripts/fetch_model.py
MODEL_DIR=.models python -m uvicorn voice.server:app --host 127.0.0.1 --port 7860
```

Open [localhost:7860](http://localhost:7860). To run the lexical model only, skip the model download and omit MODEL_DIR. The model fetcher pins a revision and verifies both file digests. Weights are downloaded separately under the model's Apache-2.0 license.

```sh
python -m pytest -q
python scripts/smoke.py http://127.0.0.1:7860
MODEL_DIR=.models python scripts/evaluate.py
```

The smoke test needs a running server. It creates two separate sessions and checks simulation, correction, rejection of a bare yes, duplicate confirmation, undo and isolation. The evaluation script prints mistakes as well as counts. In a local run the raw classifier recognized 31 of 33 synthetic paraphrases in lexical mode and 32 of 33 with MiniLM. This small regression set is useful for finding mistakes. It does not estimate accuracy on live calls. Warm engine timings exclude speech recognition, network and synthesis.

## Deployment

- **Browser demo** — Deploy the FastAPI project with Python 3.12. The Vercel build hook downloads the pinned model. Set a unique sensitive DEMO_SESSION_KEY of at least 32 random characters in the hosting dashboard. Never commit it. Leave the Twilio settings unset on a multi-worker deployment. A key rotation invalidates prior preview sessions.
- **Phone** — Build the Dockerfile and deploy one persistent worker behind a public TLS endpoint with WebSocket upgrades. Configure a dedicated number and the four settings in [.env.example](.env.example). Keep credentials in private environment variables. Run the signed probe, then make a real call before advertising a number. See [telephony.md](docs/telephony.md). Neither the app nor its helper buys a number or initiates outbound calls.
- **Privacy** — Use synthetic data only. The server does not keep raw phone transcripts. In single-worker mode it retains bounded state, including permitted CRM fields, for about an hour of inactivity. The browser preview signs its state for integrity, not secrecy. Reset discards the current tab's state. Model scores never authenticate a caller. A named confirmation can repeat across same-account proposals. An enterprise integration would require identity checks, draft-specific approval, a shared idempotency store and CRM authorization.

## What was built for the hackathon

The earlier [DealFlow AI Agent](https://github.com/bobaoxu2001/dealflow-ai-agent) explored analyst review workflows. This is an independent implementation for the Twilio Voice AI Hackathon, Track 1. The phone adapter, turn model, readback and interruption logic, what-if ranking, browser experience and voice-focused tests were built for this project. No private CRM, sample exports or credentials from the earlier project are required.

[Submission story](docs/story.md) · [Handset recording plan](docs/recording.md) · [Source license](LICENSE)
