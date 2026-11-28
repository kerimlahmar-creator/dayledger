FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DAYLEDGER_CONTAINER=1 DAYLEDGER_DATA=/var/lib/dayledger
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --uid 10001 --create-home ledger \
    && install -d -m 0700 -o ledger -g ledger /var/lib/dayledger
COPY dayledger/ dayledger/
FROM base AS test
COPY tests/ tests/
USER ledger
RUN python -m unittest discover -s tests -v
FROM base AS runtime
USER ledger
VOLUME /var/lib/dayledger
EXPOSE 8765
ENTRYPOINT ["python","-m","dayledger"]
CMD ["serve","--demo"]
