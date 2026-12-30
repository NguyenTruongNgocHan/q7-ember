FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir out && chown 10001:10001 out
COPY main.py scrape.py indexer.py assistant.py prompt.txt ./
USER 10001:10001
ENTRYPOINT ["python", "main.py"]
