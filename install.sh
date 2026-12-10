#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
app_dir="$HOME/.local/share/cron-jobs"
bin_dir="$HOME/.local/bin"
apps_dir="$HOME/.local/share/applications"
icon_dir="$HOME/.local/share/icons/hicolor/scalable/apps"
symbolic_icon_dir="$HOME/.local/share/icons/hicolor/symbolic/apps"
mkdir -p "$app_dir" "$bin_dir" "$apps_dir" "$icon_dir" "$symbolic_icon_dir"
cp -R "$root/crond_gtk" "$app_dir/"
cp "$root/data/icons/hicolor/scalable/apps/io.github.bfanney.CronJobs.svg" "$icon_dir/"
cp "$root/data/icons/hicolor/symbolic/apps/io.github.bfanney.CronJobs-symbolic.svg" "$symbolic_icon_dir/"
cat > "$bin_dir/cron-jobs" <<'EOF'
#!/bin/sh
export PYTHONPATH="$HOME/.local/share/cron-jobs${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m crond_gtk.app "$@"
EOF
cat > "$bin_dir/cron-jobs-runner" <<'EOF'
#!/bin/sh
export PYTHONPATH="$HOME/.local/share/cron-jobs${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m crond_gtk.runner "$@"
EOF
# Existing crontabs can still call this runner without changing their entries.
cat > "$bin_dir/crond-gtk-runner" <<'EOF'
#!/bin/sh
exec "$HOME/.local/bin/cron-jobs-runner" "$@"
EOF
cat > "$bin_dir/crond-gtk" <<'EOF'
#!/bin/sh
exec "$HOME/.local/bin/cron-jobs" "$@"
EOF
chmod 755 "$bin_dir/cron-jobs" "$bin_dir/cron-jobs-runner" "$bin_dir/crond-gtk" "$bin_dir/crond-gtk-runner"
python3 - "$root/data/io.github.bfanney.CronJobs.desktop" "$apps_dir/io.github.bfanney.CronJobs.desktop" "$bin_dir/cron-jobs" <<'PY'
from pathlib import Path
import sys
Path(sys.argv[2]).write_text(Path(sys.argv[1]).read_text().replace('@EXEC@', sys.argv[3]))
PY
chmod 644 "$apps_dir/io.github.bfanney.CronJobs.desktop"
rm -f "$apps_dir/io.github.bfanney.CronDGtk.desktop" "$icon_dir/io.github.bfanney.CronDGtk.svg"
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$apps_dir" || true
fi
printf 'Installed Cron jobs. Open it from the GNOME app grid or run %s\n' "$bin_dir/cron-jobs"
