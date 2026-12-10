# Cron jobs

Cron jobs is a GNOME app for the current user's cron jobs. It uses Python, GTK 4, and libadwaita. It reads the existing crontab, lets you edit schedules, and shows live output when you run a job. Jobs managed by Cron jobs can also keep logs from scheduled runs.

Cron jobs is early public source. The supported installation paths are a user-local install and a Fedora RPM. **There is no working Flatpak package yet.**

## What it does

- Lists existing jobs without changing them. Create, name, edit, enable, disable, delete, and run jobs.
- Provides a raw cron expression and a selection helper for months, dates, weekdays, hours, and minutes.
- Shows the next two scheduled run times when the expression can be previewed.
- Follows Run now output while a command is running and records its exit status.
- Records later scheduled runs after you explicitly adopt an existing job for logging. The app shows the replacement cron line before adoption.
- Checks crontab access, the runner, and `crond.service`. **Try again** repeats the checks; **How to fix** shows guidance for each remaining issue.

The GUI only manages the current user's crontab. It does not manage system cron files or other users' jobs.

## Install on Fedora

Install the runtime packages, then run the user-local installer from this repository:

```sh
sudo dnf install python3 python3-gobject gtk4 libadwaita cronie
./install.sh
```

Open **Cron jobs** from GNOME or run `~/.local/bin/cron-jobs`. The installer does not change your crontab. If `crond` is installed but disabled, enable it separately with `sudo systemctl enable --now crond.service`. Cron jobs reports when it cannot verify or access the service.

To build an RPM instead:

```sh
sudo dnf install rpm-build python3-rpm-macros desktop-file-utils appstream
./packaging/build-rpm.sh
```

The generated RPMs are under `dist/rpmbuild/RPMS/noarch/` and `dist/rpmbuild/SRPMS/`. Inspect a binary package with `rpm -qpl dist/rpmbuild/RPMS/noarch/cron-jobs-*.rpm` before installing it. The RPM installs `/usr/bin/cron-jobs` and `/usr/libexec/cron-jobs-runner`. It does not edit the crontab at installation time.

If you previously used `./install.sh`, remove the older `~/.local/share/applications/io.github.bfanney.CronJobs.desktop` launcher before relying on the RPM launcher. Keep the old user-local runner while any cron lines still refer to it, or edit those jobs in the app to use the packaged runner. The previous `crond-gtk` launchers remain as user-local compatibility aliases.

## Create and run jobs

Paste a complete Bash one-liner into the shell command field. For example:

```sh
cd "/home/you/Projects/example project" && source .venv/bin/activate && python task.py
```

Cron jobs runs pasted one-liners with `/bin/bash -c`, so `cd`, `source`, and `&&` work. You can instead enter an executable and quoted arguments, plus optional working directory and virtual environment fields. Run now opens live output. For scheduled logging, new jobs use the independent runner automatically; existing jobs need individual adoption. Commands using cron's special `%` stdin syntax cannot be adopted or run through the app.

Cron follows the machine's schedule while it is running. A job missed while the computer is off is **not** run later by this app, and a job stopped by shutdown does not resume. Existing past cron output cannot be recovered. The preview is unavailable for some advanced cron expressions, but those expressions remain unchanged when saved.

## Data and permissions

Job names, settings, backups, and run history live under `~/.local/state/crond-gtk/` with private permissions. The state directory retains its original name so existing jobs and history survive the app rename. Logs can contain sensitive output and command arguments; review them before sharing. Completed logs are limited to 20 MiB per run and are pruned after 30 runs per job or 500 MiB total.

The app calls `crontab -l` and `crontab FILE` as your user. It does not request administrator privileges. If PAM or cron access policy denies your account, use **How to fix** and verify `crontab -l` in a terminal. Crontab saves make a private backup and reject an edit if another program changed the crontab after it was loaded. Unrelated crontab lines are preserved.

The application ID is `io.github.bfanney.CronJobs` for compatibility with installed launchers and existing state.

## Flatpak status

There is no supported Flatpak build or manifest. A Flatpak launch can check the host `crond` service with `flatpak-spawn --host` when permitted, but this source build does not provide the host integration needed to manage the host crontab or run scheduled jobs. A permission override alone is not a complete fix. Use the user-local install or RPM for now.

## Development and publication

Run the tests without touching a real crontab:

```sh
PYTHONPATH=. python3 -m unittest discover -s tests -v
```

GitHub Actions runs the tests and builds an RPM. See [CONTRIBUTING.md](CONTRIBUTING.md) for development guidance, [SECURITY.md](SECURITY.md) for reporting security issues, and [docs/RELEASING.md](docs/RELEASING.md) for the first GitHub publication and release checks. The source and included icons are distributed under the [MIT License](LICENSE).
