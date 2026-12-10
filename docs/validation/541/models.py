"""The model stand-in of the rehearsal (#541): #510's fixed answers for the VLM, the summary and d3
(tools.e2e.up.StandIn), served on this machine, which the cluster's workers reach at
host.docker.internal. It imports the tests' fakes, which no image holds, so it runs here.

    .venv/bin/python docs/validation/541/models.py [PORT]   # default 18603
"""

import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tools.e2e.up import StandIn  # noqa: E402

port = int(sys.argv[1]) if len(sys.argv) > 1 else 18603
print(f"model stand-in on 0.0.0.0:{port}", flush=True)
ThreadingHTTPServer(("0.0.0.0", port), StandIn).serve_forever()
