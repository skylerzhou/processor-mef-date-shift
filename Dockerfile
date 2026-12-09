FROM python:3.12-slim

WORKDIR /app

# The processor uses the standard library only: nothing to install.
COPY processor/ /app/processor/

ENV PYTHONPATH="/app"
ENV PYTHONUNBUFFERED=1

CMD ["python", "-m", "processor.main"]
