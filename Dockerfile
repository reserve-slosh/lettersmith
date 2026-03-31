FROM python:3.11-slim

# tectonic binary
RUN apt-get update && apt-get install -y curl && \
    curl -L https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%400.15.0/tectonic-0.15.0-x86_64-unknown-linux-musl.tar.gz \
    | tar xz -C /usr/local/bin && \
    apt-get remove -y curl && apt-get autoclean && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# spaCy models
RUN python -m spacy download de_core_news_lg && \
    python -m spacy download en_core_web_lg

COPY . .

RUN mkdir -p /output

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
