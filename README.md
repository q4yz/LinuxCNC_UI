# Kutter

<img src="frontend/public/kutter-mascot.webp" alt="Kutter: a penguin with safety goggles and an end mill on a sailing boat" width="260">

Kutter is a web-based operator interface for LinuxCNC machines and 3D printers. The backend wraps the LinuxCNC Python API and HAL for the machine connection and streams everything to a browser frontend — allowing online monitoring and providing all necessary features of a CNC controller: DRO, jogging, homing, program execution, macros and more.

![Dashboard](images/dashboard.png)

## Features

- **Web app** — accessible via HTTP, HTTPS or installed as an app (PWA); fully local use is possible
- **Manual control** — DRO with live position feedback, jogging of all axes and homing
- **Program execution** — upload, start, stop and pause NGC programs, including editing
- **NGC code viewer** — 3D toolpath rendering of the loaded program
- **Built-in editors** — for NGC files as well as machine configuration files
- **Camera support** — USB cameras and webcams can be integrated into the UI
- **Macros** — user-defined macros can be called from the UI and are added to it dynamically
- **Near real-time data** — 10 Hz telemetry over a WebSocket connection
- **REST API** — a typed OpenAPI contract for every machine action

![Configuration](images/configuration.png)

## Planned

- Finish the template generator
- Test heaters / thermistors (currently in progress)
- Add laser support
- Add plasma cutter support
- Unify the UI

## Challenges

- **JS to TS migration** — the initial version was written in JavaScript; I am currently converting it to TypeScript.
- **Keeping control over AI-generated code** — solved by adding more documentation and examples and keeping the prompts small, so every generated solution stays reviewable and maintainable.
- **PWA support over HTTPS on a local URL** — a PWA requires a secure context, which is impossible to get for a plain LAN address. A local root CA created with `mkcert` would work, but it would require every user to trust a random CA, and I wanted to keep plain HTTP available as well. Solution: a nginx reverse proxy that terminates HTTPS.
- **AI prefers dicts over strictly typed classes** — this caused problems with slow conversions during the mocking phase. Solution: gradually convert to dataclasses, as expected by the REST API, and apply design patterns like factories and mappers. In the beginning, with JavaScript and Python dicts, the only saving grace was the strictly enforced OpenAPI schema, which provided at least some typing.
- **HTTPS prevents webcams from being integrated into the UI** — secure pages cannot embed the camera streams directly. Solution: the cameras are now connected to the backend, which forwards the streams to the frontend.

## Install

