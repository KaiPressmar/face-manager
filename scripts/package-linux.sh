#!/usr/bin/env bash
# Build an Ubuntu LTS amd64 desktop .deb and SHA-256; --check inspects an existing artifact.
set -Eeuo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
packaging_dir="$project_root/packaging/linux"
version="$(tr -d '[:space:]' < "$project_root/VERSION")"

if [[ "${1:-}" == "--check" && $# == 2 ]]; then
    exec python3 "$packaging_dir/bundle.py" check "$2" "$version"
fi
if (( $# )); then
    printf 'Usage: %s [--check PATH_TO_DEB]\n' "$0" >&2
    exit 2
fi

source /etc/os-release
if [[ "${ID:-}" != ubuntu || $(uname -m) != x86_64 ]]; then
    printf 'Build on the target Ubuntu LTS amd64 release with its default Python and GI packages.\n' >&2
    exit 1
fi
system_python=/usr/bin/python3
for command in "$system_python" npm dpkg-deb desktop-file-validate sha256sum; do
    command -v "$command" >/dev/null || { printf 'Missing build command: %s\n' "$command" >&2; exit 1; }
done
artifact="$("$system_python" "$packaging_dir/bundle.py" artifact "$VERSION_ID" "$version")"
depends="$("$system_python" "$packaging_dir/bundle.py" depends "$VERSION_ID")"

output_dir="${FACE_MANAGER_LINUX_OUTPUT_DIR:-$project_root/dist}"
umask 022
mkdir -p -- "$output_dir"
output_dir="$(cd -- "$output_dir" && pwd)"
work_dir="$(mktemp -d "${TMPDIR:-/tmp}/face-manager-linux.XXXXXXXX")"
trap 'rm -rf -- "$work_dir"' EXIT
staging="$work_dir/package"
app_dir="$staging/opt/face-manager"
vendor="$app_dir/vendor"
mkdir -p "$staging/DEBIAN" "$vendor"

# Build the frontend away from any running development server or other build.
cp "$project_root/"{VERSION,LICENSE} "$work_dir/"
mkdir "$work_dir/frontend"
cp -a "$project_root/frontend/"{index.html,package.json,package-lock.json,public,src,tsconfig.json,vite.config.js,license-notices.js,licenses} "$work_dir/frontend/"
npm --prefix "$work_dir/frontend" ci --no-audit --no-fund
npm --prefix "$work_dir/frontend" run build -- --outDir "$app_dir/frontend/dist"

"$system_python" -m venv "$work_dir/build-env"
python="$work_dir/build-env/bin/python"
# Keep this install in one resolver run so the Linux pins intersect the app's
# shared ranges. Only the GPU ORT distribution provides the Python module.
# Ignore old local wheels so hnswlib is rebuilt for portable x86-64.
HNSWLIB_NO_NATIVE=1 "$python" -m pip install --disable-pip-version-check --timeout 60 --no-cache-dir --no-compile --target "$vendor" \
    -r "$project_root/backend/requirements.txt" -r "$packaging_dir/requirements.txt"
# Console scripts point to the temporary build venv. The ONNX libraries also
# ship their own test and example models, which Face Manager does not use.
rm -rf -- "$vendor/bin" "$vendor/onnx/backend/test/data" "$vendor/onnxruntime/datasets"
find "$vendor" -name '*.onnx' -type f -delete

(
    cd "$project_root"
    find backend -maxdepth 1 -name '*.py' -type f -exec cp --parents -t "$app_dir" {} +
    find backend/{api,db,models,services} -name '*.py' -type f -exec cp --parents -t "$app_dir" {} +
    cp --parents backend/models/visual-assets/{mobilenet.onnx,mobilenet.json,LICENSE} "$app_dir"
)
install -m 0644 "$project_root/"{VERSION,CHANGELOG.md} "$app_dir/"
install -m 0644 "$packaging_dir/launch.py" "$app_dir/launch.py"
printf 'linux\n' > "$app_dir/BUILD_VARIANT"
doc_dir="$staging/usr/share/doc/face-manager"
install -Dm 0644 "$project_root/LICENSE" "$doc_dir/LICENSE"
install -Dm 0644 "$project_root/LICENSE" "$doc_dir/copyright"
install -Dm 0644 "$project_root/THIRD_PARTY_NOTICES.md" "$doc_dir/THIRD_PARTY_NOTICES.md"
"$system_python" "$packaging_dir/bundle.py" licenses "$vendor" "$doc_dir/third-party"
install -Dm 0755 "$packaging_dir/face-manager" "$staging/usr/bin/face-manager"
install -Dm 0644 "$packaging_dir/face-manager.desktop" "$staging/usr/share/applications/face-manager.desktop"
install -Dm 0644 "$project_root/packaging/windows/assets/face-manager-icon.svg" \
    "$staging/usr/share/icons/hicolor/scalable/apps/face-manager.svg"
"$system_python" "$packaging_dir/bundle.py" metainfo "$staging" "$version"
# Checkouts may be private. The package installs its read-only code as root,
# so application files and directories also need normal desktop-user access.
chmod -R a+rX "$app_dir"

desktop-file-validate "$staging/usr/share/applications/face-manager.desktop"
"$system_python" "$packaging_dir/bundle.py" manifest "$app_dir" "$version" "$VERSION_ID"
FACE_MANAGER_DATA_DIR="$work_dir/runtime-check-data" "$system_python" -IB "$app_dir/launch.py" --check-runtime

installed_size="$(du --apparent-size -sk "$staging" | cut -f1)"
cat > "$staging/DEBIAN/control" <<EOF
Package: face-manager
Version: $version
Architecture: amd64
Section: graphics
Priority: optional
Maintainer: Face Manager maintainers <KaiPressmar@users.noreply.github.com>
Installed-Size: $installed_size
Depends: $depends
Recommends: xwayland
Homepage: https://github.com/KaiPressmar/face-manager
Description: Face Manager organizes local photos by people and places
 Browse photos by person or place, compare similar photos, and organize
 images into albums. Face Manager can show photo locations and create maps
 for photo books. Your photos stay on your computer.
EOF

compression_level=10
if [[ "$VERSION_ID" == 22.04 ]]; then
    # Jammy's dpkg-deb accepts zstd but caps the level at 9.
    compression_level=9
fi
dpkg-deb --root-owner-group -Zzstd -z"$compression_level" --build "$staging" "$work_dir/$artifact"
"$system_python" "$packaging_dir/bundle.py" check "$work_dir/$artifact" "$version"
mv -- "$work_dir/$artifact" "$output_dir/$artifact"
(cd "$output_dir" && sha256sum "$artifact" > "$artifact.sha256")
printf 'Built %s\nSHA-256 %s\n' "$output_dir/$artifact" "$output_dir/$artifact.sha256"
