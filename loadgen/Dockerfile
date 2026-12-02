FROM python:3.12-alpine
WORKDIR /app
COPY loadgen.py .
RUN adduser -D -u 10001 app
USER app
CMD ["python", "-u", "loadgen.py"]
