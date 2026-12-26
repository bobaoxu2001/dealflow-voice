# Take a call with DealFlow Voice

The demo uses an inbound Twilio number, a hosted FastAPI process, and a fresh fictional CRM per call. Judges can dial the number directly. The browser and the phone use separate sessions. To verify a write on a call, ask the agent to read the saved field back.

## Connect a dedicated number

1. Use an active, upgraded Twilio account and a spare voice-capable number. The [hackathon rules](https://twilio.devpost.com/rules) describe trial restrictions and credits. Complete [Conversation Relay onboarding](https://www.twilio.com/docs/voice/conversationrelay/onboarding) in Console. The account owner must review the AI/ML addendum under **Communications → Voice → Settings → Privacy & Security**.
2. Run the application on one always-on instance with one worker. It needs a writable SQLite directory, a public HTTPS origin with a trusted certificate and WebSocket upgrades over port 443. Preserve the original request body and `X-Twilio-Signature` header. Disable proxy caching and body logging. Keep the WebSocket open for at least five minutes.
3. Configure these variables in the hosting service's secret settings. Supply the same values in a private local environment for the setup CLI. Restart the application after a change.

| Variable | Value |
| --- | --- |
| `PUBLIC_BASE_URL` | Lowercase HTTPS origin such as `https://voice.example.org`, without a path, query or port |
| `TWILIO_ACCOUNT_SID` | The AC identifier of the account that owns the number |
| `TWILIO_AUTH_TOKEN` | The account's primary Auth Token for Twilio's standard signing mode |
| `TWILIO_PHONE_NUMBER` | The dedicated inbound number in E.164 format, including the leading plus sign |

4. Run `python scripts/phone_setup.py --check` for local format checks. Then set the number's incoming voice handler to **Webhook**, **HTTP POST**, `https://voice.example.org/twilio/voice` using the real hostname. No query string or trailing slash. Alternatively, `python scripts/phone_setup.py --configure` changes an eligible spare number after probing the deployment. It does not purchase a number.
5. Run `python scripts/phone_setup.py --verify`. This reads the account and number configuration, tests an unsigned rejection, and sends a synthetic signed webhook and WebSocket conversation. A successful probe verifies the deployment path. It cannot check speech recognition, synthesized audio, the account's Conversation Relay entitlement or phone network routing.

## Test on a handset

Use only sample information. Wait for the end of each readback before confirming.

| Try saying or doing this | Listen for |
| --- | --- |
| “Which deal is slipping?” | Atlas, $180,000, risk 82 out of 100. |
| “What if legal clears?” | The simulated score drops to 52. No saved score changes. |
| “Put Atlas on hold.” | The agent reads the proposed change aloud. |
| Interrupt the readback with “What stage is Atlas in?” | The saved stage is Negotiation. The interruption disarms the proposal. |
| “Put Atlas on hold.” Then “Confirm Atlas.” | The agent acknowledges the change. |
| “What stage is Atlas in?” | The CRM now says On Hold. |
| “Undo that.” Then press **1** after the readback. | The saved stage returns to Negotiation. |

Press **2** to cancel a proposal and **#** to finish. Saying “goodbye” also ends the session. If recognition is noisy, use the keypad after the complete readback. The spoken digit “one” cannot act as a confirmation. A second call gets a new dataset.

After a test, `python scripts/phone_setup.py --evidence` checks recent call metadata. Verify both sides of the actual conversation and the saved field before treating the test as successful. Keep the number funded and reachable throughout judging. Do not publish credentials, private call logs or the caller's number.

## Why there are two signature checks

- The [incoming call webhook](https://www.twilio.com/docs/voice/twiml) is a signed form POST. The SDK checks all parameters against the configured public URL. The router checks direction, account, number and call ID. It returns [ConversationRelay TwiML](https://www.twilio.com/docs/voice/twiml/connect/conversationrelay) with an opaque ticket in a nested `Parameter`.
- A separate [signed handshake](https://www.twilio.com/docs/usage/security) opens `wss://voice.example.org/twilio/relay`. The router validates the configured WSS endpoint or its HTTPS upgrade, including the documented trailing slash variation. The first [WebSocket message](https://www.twilio.com/docs/voice/conversationrelay/websocket-messages) must be a matching inbound `setup` with the one-use ticket. Tickets expire after 60 seconds. Consumed tickets cannot restart a session. Keeping this store in one process makes deployment simple. Horizontal scaling would require an atomic shared ticket store.
- [Turn Detection](https://www.twilio.com/docs/voice/conversationrelay/turn-detection) helps the caller pause briefly mid-sentence. Only final prompts reach the agent. Twilio handles interruption and speech synthesis. The agent receives a separate interrupt event so that a cut-off readback can be discarded. Replies go back as complete text tokens. The app does not initiate call recording. Twilio handles voice and transcription. Keep real customer or payment information out of the demo.
- The phone adapter uses a random CRM session ID. It never passes caller ID or Twilio call IDs to the engine. Up to 18 distinct signed call IDs, including setup probes, are admitted per rolling hour per process. A call ends after 24 turns or four minutes of relay time. Silence triggers a prompt after 35 seconds and an exit after another 35 seconds. These limits reset on restart. Use Twilio usage alerts and monitor charges separately.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| HTTP 503 | Environment values in the running worker. Restart after updating secrets. |
| HTTP 403 | Exact public URL, signed POST fields, primary token, owning account and destination number. Never bypass validation. |
| Greeting followed by a disconnect | Check WebSocket proxy support, the AI/ML setting, and that both endpoints use the same worker. |
| Busy signal | Check the rolling admission limit and whether the same signed call ID was replayed. |
| An interrupted confirmation fails | Repeat the proposed change, let the readback finish, then speak the named confirmation or press **1**. |
