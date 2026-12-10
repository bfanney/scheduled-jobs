#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
version=$(sed -n 's/^Version:[[:space:]]*//p' "$root/packaging/scheduled-jobs.spec")
topdir=${RPM_TOPDIR:-"$root/dist/rpmbuild"}
mkdir -p "$topdir/SOURCES" "$topdir/SPECS" "$topdir/BUILD" "$topdir/RPMS" "$topdir/SRPMS" "$topdir/TMP"
(
    cd "$root"
    tar --exclude='__pycache__' --exclude='*.pyc' --exclude='.*' \
        --transform="s|^|scheduled-jobs-$version/|" \
        -czf "$topdir/SOURCES/scheduled-jobs-$version.tar.gz" \
        README.md LICENSE CHANGELOG.md CONTRIBUTING.md SECURITY.md docs \
        scheduled_jobs data install.sh packaging tests
)
cp "$root/packaging/scheduled-jobs.spec" "$topdir/SPECS/"
# rpmbuild runs generated shell scripts without quoting their paths. Use a
# temporary alias so checkout paths containing spaces still work.
build_alias=$(mktemp -d /tmp/scheduled-jobs-rpm.XXXXXX)
trap 'rm -f "$build_alias/tree"; rmdir "$build_alias"' EXIT
ln -s "$topdir" "$build_alias/tree"
rpmbuild --define "_topdir $build_alias/tree" \
    --define "_tmppath $build_alias/tree/TMP" \
    --define '_smp_build_ncpus 1' \
    -ba "$build_alias/tree/SPECS/scheduled-jobs.spec"
printf 'RPMs: %s/RPMS and %s/SRPMS\n' "$topdir" "$topdir"
