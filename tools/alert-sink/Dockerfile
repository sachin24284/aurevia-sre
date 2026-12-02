FROM python:3.12-alpine
WORKDIR /app
COPY receiver.py .
RUN adduser -D -u 10001 app
USER app
EXPOSE 5001
CMD ["python", "-u", "receiver.py"]