**Easiest: a ready-made SD card image** for the BigTreeTech CB1 or a Raspberry Pi 3 / 4 / 400 / 5 (CM4 / CM5) with Armbian, a PREEMPT_RT kernel, LinuxCNC 2.9.4, the UI and the Remora HAL components: download it from the [latest image release](https://github.com/q4yz/LinuxCNC_UI-images/releases/latest) and flash it with balenaEtcher, Raspberry Pi Imager (*Use custom*) or Rufus (DD mode). Login `remora` / `remora`, UI at <http://remora.local>; change the passwords after the first login. The images are not yet tested on hardware. Details: [Installation](docs/getting-started/installation.md).

On your own LinuxCNC system, execute `install.sh`:

```bash
sudo ./install.sh                  # builds the checked-out commit on the board (needs ~2 GB RAM)
sudo ./install.sh --release        # latest GitHub release, prebuilt UI — for 1 GB boards (BTT CB1)
sudo ./install.sh --release v1.2.0 # a specific release
```

Any CI build (every branch, not only releases) installs over SSH with its prebuilt UI. Pass the URL of the run's `linuxcnc-ui-dist` artifact. The script clones the source when it is missing, checks out the commit the artifact was built from, and runs `install.sh` (first install) or `scripts/update.sh`. GitHub serves artifacts only with a token that can read the repo's Actions:

```bash
ssh pi@cb1 "GITHUB_TOKEN=<token> bash -s -- https://github.com/q4yz/LinuxCNC_UI/actions/runs/<run>/artifacts/<id>" < scripts/install_artifact.sh
```

This works for updates, which need no password. A first install (or `--full`) runs `sudo ./install.sh`, which needs a terminal for the password, so copy the script over first:

```bash
scp scripts/install_artifact.sh pi@cb1: && ssh -t pi@cb1 "GITHUB_TOKEN=<token> bash install_artifact.sh <artifact-url>"
```

Options: `--dir <checkout>` (default `~/LinuxCNC_UI`) and `--full` (re-run `install.sh` on an installed board, e.g. for new apt packages).

## Update

The System Update card has two buttons:

- **Build newest commit** — `git pull` on the current branch and build the UI on the board. For testing; `vite build` needs more RAM than a 1 GB board has.
- **Install latest release** — check out the latest release tag and download the UI CI prebuilt for it. Nothing is compiled on the board.

By hand: `scripts/update.sh --mode commit` or `scripts/update.sh --mode release [--tag v1.2.0]`, always as the normal user, never with `sudo`.

## Sending G-code from a slicer

The machine answers the OctoPrint API that slicers already support, so G-code can be sent over the network. Files land in `nc_files/` (in the program list), also while the machine is off.

- **OrcaSlicer / PrusaSlicer:** Printer → *Physical printer* / *Connection* → host type **OctoPrint**, hostname `http://<machine-ip>`. The API key can be anything (it is required but not checked). *Test* should answer "connected".
- **Cura:** install the **OctoPrint Connection** plugin from the Marketplace, then Printer → *Manage printers* → *Connect OctoPrint* → *Add* with the machine's IP, port 80, and any API key.

*Upload and print* (Orca) or *print after upload* (Cura) loads the file into LinuxCNC (while it runs). With **Settings → Slicer → Start prints sent from the slicer** switched on it also starts the print, like the Start button (the file's homing / levelling first); off by default, then nothing is ever started from the network.

## Releasing

Pushing a version tag runs the full CI. When it passes, CI publishes a GitHub Release with `linuxcnc-ui-dist.tar.gz` (the built `frontend/dist`) and its `.sha256` attached:

```bash
git tag v1.2.0
git push origin v1.2.0
```

A tag with a suffix (`v1.3.0-rc1`) becomes a prerelease. "Install latest release" skips prereleases; you can still install one with `--tag`.

Starting: if the machine is configured correctly, simply call

```bash
linuxcnc yourpath/machine.ini
```

## Architecture

Monorepo with two services:

```
Browser (Vue 3 SPA / PWA)
   │   REST  /api/v1/*          WebSocket 10 Hz telemetry
   ▼
FastAPI backend
   │   routers → services → mappers → DTOs
   ▼
Hardware abstraction layer
   ├── LinuxCNC Python API (NML status / command / error channels)
   ├── HAL pin & signal access
   └── Mock hardware layer (offline development on any OS)
```

| Folder | Purpose |
|--------|---------|
| `backend/` | FastAPI app: REST endpoints, 10 Hz WebSocket telemetry, hardware abstraction with automatic mock fallback, DTOs (frozen dataclasses) mapped through factories and mappers into Pydantic response models. |
| `frontend/` | Vue 3 + TypeScript SPA: Pinia stores, Tailwind CSS, Three.js toolpath viewer, CodeMirror editors, and a typed API client generated from the backend's OpenAPI schema. |
| `machine_config/` | Operator data — machine profiles and the live active configuration. |
| `nc_files/` | Uploaded NGC programs. |

The backend polls the machine over NML at 10 Hz, maps the raw status into typed DTOs, computes deltas and broadcasts them over the WebSocket so the frontend always renders near-real-time state with minimal traffic. Every machine action goes through the same typed REST contract the generated frontend client is built from, keeping both ends in sync by construction.

Both sides have their own test suites: `pytest` for the backend and `node --test` for the frontend.
