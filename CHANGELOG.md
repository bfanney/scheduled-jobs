# Changelog

## 0.4.1 — 2026-12-11

- Restore toolbar and window icons on Fedora GNOME by selecting and requiring the Adwaita icon theme.
- Include the SVG icon loader in the AppImage and check that it can decode a window icon.

## 0.4.0 — 2026-12-10

- Add an AppImage build and optional user-level install with a fixed runner path.
- Show the AppImage install command when its runner is missing, then let users retry access checks.
- Replace the old calendar icon with a clock and play arrow.

## 0.3.0 — 2026-12-10

- Rename the app to Scheduled Jobs, including its executable, package, application ID, and repository.
- Move private job state and history to the new folder on first use.
- Continue managing previously created cron jobs and user timers through compatibility runner paths.

## 0.2.0 — 2026-12-10

- Add visual time and day controls to the systemd timer editor.
- Create and manage app-owned systemd user timers alongside cron jobs.
- Move app-managed jobs between schedulers after reviewing the destination schedule.
- Check cron and the systemd user manager independently so either can remain usable.

## 0.1.0 — initial public source

- Manage the current user's existing crontab and preserve unrelated lines.
- Create, name, edit, enable, disable, delete, and run jobs immediately.
- Edit schedules using raw cron expressions or a selection helper; preview the next two runs.
- Follow live output and keep private manual and adopted scheduled run history.
- Check crontab, runner, and `crond` access with guidance and a Try Again action.
- Provide a user-local installer and Fedora RPM packaging.
