#!/bin/bash
# Run only on a disposable GitHub-hosted Mac. The tests change its active network service.
set -euo pipefail
[[ $(uname -s) == Darwin && ${RUNNER_ENVIRONMENT:-} == github-hosted ]] || {
  echo "Native acceptance requires a disposable GitHub-hosted Mac." >&2
  exit 2
}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SCRATCH=$(mktemp -d "$RUNNER_TEMP/clash-doctor.XXXXXX")
export DOCTOR_NATIVE_TEMP="$SCRATCH"
VOLUME="$SCRATCH/volume"
mkdir -p "$VOLUME"
case $(uname -m) in
  arm64) ;;
  *) echo "This acceptance fixture pins arm64 release binaries." >&2; exit 2 ;;
esac
fetch() {
  curl --fail --silent --show-error --location --retry 2 --connect-timeout 10 --max-time 120 "$1" -o "$2"
  echo "$3  $2" | shasum -a 256 -c -
}
fetch "https://github.com/MetaCubeX/mihomo/releases/download/v1.19.34/mihomo-darwin-arm64-v1.19.34.gz" "$SCRATCH/core.gz" 1a7a20eca63fbbaec90137717465bfde488d0db2a3a79b8fadebf9b2545b6e4c
gzip -dc "$SCRATCH/core.gz" > "$SCRATCH/mihomo"
chmod 755 "$SCRATCH/mihomo"
"$SCRATCH/mihomo" -v
fetch "https://github.com/clash-verge-rev/clash-verge-rev/releases/download/v2.5.10/Clash.Verge_2.5.10_aarch64.dmg" "$SCRATCH/verge.dmg" 40d4a7da4543d75f573a5cfcc31543b0b4bf7e02caa122a9ca50654859585839
hdiutil attach -readonly -nobrowse -mountpoint "$VOLUME" "$SCRATCH/verge.dmg" >/dev/null
trap 'hdiutil detach "$VOLUME" -quiet || true' EXIT
APP=$(find "$VOLUME" -maxdepth 1 -name '*.app' -print -quit)
ditto "$APP" "$SCRATCH/Clash Verge.app"
export DOCTOR_HELPER_INSTALLER=$(find "$SCRATCH/Clash Verge.app/Contents" -type f -name 'clash-verge-service-install' -print -quit)
test -x "$DOCTOR_HELPER_INSTALLER"
(
  export HOME="$SCRATCH/install-home"
  mkdir -p "$HOME"
  "$ROOT/install.sh"
  python3 "$HOME/.workbuddy/skills/clash-proxy-doctor/scripts/doctor.py" --help
  "$ROOT/install.sh" --bin
  "$HOME/.local/bin/clash-doctor" --help
  "$HOME/.local/bin/clash-bench" --help
  "$HOME/.local/bin/clash-fix" --help
  echo 'PASS 17 README fresh install, idempotent install and three commands'
)
python -B -u "$ROOT/tests/macos_acceptance.py"
