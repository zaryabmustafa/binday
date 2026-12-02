# Building and contributing

## Run from source

```bash
python -m venv .venv
```
```bash
.venv/Scripts/python -m pip install -r requirements.txt
```
```bash
.venv/Scripts/python gui.py --demo
```

Then open http://127.0.0.1:8550. `--demo` uses made-up data and connects to nothing; without it Binday needs a password (`BINDAY_PASSWORD`) and the settings the container normally gets, so a real server is easiest through the image or the test server below. On macOS and Linux use `.venv/bin/python`.

| File | What it is |
|---|---|
| `app.py` | The engine (connect, scan, apply) and the command line |
| `gui.py` | The web app (Flet). UI only, no deletion logic |
| `Dockerfile`, `compose.binday.yml` | The image, and the compose file users add next to Mattermost's |
| `demo.py` | The synthetic server behind `--demo` |
| `test_app.py` | Self-check with fakes: `python test_app.py` |
| `testenv/` | A real Mattermost test server in Docker ([testenv/README.md](../testenv/README.md)) |
| `DESIGN.md`, `mockup/` | The design system and the approved screens |

## Test

```bash
.venv/Scripts/python test_app.py
```

Any change to how things are deleted should also pass against the real test server: reset, seed, `verify.py --pre`, purge, `verify.py --post`. See [testenv/README.md](../testenv/README.md).

## Build the image

```bash
docker build -t binday .
```

The image copies `mmctl` from the official Mattermost image (`MATTERMOST_VERSION` build argument), installs `requirements.txt` and runs `gui.py` as `2000:2000`, Mattermost's user. The test server below builds and runs it for you.

## Release

[`.github/workflows/image.yml`](../.github/workflows/image.yml) builds the image on every pull request, publishes `ghcr.io/zaryabmustafa/binday:edge` from `main`, and on a tag such as `v2.1.0` publishes `:2.1.0` and `:latest`. Bump `version` in `pyproject.toml` first. The first time, make the package public under the repository's Packages settings.

## Brand assets

The icon, logos, banners and social preview come from `assets/brand/make_brand.py`, and the README screenshots from `assets/readme/capture.py` (the demo in headless Edge or Chrome; set `BROWSER` if neither is found):

```bash
.venv/Scripts/python -m pip install pillow fonttools
```
```bash
.venv/Scripts/python assets/brand/make_brand.py
```
```bash
.venv/Scripts/python assets/readme/capture.py
```

Brand rules (name, mark, voice) are in [DESIGN.md](../DESIGN.md#brand).
