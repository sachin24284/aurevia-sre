FROM python:3.12-slim
ARG MODULE
ENV MODULE=${MODULE} PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common ./common
COPY payments ./payments
COPY fraud ./fraud
COPY ledger ./ledger
RUN useradd -u 10001 -m app
USER app
CMD ["sh", "-c", "exec python -u -m $MODULE"]
