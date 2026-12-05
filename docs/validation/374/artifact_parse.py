"""#374: what one artifact read costs the api at the 20 MB limit: content._manifest (json.loads of the
whole content object) on the single case's content object, read from the S3 stand-in's data
directory (rustfs keeps 1 MiB blocks, each after a 32-byte hash; the SHA-256 check proves the
strip). Prints seconds and the process's peak RSS before and after (ru_maxrss in bytes: macOS).

    .venv/bin/python docs/validation/374/artifact_parse.py PART_FILE CONTENT_SHA256
"""

import hashlib, json, resource, sys, time
raw = open(sys.argv[1], "rb").read()
body = b"".join(raw[i + 32:i + 32 + 2**20] for i in range(0, len(raw), 2**20 + 32))
assert hashlib.sha256(body).hexdigest() == sys.argv[2], "frame strip failed"
from kp_admission.content import _manifest
before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20
begin = time.monotonic()
m = _manifest(body)
s = time.monotonic() - begin
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20
print(json.dumps({"bytes": len(body), "parse_and_manifest_s": round(s, 2), "rss_before_mib": round(before), "peak_rss_mib": round(peak), "entries": len(m)}))
