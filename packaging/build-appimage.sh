#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
version=$(sed -n 's/^Version:[[:space:]]*//p' "$root/packaging/scheduled-jobs.spec")
rm -rf "$root/AppDir" "$root/appimage-build"
if command -v podman >/dev/null 2>&1; then
    engine=podman
elif command -v docker >/dev/null 2>&1; then
    engine=docker
else
    echo 'Install Podman or Docker to build the AppImage.' >&2
    exit 1
fi
"$engine" run --rm --security-opt label=disable -e "APP_VERSION=$version" \
    -v "$root:/workspace" -w /workspace \
    docker.io/library/ubuntu:24.04 sh -ec '
        export DEBIAN_FRONTEND=noninteractive APPIMAGE_EXTRACT_AND_RUN=1
        apt-get update -qq
        apt-get install -y -qq curl python3 python3-venv python3-pip \
            patchelf fakeroot strace squashfs-tools desktop-file-utils \
            libgdk-pixbuf-2.0-dev gtk-update-icon-cache librsvg2-bin librsvg2-common file ca-certificates
        python3 -m venv /tmp/appimage-builder-venv
        /tmp/appimage-builder-venv/bin/pip install --quiet appimage-builder==1.0.2 packaging==21.3
        curl -fsSL -o /tmp/appimagetool.AppImage \
            https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage
        chmod +x /tmp/appimagetool.AppImage
        cp packaging/appimagetool-wrapper /tmp/appimagetool
        chmod +x /tmp/appimagetool
        export PATH="/tmp/appimage-builder-venv/bin:/tmp:$PATH"
        appimage-builder --recipe packaging/AppImageBuilder.yml
        mkdir -p dist/appimage
        mv "ScheduledJobs-${APP_VERSION}-x86_64.AppImage" dist/appimage/
        chmod 755 "dist/appimage/ScheduledJobs-${APP_VERSION}-x86_64.AppImage"
    '
