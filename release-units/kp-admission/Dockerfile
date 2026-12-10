# kp-admission's image (#540): the platform API and its jobs (`kp-admission`) and the reference
# projection (`kp-reference-projection`, `kp-reference-projection-query`). The chart names each
# container's command. No parsing or inference packages. Build at this tree's root:
#   docker build --platform linux/amd64 -t kp-admission:<tag> .
# Each source can be swapped at build time; the defaults are public:
#   --build-arg PYTHON_IMAGE=...  the base image, a Python 3.12 on Debian (glibc)
#   --build-arg UV_IMAGE=...      the image uv is copied from
#   --build-arg PYPI_URL=...      a mirror of https://pypi.org/simple
# Three layers change at their own pace, so a release that changes only our code adds only the
# last: the locked packages (deps), the weights (weights), our packages (build, the files the
# project's install added to the venv).
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.14
FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS deps
COPY --from=uv /uv /bin/uv
ARG PYPI_URL=https://pypi.org/simple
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
      --index-url "$PYPI_URL" \
    && find /app/.venv | sort > /tmp/deps

FROM deps AS build
COPY src ./src
RUN uv pip install --python /app/.venv --no-deps --index-url "$PYPI_URL" . \
    && find /app/.venv | sort | comm -13 /tmp/deps - > /tmp/ours \
    && mkdir /ours && tar -cf - --no-recursion -T /tmp/ours | tar -xf - -C /ours

FROM ${PYTHON_IMAGE}
COPY --from=deps /app/.venv /app/.venv
COPY --from=build /ours/ /
ENV PATH=/app/.venv/bin:$PATH
# numeric, so that runAsNonRoot can check it
USER 10001:10001
