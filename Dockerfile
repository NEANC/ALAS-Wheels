FROM python:3.8.20-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
ENV OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 MXNET_CPU_WORKER_NTHREADS=1
WORKDIR /work
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake ninja-build zlib1g-dev ca-certificates
RUN uv pip install --system numpy==1.23.5
COPY build.py compile_cv.py sources.json test_build.py ./
RUN python -m unittest -v && python build.py
RUN uv pip install --system dist/*.whl numpy==1.23.5 pillow==9.5.0 rich==11.2.0 && uv pip check --system
COPY smoke.py .
COPY samples/ samples/
RUN uv pip install --system --no-deps cnocr==1.2.3.1 && python smoke.py

FROM scratch
COPY --from=build /work/dist/ /
