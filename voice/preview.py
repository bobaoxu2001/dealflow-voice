"""A portable, signed browser sandbox for ephemeral serverless workers.

Only synthetic browser state can be resumed. Replaying an old response forks
a private simulation. There is no access to any phone session or external CRM.
"""

import secrets

from fastapi import HTTPException
from itsdangerous import BadData, URLSafeTimedSerializer

from .engine import Engine


class Preview:
    def __init__(self, key):
        if len(key) < 32:
            raise ValueError("DEMO_SESSION_KEY must have at least 32 characters")
        self.signer = URLSafeTimedSerializer(key, salt="df-browser-v1")

    def step(self, sid, checkpoint=None, action="snapshot", text=""):
        restored = None
        if checkpoint is not None:
            try:
                stored = self.signer.loads(checkpoint, max_age=3600)
            except BadData:
                raise HTTPException(404, "Session expired") from None
            if not secrets.compare_digest(stored["sid"], sid):
                raise HTTPException(403, "Session mismatch")
            restored = stored["snapshot"]
        db = Engine(":memory:")
        try:
            with db._session(sid, create=True) as state:
                if restored is not None:
                    state.update(restored)
            if action == "turn":
                result = db.turn(sid, text)
            elif action == "interrupt":
                result = db.interrupt(sid)
            else:
                result = db.snapshot(sid)
            with db._session(sid, touch=False) as saved:
                checkpoint = self.signer.dumps({"sid": sid, "snapshot": saved})
            return {**result, "checkpoint": checkpoint}
        finally:
            db.close()
