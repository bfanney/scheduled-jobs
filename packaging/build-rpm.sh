#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
version=0.1.0
topdir=${RPM_TOPDIR:-"$root/dist/rpmbuild"}
mkdir -p "$topdir/SOURCES" "$topdir/SPECS" "$topdir/BUILD" "$topdir/RPMS" "$topdir/SRPMS"
(
    cd "$root"
    tar --exclude='__pycache__' --exclude='*.pyc' --exclude='.*' \
        --transform="s|^|cron-jobs-$version/|" \
        -czf "$topdir/SOURCES/cron-jobs-$version.tar.gz" \
        README.md LICENSE CHANGELOG.md CONTRIBUTING.md SECURITY.md docs \
        crond_gtk data install.sh packaging tests
)
cp "$root/packaging/cron-jobs.spec" "$topdir/SPECS/"
rpmbuild --define "_topdir $topdir" -ba "$topdir/SPECS/cron-jobs.spec"
printf 'RPMs: %s/RPMS and %s/SRPMS\n' "$topdir" "$topdir"
