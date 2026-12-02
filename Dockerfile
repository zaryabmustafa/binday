# Binday for Mattermost: a web app that runs next to Mattermost on the same server.
# It needs Mattermost's data directory, its database and its mmctl local-mode socket; see compose.binday.yml.
ARG MATTERMOST_VERSION=12.1.0

# mmctl comes from the official image, so it matches a current Mattermost (permanent post delete needs 10.2+)
FROM mattermost/mattermost-team-edition:${MATTERMOST_VERSION} AS mattermost

FROM python:3.13-slim
COPY --from=mattermost /mattermost/bin/mmctl /usr/local/bin/mmctl
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# /binday holds the log (mount it to keep logs) and mmctl's login, if one is used.
# mmctl refuses to run as a user without a passwd entry, so Mattermost's user gets one here.
RUN mkdir -m 1777 /binday && groupadd -g 2000 mattermost && useradd -u 2000 -g 2000 -d /binday -M -s /usr/sbin/nologin mattermost
ENV BINDAY_HOME=/binday HOME=/binday BINDAY_HOST=0.0.0.0 BINDAY_PORT=8550 PYTHONUNBUFFERED=1
# Mattermost's own user: its files and its local-mode socket belong to 2000:2000
USER 2000:2000
EXPOSE 8550
CMD ["python", "/app/gui.py"]
