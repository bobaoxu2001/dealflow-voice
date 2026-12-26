# DealFlow Voice

A phone brief for sales reps between meetings. Ask which deal is slipping, hear the evidence, test a fix, then approve a CRM change by voice. Interrupt the readback and the draft is discarded.

## The call that changed the call list

A rep has five minutes between meetings. Atlas is worth $180,000 and has the highest risk score in the pipeline. The obvious move is to call Atlas. But what if legal clears the contract this afternoon?

That one question changes the order. Atlas falls from 82 points to 52. Beacon, at 54, moves to the top. The rep can ask why, hear the evidence, and decide where to spend those five minutes. The saved record still says 82.

## What DealFlow Voice does

It gives field sales reps an English-language pipeline brief, a way to test a decision, and a way to update one CRM field. The three fictional accounts and their source notes let anyone try the full workflow without customer data. Risk points are a transparent sum of review signals, not a forecast of lost revenue.

Try this sequence in the browser demo.

1. “Which deal is slipping?”
2. “Show me the evidence.”
3. “What if legal clears?”
4. “Put Atlas on hold.”
5. “Actually, set the next step to call legal on Friday.”
6. “Confirm Atlas.”
7. “What stage is Atlas in?”

Atlas stays in Negotiation. Only the follow-up changes. “Undo that” also requires confirmation.

## How the phone path works

Twilio Programmable Voice receives an inbound call. FastAPI validates the webhook and returns ConversationRelay TwiML. A signed WebSocket carries transcripts, keypad input and interruption events. The engine acts on final prompts and sends text back for Twilio to speak. An interrupted readback cancels the pending draft. The caller can confirm a complete readback by naming the deal or pressing 1, and cancel with 2.

A local MiniLM encoder and a TF-IDF classifier route read requests. A separate set of rules checks the deal, field, previous value, version and 90-second expiry before a SQLite transaction can commit. Model predictions cannot authorize writes.

## What changed for this hackathon

My earlier DealFlow AI Agent explored analyst reviews and approval workflows. This project adds a new phone interface, a turn-by-turn decision engine, interruption handling, spoken corrections, temporary risk simulations and confirmed undo. Each new call gets an isolated sample CRM. The browser uses Web Speech and the same engine, with its own session.

## What I learned

A pause, a correction and a yes mean different things in a phone conversation. The most useful tests were the ones where the caller changed their mind. A delayed “Confirm Atlas” after an interruption must have nothing left to approve.

The browser demo and simulated signed Twilio exchanges have been tested. A live inbound call and handset recording are still pending.
