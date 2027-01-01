# Third-Party Notices

This repository includes original first-party code and documentation alongside
bundled open-source font assets and references to third-party open-source
libraries installed at build or runtime. All third-party components retain
their respective copyright notices and licences.

---

## 1. Bundled Font Software (SIL Open Font License 1.1)

The self-hosted WOFF2 font binaries in `web/src/assets/fonts/` are bundled into
the frontend build and are licensed separately under the **SIL Open Font
License, Version 1.1 (`OFL-1.1`)**. The full verbatim licence text is located at
[`web/src/assets/fonts/OFL-1.1.txt`](web/src/assets/fonts/OFL-1.1.txt).

| Font Family | Bundled Files | Upstream Source | Copyright Notice | Licence |
| --- | --- | --- | --- | --- |
| **Space Grotesk** (Variable 300–700) | `space-grotesk-latin-wght-normal.woff2`, `space-grotesk-latin-ext-wght-normal.woff2` | `@fontsource-variable/space-grotesk@6.0.2` (from [floriankarsten/space-grotesk](https://github.com/floriankarsten/space-grotesk)) | Copyright 2020 The Space Grotesk Project Authors | SIL OFL 1.1 |
| **Space Mono** (400, 700) | `space-mono-400-normal-latin.woff2`, `space-mono-400-normal-latin-ext.woff2`, `space-mono-700-normal-latin.woff2`, `space-mono-700-normal-latin-ext.woff2` | [googlefonts/spacemono](https://github.com/googlefonts/spacemono) | Copyright 2016 The Space Mono Project Authors | SIL OFL 1.1 |
| **Fraunces** (Variable Italic 500–700) | `fraunces-500-700-italic-latin.woff2`, `fraunces-500-700-italic-latin-ext.woff2` | [undercasetype/Fraunces](https://github.com/undercasetype/Fraunces) | Copyright 2018 The Fraunces Project Authors | SIL OFL 1.1 |

> Note: Club kit shirt SVGs in `web/public/static/assets/kits/` (`43` files) are
> original procedural geometric SVGs authored for this project and contain no
> Premier League badges, club crests, or third-party sponsor trademarks.

---

## 2. Python Dependencies (`requirements.txt` & `requirements-dev.txt`)

Python dependencies are not vendored in this repository and are installed by
the user via `pip`.

### Direct Runtime Dependencies (`requirements.txt`)
| Package | Licence | Attribution / Notes |
| --- | --- | --- |
| `fastapi` | MIT | Web framework |
| `uvicorn` | BSD-3-Clause | ASGI server |
| `sqlalchemy` | MIT | ORM and database engine |
| `pydantic` | MIT | Data validation |
| `pydantic-settings` | MIT | Settings management |
| `requests` | Apache-2.0 | HTTP client — Apache-2.0 NOTICE applies on redistribution |
| `numpy` | BSD-3-Clause | Numerical arrays |
| `pandas` | BSD-3-Clause | Tabular data manipulation |
| `scipy` | BSD-3-Clause | Scientific utilities |
| `scikit-learn` | BSD-3-Clause | ML utilities / calibration helpers |
| `lightgbm` | MIT | Gradient-boosted tree inference interface |
| `ortools` | Apache-2.0 | Google OR-Tools MILP solver — Apache-2.0 NOTICE applies on redistribution |
| `joblib` | BSD-3-Clause | Serialization utilities |
| `python-dotenv` | BSD-3-Clause | Optional `.env` helper |
| `apscheduler` | MIT | Optional scheduling library |

### Notable Transitive & Optional Python Dependencies
| Package | Licence | Attribution / Notes |
| --- | --- | --- |
| `absl-py` (transitive via `ortools`) | Apache-2.0 | Apache-2.0 attribution applies |
| `tzdata` (transitive via `pandas`) | Apache-2.0 | Apache-2.0 attribution applies |
| `certifi` (transitive via `requests`) | MPL-2.0 | Mozilla Public License 2.0 (weak file-level copyleft; unmodified package used dynamically) |
| `starlette`, `click`, `h11`, `anyio`, `typing-extensions` | MIT / BSD-3-Clause / PSF-2.0 | Core ASGI / FastAPI stack |
| `psycopg2-binary` (commented / optional in `requirements.txt`) | LGPL-3.0-or-later | Not installed by default; if enabled for PostgreSQL deployments, comply with LGPL-3.0 distribution obligations |

### Development & Test Dependencies (`requirements-dev.txt`)
| Package | Licence | Notes |
| --- | --- | --- |
| `pytest` | MIT | Test runner |
| `httpx` | BSD-3-Clause | FastAPI `TestClient` transport |
| `xgboost` | Apache-2.0 | Optional offline training / experimentation only; not imported at runtime |

---

## 3. Frontend JavaScript / TypeScript Dependencies (`web/package.json`)

Frontend dependencies are not vendored in this repository and are installed via
`npm ci` from `web/package-lock.json`. An audit of all `334` resolved packages
confirmed zero GPL, AGPL, LGPL, SSPL, or proprietary packages.

### Direct Runtime Dependencies
| Package | Licence |
| --- | --- |
| `react`, `react-dom` | MIT |
| `@tanstack/react-query` | MIT |
| `@radix-ui/react-dialog`, `@radix-ui/react-tabs`, `@radix-ui/react-tooltip` | MIT |
| `zod` | MIT |
| `clsx`, `tailwind-merge` | MIT |
| `lucide-react` | ISC |

### Notable Development / Build-Time Dependencies
| Package | Licence | Notes |
| --- | --- | --- |
| `vite`, `@vitejs/plugin-react`, `vitest`, `tailwindcss`, `@tailwindcss/vite`, `@testing-library/react`, `eslint`, `openapi-typescript` | MIT | Build, lint, typegen, and unit testing |
| `typescript`, `@playwright/test` | Apache-2.0 | Compiler and end-to-end test runner |
| `lightningcss` (transitive via Tailwind CSS v4) | MPL-2.0 | Build-time CSS bundler only; not shipped in runtime JS |
| `caniuse-lite` (transitive via build tooling) | CC-BY-4.0 | Build-time browser-support database only |

---

## 4. Docker Runtime Base Image & System Libraries (`Dockerfile`)

This repository distributes a `Dockerfile` recipe rather than prebuilt
container images. When built locally:

- **Frontend build stage:** `node:22-slim` (Debian-based).
- **Backend runtime stage:** `python:3.11-slim` (Debian-based), installing
  `libgomp1` via `apt-get` to satisfy LightGBM's OpenMP shared-library
  dependency. `libgomp1` is distributed under the **GNU General Public License
  v3.0 or later with the GCC Runtime Library Exception 3.1
  (`GPL-3.0-or-later WITH GCC-exception-3.1`)**. Anyone redistributing compiled
  container images built from `Dockerfile` is responsible for complying with
  Debian and upstream OS package notices.
