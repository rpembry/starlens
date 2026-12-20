#!/bin/sh
# Run from a reviewed checkout on a Linux system with user systemd and uv.
set -eu
umask 077
root=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)
base=$HOME/.local/opt/starlens
cfg=$HOME/.config/starlens
units=$HOME/.config/systemd/user
if [ ! -s "$cfg/cloudflare.json" ] && [ ! -s "$cfg/token" ]; then
    echo "Configure Cloudflare Access or run the pairing CLI first." >&2
    exit 1
fi
mkdir -p "$base" "$units" "$HOME/.local/bin" "$HOME/.local/share/starlens"
dest=$(mktemp -d "$base/release.XXXXXXXX")
cp "$root/server/uv.lock" "$root/server/pyproject.toml" "$dest/"
mkdir "$dest/starlens"
cp "$root"/server/starlens/*.py "$dest/starlens/"
cp -r "$root/server/starlens/web" "$dest/starlens/"
cd "$dest"
uv sync --frozen --no-dev --python 3.13
.venv/bin/python -c 'from starlens import mcp_server, receive, remote'
ln -s "$dest" "$dest.link"
mv -Tf "$dest.link" "$base/current"
cat > "$HOME/.local/bin/starlens-mcp" <<'LAUNCH'
#!/bin/sh
set -eu
umask 077
cd "$HOME/.local/opt/starlens/current"
if [ -f "$HOME/.config/starlens/codex-wake" ] && [ "$#" -eq 0 ]; then
    set -- --codex-wake
fi
exec .venv/bin/python -m starlens.mcp_server --data "$HOME/.local/share/starlens" "$@"
LAUNCH
chmod 700 "$HOME/.local/bin/starlens-mcp"
cat > "$HOME/.local/bin/starlens-notify" <<'LAUNCH'
#!/bin/sh
set -eu
umask 077
cd "$HOME/.local/opt/starlens/current"
exec .venv/bin/python -E -s -S -m starlens.notify --data "$HOME/.local/share/starlens"
LAUNCH
chmod 700 "$HOME/.local/bin/starlens-notify"
set -- starlens-receive.service
if [ -s "$cfg/setup.json" ]; then set -- "$@" starlens-remote.service; fi
for unit in "$@"; do install -m 644 "$root/deploy/$unit" "$units/$unit"; done
systemctl --user daemon-reload
systemctl --user enable "$@"
systemctl --user restart "$@"
sleep 2
for unit in "$@"; do systemctl --user is-active "$unit"; done
printf 'Installed %s\n' "$dest"
