"""A reporter's registration in KP_PIPELINES and the report shapes that the status report intake
(#97, admission spec §7.3) and the projection handoff (#412, §7.4) share."""

from pydantic import BaseModel, Field, StrictInt

WRITE_WINDOW_MAX_S = 300  # the longest write window a projection registers (§7.4)


class Pipeline(BaseModel, frozen=True, extra="forbid"):
    """A reporter's registration (admission spec §7.3): its pipeline ID, the track its failures
    show under (`canonical`, or a projection with #252), its ordered stages, and the deadlines
    past which a pending or running attempt is progress_stalled. A projection's also carries its
    three handoff values (§7.4), which kp-admission requires of it."""

    pipeline_id: str = Field(min_length=1)
    track: str = Field(min_length=1)
    stages: list[str] = Field(min_length=1)
    start_deadline_s: int = Field(gt=0)  # from dispatch to the first report
    update_interval_s: int = Field(gt=0)  # from one report to the next
    wait_s: int | None = Field(default=None, gt=0)
    removal_wait_s: int | None = Field(default=None, gt=0)
    write_window_s: int | None = Field(default=None, gt=0, le=WRITE_WINDOW_MAX_S)


class Progress(BaseModel, extra="forbid"):
    done: StrictInt
    total: StrictInt
    unit: str


class ErrorBlock(BaseModel, extra="forbid"):
    """AIP-193-style (admission design record, Error block); admission reads only
    metadata.cause, which decides between rejected and failed."""

    domain: str
    reason: str
    message: str
    retryable: bool
    metadata: dict[str, str] = {}
    support_ref: str | None = None
    occurred_at: str | None = None
