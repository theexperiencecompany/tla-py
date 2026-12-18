# tla-py with everything it needs: Python 3.12, a Java runtime and the pinned TLC, already downloaded.
# Usage: docker run --rm -v "$PWD:/work" ghcr.io/theexperiencecompany/tla-py model.py
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

RUN apt-get update \
    && apt-get install --yes --no-install-recommends openjdk-17-jre-headless \
    && rm -rf /var/lib/apt/lists/*

# The release job builds the wheel once and hands it in, so the image ships exactly what PyPI got.
COPY dist/*.whl /tmp/dist/
RUN pip install --no-cache-dir /tmp/dist/*.whl && rm -rf /tmp/dist

ENV TLA_PY_CACHE_DIR=/opt/tla-py
RUN python -c "from tla_py.tlc_jar import find_jar; print(find_jar())"

WORKDIR /work
ENTRYPOINT ["tla-py"]
