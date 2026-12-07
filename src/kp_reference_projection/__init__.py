"""The reference projection (#127, #414): a Retrieval-shaped projection that takes the Documents
the platform offers it through the handoff (admission spec §7.4), keeps each Document's whole
Canonical Markdown in its own PostgreSQL store and reports each one. It shows a projection owner
the protocol and lets the pilot test the handoff; product quality is not a goal. It lives in the
pilot only: in PROD the real Retrieval owner replaces it (user ruling 2026-11-24).

It talks to the platform through kp_sdk only, over HTTP: `kp_sdk.handoff` for the handoff and the
content reads, `ProjectionClient.readable` for the query's pre-filter. It imports nothing of the
platform's packages. Its query side (`query`, #279) is a second process over the same store.
"""

from pathlib import Path
from typing import LiteralString, cast

SCHEMA = cast(LiteralString, (Path(__file__).parent / "schema.sql").read_text())
