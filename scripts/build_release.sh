#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo_dir"
default_tag="$(date +%Y%m%d-%H%M%S)-$(git -c safe.directory="$repo_dir" rev-parse --short HEAD)"
release_tag=${1:-$default_tag}
if [[ ! "$release_tag" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$ ]]; then
  echo "Invalid Docker image tag: $release_tag" >&2
  exit 1
fi
output_parent=${2:-"$repo_dir/dist/releases"}
mkdir -p "$output_parent"
output_parent=$(cd "$output_parent" && pwd)
release_dir="$output_parent/linklens-$release_tag"
if [[ -e "$release_dir" ]]; then
  echo "Release directory already exists: $release_dir" >&2
  exit 1
fi
compose_plugin=$(docker info --format '{{range .ClientInfo.Plugins}}{{if eq .Name "compose"}}{{println .Path}}{{end}}{{end}}')
if [[ -z "$compose_plugin" || ! -x "$compose_plugin" ]]; then
  echo "Install the Linux Docker Compose plugin on the build machine first." >&2
  exit 1
fi

# Prepare the normal JADX distribution outside the tracked source files.
# An existing local distribution avoids downloading from GitHub.
jadx_dir="$repo_dir/deploy/vendor/jadx"
if [[ -n "${LINKLENS_JADX_DIST_DIR:-}" ]]; then
  if [[ ! -f "$LINKLENS_JADX_DIST_DIR/bin/jadx" ]]; then
    echo "JADX distribution must contain bin/jadx and lib/: $LINKLENS_JADX_DIST_DIR" >&2
    exit 1
  fi
  mkdir -p "$jadx_dir"
  cp -a "$LINKLENS_JADX_DIST_DIR/bin" "$LINKLENS_JADX_DIST_DIR/lib" "$jadx_dir/"
elif [[ ! -f "$jadx_dir/bin/jadx" ]]; then
  jadx_version=${LINKLENS_JADX_VERSION:-1.5.6}
  mkdir -p "$repo_dir/deploy/vendor"
  curl -fsSL --connect-timeout 15 --max-time 300 --retry 2 \
    "https://github.com/skylot/jadx/releases/download/v${jadx_version}/jadx-${jadx_version}.zip" \
    -o "$repo_dir/deploy/vendor/jadx.zip"
  unzip -q -o "$repo_dir/deploy/vendor/jadx.zip" -d "$jadx_dir"
fi

docker build --platform linux/amd64 -f deploy/Dockerfile.backend \
  -t "linklens-backend:$release_tag" .
docker build --platform linux/amd64 -f deploy/Dockerfile.web \
  -t "linklens-web:$release_tag" .

mkdir -p "$release_dir"
cp deploy/compose.yaml deploy/README.md "$release_dir/"
cp "$compose_plugin" "$release_dir/docker-compose-linux-x86_64"
sed "s/^LINKLENS_IMAGE_TAG=.*/LINKLENS_IMAGE_TAG=$release_tag/" \
  deploy/.env.example > "$release_dir/.env.example"
git -c safe.directory="$repo_dir" rev-parse HEAD > "$release_dir/source-commit.txt"
git -c safe.directory="$repo_dir" -c core.autocrlf=true -c core.safecrlf=false \
  status --porcelain=v1 > "$release_dir/source-changes.txt"
docker run --rm --network none --entrypoint python \
  "linklens-backend:$release_tag" -m pip freeze > "$release_dir/python-packages.txt"
docker image inspect "linklens-backend:$release_tag" "linklens-web:$release_tag" \
  > "$release_dir/images.json"
docker run --rm --network none --entrypoint /opt/jadx/bin/jadx \
  "linklens-backend:$release_tag" --version > "$release_dir/jadx-version.txt"
docker save -o "$release_dir/linklens-images.tar" \
  "linklens-backend:$release_tag" "linklens-web:$release_tag"
(cd "$release_dir" && sha256sum linklens-images.tar docker-compose-linux-x86_64 > SHA256SUMS)
tar -czf "$output_parent/linklens-$release_tag.tar.gz" \
  -C "$output_parent" "linklens-$release_tag"
echo "Release: $output_parent/linklens-$release_tag.tar.gz"
echo "No .env or local database is included. Configure .env on the server."
