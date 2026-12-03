# PROTOTYPE (#331): the slide renderer the colleague's flow is assumed to use (LibreOffice,
# headless). Built twice: without and with CJK fonts, to measure the size and see substitution.
FROM python:3.12-slim-bookworm
ARG CJK=0
RUN apt-get update \
 && apt-get install -y --no-install-recommends libreoffice-impress \
 && if [ "$CJK" = 1 ]; then apt-get install -y --no-install-recommends fonts-noto-cjk; fi \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /work
ENTRYPOINT ["soffice", "--headless", "--norestore"]
