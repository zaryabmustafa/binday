# Security

Binday removes files on Mattermost servers and runs next to Mattermost with its data directory and database login, so a security bug in it matters. Please report one privately.

## Reporting a vulnerability

Use [GitHub's private vulnerability reporting](https://github.com/zaryabmustafa/binday/security/advisories/new): on the repository's **Security** tab, choose **Report a vulnerability**. Please don't open a public issue for it.

Say what an attacker can do and what they need for it (access to the server, to the browser, a position on the network, control of Mattermost, and so on), and how to reproduce it. You'll get an answer within a week, and a fix or a plan once the report is confirmed. Reporters are credited in the release notes unless they'd rather not be.

## Supported versions

Only the [latest release](https://github.com/zaryabmustafa/binday/releases/latest) gets fixes.

## Most worth looking at

- **What gets deleted.** Binday must only delete items the user reviewed and confirmed, and must re-check each one right before deleting it ([safety rules](docs/how-it-works.md#safety-rules)). Anything that makes it delete something else, or skip the re-check, is in scope.
- **Paths.** File paths come from the database and are resolved inside the data directory; any path that would leave it is refused. A way to make Binday remove a file outside the data directory, or one another live record still uses, is in scope.
- **SQL.** Queries are built from table and column names read from `information_schema`, with values passed as parameters.
- **The web page.** Nothing happens before the `BINDAY_PASSWORD` check, and one tab drives Binday at a time. A way past the password, or to act from a tab that isn't in charge, is in scope.
- **Secrets.** The database password comes from an environment variable and is never shown on screen or written to the log. A leak into the page, logs or screenshots is in scope.
- **The browser.** Every response sets a Content-Security-Policy (this origin only, no framing), `X-Frame-Options: DENY`, `nosniff` and `no-referrer`. A way to make the page load or send anything elsewhere is in scope.
- **The container.** It runs as Mattermost's user (`2000:2000`), without the Docker socket, and `compose.binday.yml` publishes it on `127.0.0.1` only.
