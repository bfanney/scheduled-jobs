# Scheduled Jobs

Scheduled Jobs is a GNOME app for the current user's cron jobs and systemd user timers. It uses Python, GTK 4, and libadwaita. It reads the existing crontab, lets you edit schedules, and shows live output when you run a job. Jobs managed by Scheduled Jobs can also keep logs from scheduled runs.

Download the Fedora 45 RPM or the x86_64 AppImage from the [latest release](https://github.com/bfanney/scheduled-jobs/releases/latest), or install from source. **There is no working Flatpak package yet.**

## What it does

- Lists existing cron jobs without changing them and timers created by this app. Create, name, edit, enable, disable, delete, and run jobs of either type.
- Offers a clear Cron or Systemd user timer choice for new jobs; you can use either scheduler or both.
- Moves app-managed jobs between cron and systemd user timers after you review the destination schedule and missed-run behavior. Adopt an existing cron entry first if you want to move it.
- Provides a raw cron expression and a selection helper for months, dates, weekdays, hours, and minutes.
- Shows the next two scheduled run times when the expression can be previewed.
- Follows output from Run now while a command is running and records its exit status.
- Records later scheduled runs after you explicitly adopt an existing job for logging. The app shows the replacement cron line before adoption.
- Checks cron, the systemd user manager, and the shared runner independently. A problem with one scheduler leaves the other usable. **Try again** repeats the checks; **How to fix** shows guidance for each remaining issue.

The GUI manages only the current user's crontab and systemd user timers created by this app. It does not manage system units, other users' jobs, or unrelated user units.

## Install the Fedora 45 RPM

Download [scheduled-jobs-0.4.1-1.fc45.noarch.rpm](https://github.com/bfanney/scheduled-jobs/releases/download/v0.4.1/scheduled-jobs-0.4.1-1.fc45.noarch.rpm) from the [v0.4.1 release](https://github.com/bfanney/scheduled-jobs/releases/tag/v0.4.1), then install it from the download directory:

```sh
sudo dnf install ./scheduled-jobs-0.4.1-1.fc45.noarch.rpm
```

Installing with `dnf` pulls in the required dependencies and replaces the old `cron-jobs` RPM. The RPM provides `/usr/bin/scheduled-jobs` and `/usr/libexec/scheduled-jobs-runner`. It keeps `/usr/libexec/cron-jobs-runner` for existing schedules. It does not edit your crontab. This release RPM is unsigned. The [source RPM](https://github.com/bfanney/scheduled-jobs/releases/download/v0.4.1/scheduled-jobs-0.4.1-1.fc45.src.rpm) is available on the same release page.

Open **Scheduled Jobs** from GNOME or run `scheduled-jobs`. If `crond` is installed but disabled, enable it separately with `sudo systemctl enable --now crond.service`. Scheduled Jobs reports when it cannot verify or access the service.

## Install the AppImage

Download `ScheduledJobs-0.4.1-x86_64.AppImage` from the [v0.4.1 release](https://github.com/bfanney/scheduled-jobs/releases/tag/v0.4.1). From the download directory, run:

```sh
chmod +x ScheduledJobs-0.4.1-x86_64.AppImage
./ScheduledJobs-0.4.1-x86_64.AppImage --check
./ScheduledJobs-0.4.1-x86_64.AppImage --install
```

The user-level installer copies the AppImage to `~/.local/opt/scheduled-jobs/ScheduledJobs.AppImage`, creates a GNOME launcher, and creates `~/.local/bin/scheduled-jobs-appimage-runner`. New cron jobs and user timers call this stable runner path, so an update can replace the AppImage without rewriting schedules. Run `--install` on each downloaded update. The app's **How to fix** message shows the install command if the runner is missing; **Try again** checks access again. The AppImage needs FUSE to start normally. If FUSE is unavailable, use the RPM or source install for dependable scheduled execution.

The AppImage shares job settings and history with the RPM and source install under `~/.local/state/scheduled-jobs`. Existing schedules continue to call their original runner path; keep that runner installed until you resave those jobs with the AppImage. Cron jobs still need host `cronie`, and systemd user timers still need the current user's systemd manager. The AppImage does not install or change either service.

## Install from source

On Fedora, install the runtime packages and run the user-local installer from this repository:

```sh
sudo dnf install python3 python3-gobject gtk4 libadwaita adwaita-icon-theme systemd
./install.sh
```

Install `cronie` if you want to create or manage cron jobs (`sudo dnf install cronie`). Systemd user timers do not require cronie. The RPM recommends cronie but does not require it.

Open **Scheduled Jobs** from GNOME or run `~/.local/bin/scheduled-jobs`. To build your own RPM, install `rpm-build`, `python3-rpm-macros`, `desktop-file-utils`, and `appstream`, then run `./packaging/build-rpm.sh`. The generated packages are under `dist/rpmbuild/`.

The source installer removes the old **Cron Jobs** launcher and executable, and keeps its runner paths as aliases so existing schedules still run. If you switch from the source installer to the RPM, remove the user-local `~/.local/share/applications/io.github.bfanney.ScheduledJobs.desktop` launcher and `~/.local/bin/scheduled-jobs` executable so the RPM takes precedence. Keep user-local runner aliases while any scheduled lines refer to them.

## Create and run jobs

Paste a complete Bash one-liner into the shell command field. For example:

```sh
cd "/home/you/Projects/example project" && source .venv/bin/activate && python task.py
```

Scheduled Jobs runs pasted one-liners with `/bin/bash -c`, so `cd`, `source`, and `&&` work. You can instead enter an executable and quoted arguments, plus optional working directory and virtual environment fields. Run now opens live output. For scheduled logging, new jobs use the independent runner automatically; existing jobs need individual adoption. Commands using cron's special `%` stdin syntax cannot be adopted or run through the app.

Cron follows the machine's schedule while it is running. A cron job missed while the computer is off is **not** run later. For a systemd user timer, **Run once after missed schedules** is on by default. It catches up once after the user manager starts, normally when you sign in; it does not resume a job stopped by shutdown. Before-login operation requires enabling user lingering separately. Existing past cron output cannot be recovered. The preview is unavailable for some advanced cron expressions, but those expressions remain unchanged when saved.

Systemd user timers offer Hourly, Daily, Weekly, Monthly, and Custom `OnCalendar` schedules. The timer editor has hour, minute, weekday, and day-of-month controls for simple schedules; changing a control updates `OnCalendar`. You can still edit that field directly for advanced schedules. Click **Preview next runs** to check the result. Cron and systemd use different schedule syntax. A move proposes a schedule only for simple calendar patterns in the local time zone; otherwise you must enter and review the destination schedule. Always review proposed run times, especially around daylight saving changes. Moving from a timer to cron removes missed-run catch-up. The job's command, name, and run history retain their identity after a move.

## Data and permissions

Job names, settings, backups, and run history live under `~/.local/state/scheduled-jobs/` with private permissions. On first use, the app moves existing state from `~/.local/state/crond-gtk/` into the new directory. If both directories already exist, it stops and asks you to resolve the conflict instead of hiding old history. Existing app-created user timers remain manageable under their original unit filenames until you remove them; new timers use `scheduled-jobs-` filenames. Logs can contain sensitive output and command arguments; review them before sharing. Completed logs are limited to 20 MiB per run and are pruned after 30 runs per job or 500 MiB total.

The app calls `crontab -l` and `crontab FILE` as your user, and uses only `systemctl --user` for systemd timers. App-created unit files are stored in `$XDG_CONFIG_HOME/systemd/user` (usually `~/.config/systemd/user`). It does not request administrator privileges. If PAM or cron access policy denies your account, use **How to fix** and verify `crontab -l` in a terminal. Crontab saves make a private backup and reject an edit if another program changed the crontab after it was loaded. Unrelated crontab lines are preserved. Timer edits also reject files changed outside the app.

The application ID is `io.github.bfanney.ScheduledJobs`. The previous desktop entry is removed by the source installer or RPM upgrade.

## Flatpak status

There is no supported Flatpak build or manifest. A Flatpak launch can check the host `crond` service with `flatpak-spawn --host` when permitted, but this source build does not provide the host integration needed to manage the host crontab or user timers. A permission override alone is not a complete fix. Use the user-local install or RPM for now.

## Development and publication

Run the tests without touching a real crontab:

```sh
PYTHONPATH=. python3 -m unittest discover -s tests -v
```

GitHub Actions runs the tests and builds the RPM and AppImage. To build the AppImage locally, install Podman or Docker and run `./packaging/build-appimage.sh`. See [CONTRIBUTING.md](CONTRIBUTING.md) for development guidance, [SECURITY.md](SECURITY.md) for reporting security issues, and [docs/RELEASING.md](docs/RELEASING.md) for release checks. The source and included icons are distributed under the [MIT License](LICENSE).
