# Execution-labeler image for the family-AB harder corpus (BigCodeBench lib-bearing problems).
#
# Built + invoked by prism.eval.container_sandbox:
#   docker build -t prism-labeler:latest -f eval/docker/labeler.Dockerfile .
#   docker run --rm --network none --read-only --tmpfs /tmp ... prism-labeler:latest python /work/runner.py
#
# The container runs the SAME fixed runner as the in-process sandbox (sandbox._RUNNER_SRC, mounted at
# /work) with reliability_guard active. Network is disabled at RUN time (--network none), so the libs
# here support IMPORT + local computation, not network calls.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# A curated subset of BigCodeBench's high-frequency libraries (the dataset spans ~140 libs; this covers
# the common ones). A problem importing a lib absent here raises ModuleNotFoundError -> familygen SKIPS
# it (never mislabeled buggy). Hash-pinned in eval/docker/labeler-requirements.txt for supply-chain
# integrity and label reproducibility; regenerate from eval/docker/labeler-requirements.in deliberately.
COPY eval/docker/labeler-requirements.txt /tmp/labeler-requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /tmp/labeler-requirements.txt \
    && rm -f /tmp/labeler-requirements.txt \
    && useradd --create-home --uid 10001 labeler

USER labeler
WORKDIR /work
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# The runner is mounted at /work/runner.py at run time; this is the default entry for a bare `docker run`.
CMD ["python", "/work/runner.py"]
