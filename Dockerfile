# Binday for Mattermost: a web app that runs next to Mattermost on the same server.
# It needs Mattermost's data directory and its database; see compose.binday.yml.
FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# /binday holds the log (mount it to keep logs)
RUN mkdir -m 1777 /binday
ENV BINDAY_HOME=/binday BINDAY_HOST=0.0.0.0 BINDAY_PORT=8550 PYTHONUNBUFFERED=1
# Mattermost's own user: its files belong to 2000:2000
USER 2000:2000
EXPOSE 8550
CMD ["python", "/app/gui.py"]
