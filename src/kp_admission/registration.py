"""A reporter's registration in KP_PIPELINES and the report shapes that the status report intake
(#97, admission spec §7.3) and the projection handoff (#412, §7.4) share."""

from pydantic import BaseModel, Field, StrictInt, model_validator

WRITE_WINDOW_MAX_S = 300  # the longest write window a projection registers (§7.4)
MAX_FAILED_REPORTS_MOST = 50  # the highest max_failed_reports a projection registers (§7.4)


class Pipeline(BaseModel, frozen=True, extra="forbid"):
    """A reporter's registration: its pipeline ID and track, `canonical` or a projection's.
    Canonical processing's carries its ordered stages and the deadlines past which a pending or
    running attempt is progress_stalled (admission spec §7.3); a projection's, its three handoff
    values (§7.4), and `max_failed_reports` when it does not take the default. Each requires its
    own."""

    pipeline_id: str = Field(min_length=1)
    track: str = Field(min_length=1)
    stages: list[str] | None = Field(default=None, min_length=1)
    start_deadline_s: int | None = Field(default=None, gt=0)  # from dispatch to the first report
    update_interval_s: int | None = Field(default=None, gt=0)  # from one report to the next
    wait_s: int | None = Field(default=None, gt=0)
    removal_wait_s: int | None = Field(default=None, gt=0)
    write_window_s: int | None = Field(default=None, gt=0, le=WRITE_WINDOW_MAX_S)
    max_failed_reports: StrictInt | None = Field(default=None, ge=1, le=MAX_FAILED_REPORTS_MOST)

    @model_validator(mode="after")
    def _registers_its_track_values(self) -> "Pipeline":
        if self.track == "canonical":
            whose, required = (
                "canonical processing",
                ("stages", "start_deadline_s", "update_interval_s"),
            )
        else:
            whose, required = "a projection", ("wait_s", "removal_wait_s", "write_window_s")
        if missing := [name for name in required if getattr(self, name) is None]:
            raise ValueError(f"{', '.join(missing)} required for {whose}")  # names, not values
        return self


class Progress(BaseModel, extra="forbid"):
    done: StrictInt
    total: StrictInt
    unit: str


# The field texts are true for a pipeline that sends the block and a Source that reads it (#597).
# The admission design record's Error block.
class ErrorBlock(BaseModel, extra="forbid", use_attribute_docstrings=True):
    """An error in the style of Google's AIP-193. The Source sees canonical processing's block
    as the request's `error`, and a projection's as that projection's row's `error`. With
    `metadata.cause` `source`, which says the Source must fix what it sent, the Source sees
    `message` as sent; with any other cause, a fixed message instead. Of a projection's block,
    `cause` is the only `metadata` key the Source sees. Of canonical processing's block, the
    platform records the version rejected when `cause` is `source` and failed otherwise; with
    `retryable` false, the Source's resend of the same files does not run it again, and the
    platform runs it again on its own only after it adopts a Processing Profile version anew."""

    domain: str
    """Which component reported it."""
    reason: str
    """A code; new ones are added over time."""
    message: str
    """For people: what went wrong."""
    retryable: bool
    """Whether the same method may succeed on a retry."""
    metadata: dict[str, str] = {}
    """`cause`: `source` when the fix is the Source's."""
    support_ref: str | None = None
    """The reporter's run or trace id, for support."""
    occurred_at: str | None = None
    """When it occurred."""
