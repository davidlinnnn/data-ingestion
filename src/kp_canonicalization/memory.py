"""The C heap's free pages back to the system (#580).

glibc keeps the memory that docling's threads free inside its arenas: over a few hundred pages
the paper-pdf inference worker's anonymous memory grew from about 1.8 GiB to its 5 GiB limit,
and with malloc_trim(0) after each call a 500-page probe levelled off at 1.5-1.6 GiB
(docs/validation/580)."""

import ctypes

_malloc_trim = getattr(ctypes.CDLL(None), "malloc_trim", None)


def release() -> None:
    """Return every free page of the C heap's arenas to the system; a no-op without glibc."""
    if _malloc_trim is not None:
        _malloc_trim(0)
