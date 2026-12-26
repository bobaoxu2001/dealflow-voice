"""Exercise the public browser API against two isolated sample sessions."""

import sys

import httpx


def run(base):
    with httpx.Client(base_url=base, timeout=30) as c:
        print("Health", c.get("/health").raise_for_status().json())

        def new():
            session = c.post("/api/session").raise_for_status().json()
            token = session["token"]
            return {"Authorization": "Bearer " + token}, session.get("checkpoint")

        (one, cursor), (two, other) = new(), new()

        def ask(text):
            nonlocal cursor
            r = c.post(
                "/api/turn", headers=one, json={"text": text, "checkpoint": cursor}
            )
            r.raise_for_status()
            state = r.json()
            cursor = state.get("checkpoint")
            print(state["intent"], state["reply"])
            return state

        try:
            assert ask("Which deal is slipping?")["selected"] == "atlas"
            assert ask("Show me the evidence")["intent"] == "evidence"
            assert ask("What if legal clears?")["scenario"]["score"] == 52
            assert ask("Put Atlas on hold")["pending"]["field"] == "stage"
            assert (
                ask("Actually, set the next step to call legal on Friday")["pending"][
                    "field"
                ]
                == "next_step"
            )
            assert ask("Yes")["deals"][0]["version"] == 1
            saved = ask("Confirm Atlas")["deals"][0]
            assert (
                saved["next_step"] == "Call legal on Friday"
                and saved["stage"] == "Negotiation"
            )
            assert ask("Confirm Atlas")["deals"][0]["version"] == 2
            assert ask("Undo that")["pending"]
            assert ask("Confirm Atlas")["deals"][0]["version"] == 3
            assert (
                c.post("/api/snapshot", headers=two, json={"checkpoint": other})
                .raise_for_status()
                .json()["deals"][0]["version"]
                == 1
            )
            print("Browser API smoke passed. No telephone call was made.")
        finally:
            for auth in (one, two):
                c.delete("/api/session", headers=auth).raise_for_status()


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:7860")
