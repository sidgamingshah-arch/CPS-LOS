# Offline / air-gapped install (bank server)

The platform installs with **no internet access on the target server** using a
pre-built **wheelhouse** (every Python dependency, pinned). All Python libraries
are captured in [`requirements.lock.txt`](requirements.lock.txt) (runtime + all
optional backends: PostgreSQL, Opik, Anthropic, Azure).

## 1. On an internet-connected BUILD host

The build host must match the target server's **OS, CPU architecture and Python
version** (3.11), because some wheels contain compiled C extensions.

```bash
git clone <repo> cam && cd cam/cam-platform
bash deploy/build-offline-kit.sh          # -> deploy/wheelhouse/ (all dependency wheels + the cam-platform wheel)
# (optional) build the web UI so the gateway can serve it at :8080
cd frontend && npm ci && npm run build && cd ..
```

Transfer to the server: this repository **plus** `deploy/wheelhouse/` (and, if you
built it, `frontend/dist/`).

## 2. On the air-gapped SERVER (no internet)

Install into `/opt/cam/cam-platform`, owned by the service's user `cam`: the unit that
section 3 installs runs it from there. The host setup comes first, as in
[DEPLOYMENT.md](../docs/DEPLOYMENT.md) section 2: the user, `/opt/cam`, and the copy and
its owner. Then the venv and pip steps run as `cam`, with absolute paths.

```bash
sudo useradd --system --home /opt/cam --shell /usr/sbin/nologin cam
sudo install -d -o cam -g cam -m 0755 /opt/cam
# the transferred tree, deploy/wheelhouse/ in it, without any trial data (.data*),
# .venv or node_modules: section 1's UI build leaves frontend/node_modules, which the
# server does not need. rsync may need installing from the server's own package
# sources; where it cannot be, remove frontend/node_modules from the transferred
# tree before the copy, since the server never needs it. cp -r is only for a tree
# that holds none of .data*, .venv and frontend/node_modules, such as a fresh clone:
# make install, ./start-linux.sh, make stack, make frontend, npm ci and npm install
# each leave one of them
sudo rsync -a --exclude='/.data*' --exclude='/.venv' --exclude='node_modules' cam-platform/ /opt/cam/cam-platform/
sudo chown -R cam:cam /opt/cam/cam-platform
sudo -u cam python3 -m venv /opt/cam/cam-platform/.venv
# install the platform + every dependency from the local wheelhouse ONLY (no network)
sudo -u cam /opt/cam/cam-platform/.venv/bin/pip install --no-index --find-links /opt/cam/cam-platform/deploy/wheelhouse cam-platform
#   add backends you use, still offline, e.g.:
sudo -u cam /opt/cam/cam-platform/.venv/bin/pip install --no-index --find-links /opt/cam/cam-platform/deploy/wheelhouse "cam-platform[postgres,opik]"
```

`--no-index` guarantees pip never reaches out to the internet; everything is
resolved from your vetted wheelhouse.

## 3. Configure and run

```bash
sudo mkdir -p /etc/cam
sudo cp /opt/cam/cam-platform/deploy/systemd/cam-platform.env.example /etc/cam/cam-platform.env
sudo chmod 600 /etc/cam/cam-platform.env         # holds secrets
sudo "$EDITOR" /etc/cam/cam-platform.env         # set CAM_JWT_SECRET, CAM_DB_URL, provider keys, (optional) CAM_OPIK_*
sudo cp /opt/cam/cam-platform/deploy/systemd/cam-platform.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now cam-platform
```

The data lives in `/var/lib/cam`, the `CAM_DATA_DIR` the env file sets: uploaded
documents and their text (unless Azure Blob Storage holds them), the industry
library, the repository drop directory, each service's log, and a SQLite database
per service when `CAM_DB_URL` is left out. systemd creates that directory, owned by
the user the unit runs as, before the service starts (`StateDirectory=cam` in the
unit), so there is nothing to create by hand. `StateDirectory=` takes a name under
`/var/lib`; for a folder elsewhere, see the comment above it in the unit.

**An install made before this release** kept its data in
`/opt/cam/cam-platform/.data-dev`, and the service refuses to start until that data
is moved: follow the upgrade note in [DEPLOYMENT.md](../docs/DEPLOYMENT.md#configuration--operations)
(the Upgrade item).

See [DEPLOYMENT.md](../docs/DEPLOYMENT.md) for the systemd/Windows-service details
and the **security checklist**.

## Notes

- **Supply-chain integrity.** Installing from your own wheelhouse with `--no-index`
  means only the files you vetted are used. For stricter control, generate a
  hash-pinned lock on the build host (`pip install pip-tools && pip-compile
  --generate-hashes`) and install with `pip install --require-hashes`.
- **No new libraries at runtime.** The services import only what is in the lock;
  nothing is fetched at run time. Optional backends stay dormant until configured.
- **Frontend.** If you cannot run Node on the build host, the API still runs
  headless; ship a `frontend/dist/` built elsewhere and point `CAM_FRONTEND_DIST`
  at it (or serve it from any static host).
