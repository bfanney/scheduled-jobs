#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
version=0.1.0
topdir=${RPM_TOPDIR:-"$root/dist/rpmbuild"}
mkdir -p "$topdir/SOURCES" "$topdir/SPECS" "$topdir/BUILD" "$topdir/RPMS" "$topdir/SRPMS" "$topdir/TMP"
(
    cd "$root"
    tar --exclude='__pycache__' --exclude='*.pyc' --exclude='.*' \
        --transform="s|^|cron-jobs-$version/|" \
        -czf "$topdir/SOURCES/cron-jobs-$version.tar.gz" \
        README.md LICENSE CHANGELOG.md CONTRIBUTING.md SECURITY.md docs \
        crond_gtk data install.sh packaging tests
)
cp "$root/packaging/cron-jobs.spec" "$topdir/SPECS/"
# rpmbuild runs generated shell scripts without quoting their paths. Use a
# temporary alias so checkout paths containing spaces still work.
build_alias=$(mktemp -d /tmp/cron-jobs-rpm.XXXXXX)
trap 'rm -f "$build_alias/tree"; rmdir "$build_alias"' EXIT
ln -s "$topdir" "$build_alias/tree"
rpmbuild --define "_topdir $build_alias/tree" \
    --define "_tmppath $build_alias/tree/TMP" \
    --define '_smp_build_ncpus 1' \
    -ba "$build_alias/tree/SPECS/cron-jobs.spec"
printf 'RPMs: %s/RPMS and %s/SRPMS\n' "$topdir" "$topdir"
