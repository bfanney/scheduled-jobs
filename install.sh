#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
app_dir="$HOME/.local/share/scheduled-jobs"
old_app_dir="$HOME/.local/share/cron-jobs"
bin_dir="$HOME/.local/bin"
apps_dir="$HOME/.local/share/applications"
icon_dir="$HOME/.local/share/icons/hicolor/scalable/apps"
symbolic_icon_dir="$HOME/.local/share/icons/hicolor/symbolic/apps"
mkdir -p "$app_dir" "$bin_dir" "$apps_dir" "$icon_dir" "$symbolic_icon_dir"
cp -R "$root/scheduled_jobs" "$app_dir/"
cp "$root/data/icons/hicolor/scalable/apps/io.github.bfanney.ScheduledJobs.svg" "$icon_dir/"
cp "$root/data/icons/hicolor/symbolic/apps/io.github.bfanney.ScheduledJobs-symbolic.svg" "$symbolic_icon_dir/"
cat > "$bin_dir/scheduled-jobs" <<'EOF'
#!/bin/sh
export PYTHONPATH="$HOME/.local/share/scheduled-jobs${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m scheduled_jobs.app "$@"
EOF
cat > "$bin_dir/scheduled-jobs-runner" <<'EOF'
#!/bin/sh
export PYTHONPATH="$HOME/.local/share/scheduled-jobs${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m scheduled_jobs.runner "$@"
EOF
# Existing cron lines and timer units can still call the old runner paths.
cat > "$bin_dir/cron-jobs-runner" <<'EOF'
#!/bin/sh
exec "$HOME/.local/bin/scheduled-jobs-runner" "$@"
EOF
cat > "$bin_dir/crond-gtk-runner" <<'EOF'
#!/bin/sh
exec "$HOME/.local/bin/scheduled-jobs-runner" "$@"
EOF
chmod 755 "$bin_dir/scheduled-jobs" "$bin_dir/scheduled-jobs-runner" "$bin_dir/cron-jobs-runner" "$bin_dir/crond-gtk-runner"
# Existing schedules now use the new runner before private state is moved.
PYTHONPATH="$app_dir${PYTHONPATH:+:$PYTHONPATH}" /usr/bin/python3 -c 'from scheduled_jobs import runner; runner.state_dir()'
python3 - "$root/data/io.github.bfanney.ScheduledJobs.desktop" "$apps_dir/io.github.bfanney.ScheduledJobs.desktop" "$bin_dir/scheduled-jobs" "$icon_dir/io.github.bfanney.ScheduledJobs.svg" <<'PY'
from pathlib import Path
import sys
Path(sys.argv[2]).write_text(
    Path(sys.argv[1]).read_text()
    .replace('@EXEC@', sys.argv[3])
    .replace('Icon=io.github.bfanney.ScheduledJobs', f'Icon={sys.argv[4]}')
)
PY
chmod 644 "$apps_dir/io.github.bfanney.ScheduledJobs.desktop"
rm -f "$bin_dir/cron-jobs" "$bin_dir/crond-gtk"
rm -f "$apps_dir/io.github.bfanney.CronJobs.desktop" "$apps_dir/io.github.bfanney.CronDGtk.desktop"
rm -f "$icon_dir/io.github.bfanney.CronJobs.svg" "$symbolic_icon_dir/io.github.bfanney.CronJobs-symbolic.svg" "$icon_dir/io.github.bfanney.CronDGtk.svg"
if [ -d "$old_app_dir" ] && [ ! -L "$old_app_dir" ]; then
    rm -rf "$old_app_dir/crond_gtk"
    rmdir "$old_app_dir" 2>/dev/null || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$apps_dir" || true
fi
printf 'Installed Scheduled Jobs. Open it from the GNOME app grid or run %s\n' "$bin_dir/scheduled-jobs"
