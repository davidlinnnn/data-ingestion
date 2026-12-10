# kp-canonicalization's image (#540): the processing workers of every Processing Profile
# (`kp-canonicalization worker --queue ...`; the chart names each container's command), with the
# bundled profile files and the model weights. Nothing is downloaded at run time.
# Build at this tree's root, with the model weights in models/, laid out as `scripts/fetch-models`
# lays them out ($DOCLING_ARTIFACTS_PATH, default ~/models/docling):
#   DOCLING_ARTIFACTS_PATH=models scripts/fetch-models     (or copy that directory to models/)
#   docker build --platform linux/amd64 -t kp-canonicalization:<tag> .
# Only the files src/kp_canonicalization/model-manifest.json lists go into the image, and the
# build fails unless each is there with its sha256. Each source can be swapped at build time;
# the defaults are public:
#   --build-arg PYTHON_IMAGE=...  the base image, a Python 3.12 on Debian (glibc), with apt
#   --build-arg UV_IMAGE=...      the image uv is copied from
#   --build-arg PYPI_URL=...      a mirror of https://pypi.org/simple
#   --build-arg TORCH_URL=...     a mirror of https://download.pytorch.org/whl/cpu
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.14
FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /bin/uv
ARG PYPI_URL=https://pypi.org/simple
ARG TORCH_URL=https://download.pytorch.org/whl/cpu
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /build
COPY pyproject.toml uv.lock ./
# uv sync installs from the URLs in uv.lock whatever index is set, so the locked set is exported
# with its hashes and installed from the index given; a hash pins each file, whichever index
# serves it.
RUN uv export --frozen --no-default-groups --no-emit-project --format requirements-txt \
      -o requirements.txt \
    && uv venv /app/.venv \
    && uv pip install --python /app/.venv --no-deps --require-hashes -r requirements.txt \
      --index-url "$PYPI_URL" --extra-index-url "$TORCH_URL" \
      --index-strategy unsafe-best-match
COPY src ./src
RUN uv pip install --python /app/.venv --no-deps --index-url "$PYPI_URL" .
COPY models /tmp/models
# Checks models/ against the manifest, then copies the files it lists, and nothing else.
RUN /app/.venv/bin/python -c "import json, pathlib; from kp_canonicalization import weights; \
manifest = json.loads(weights.MANIFEST.read_text()); \
weights.verify(manifest, pathlib.Path('/tmp/models')); \
print(*(rel for component in manifest.values() for rel in component['files']), sep='\n')" \
      > /tmp/weights \
    && mkdir /models && cd /tmp/models && xargs -a /tmp/weights -d '\n' cp --parents -t /models

FROM ${PYTHON_IMAGE}
# opencv-python (from rapidocr) links against X and GL even when nothing is displayed.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libxcb1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /app/.venv /app/.venv
COPY --from=build /models /models
ENV PATH=/app/.venv/bin:$PATH HF_HUB_OFFLINE=1 DOCLING_ARTIFACTS_PATH=/models
# numeric, so that runAsNonRoot can check it
USER 10001:10001
