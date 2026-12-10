# kp-canonicalization's image (#540): the processing workers of every Processing Profile
# (`kp-canonicalization worker --queue ...`; the chart names each container's command), with the
# bundled profile files and the model weights. Nothing is downloaded at run time.
# Build at this tree's root, with the weights directory that `scripts/fetch-models` fills
# ($DOCLING_ARTIFACTS_PATH, default ~/models/docling) as the build context `models`:
#   docker build --platform linux/amd64 --build-context models=$HOME/models/docling \
#     -t kp-canonicalization:<tag> .
# The build fails unless every file of src/kp_canonicalization/model-manifest.json is there with
# its sha256. Each source can be swapped at build time; the defaults are public:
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
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv UV_DEFAULT_INDEX=${PYPI_URL} \
    UV_INDEX_PYTORCH_CPU_URL=${TORCH_URL}
WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-default-groups --no-install-project --no-editable
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-default-groups --no-editable
COPY --from=models . /models
RUN /app/.venv/bin/python -c "import json, pathlib; from kp_canonicalization import weights; \
weights.verify(json.loads(weights.MANIFEST.read_text()), pathlib.Path('/models'))"

FROM ${PYTHON_IMAGE}
# opencv-python (from rapidocr) links against X and GL even when nothing is displayed.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libxcb1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /app/.venv /app/.venv
COPY --from=build /models /models
ENV PATH=/app/.venv/bin:$PATH HF_HUB_OFFLINE=1 DOCLING_ARTIFACTS_PATH=/models
# numeric, so that runAsNonRoot can check it
USER 10001:10001
