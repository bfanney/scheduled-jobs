Name:           scheduled-jobs
Version:        0.4.1
Release:        1%{?dist}
Summary:        GNOME application for cron jobs and systemd user timers
License:        MIT
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  python3-rpm-macros
BuildRequires:  desktop-file-utils
BuildRequires:  appstream
Requires:       python3
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Requires:       adwaita-icon-theme
Requires:       systemd
Recommends:     cronie
Obsoletes:      cron-jobs < 0.3.0

%description
Scheduled Jobs is a GTK 4 and libadwaita interface for the current user's crontab
and app-created systemd user timers. It can edit schedules, move managed jobs
between schedulers, run jobs immediately, and retain private run history.

%prep
%autosetup

%build

%install
install -d %{buildroot}%{python3_sitelib}/scheduled_jobs
install -m 0644 scheduled_jobs/*.py %{buildroot}%{python3_sitelib}/scheduled_jobs/
install -d %{buildroot}%{_bindir} %{buildroot}%{_libexecdir}
install -m 0755 packaging/scheduled-jobs %{buildroot}%{_bindir}/scheduled-jobs
install -m 0755 packaging/scheduled-jobs-runner %{buildroot}%{_libexecdir}/scheduled-jobs-runner
install -m 0755 packaging/cron-jobs-runner %{buildroot}%{_libexecdir}/cron-jobs-runner
install -d %{buildroot}%{_datadir}/applications
sed 's|@EXEC@|%{_bindir}/scheduled-jobs|' data/io.github.bfanney.ScheduledJobs.desktop > %{buildroot}%{_datadir}/applications/io.github.bfanney.ScheduledJobs.desktop
install -d %{buildroot}%{_datadir}/metainfo
install -m 0644 data/io.github.bfanney.ScheduledJobs.metainfo.xml %{buildroot}%{_datadir}/metainfo/
install -d %{buildroot}%{_datadir}/icons/hicolor/scalable/apps %{buildroot}%{_datadir}/icons/hicolor/symbolic/apps
install -m 0644 data/icons/hicolor/scalable/apps/io.github.bfanney.ScheduledJobs.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/
install -m 0644 data/icons/hicolor/symbolic/apps/io.github.bfanney.ScheduledJobs-symbolic.svg %{buildroot}%{_datadir}/icons/hicolor/symbolic/apps/

%check
PYTHONPATH=%{buildroot}%{python3_sitelib} /usr/bin/python3 -m unittest discover -s tests -q
desktop-file-validate %{buildroot}%{_datadir}/applications/io.github.bfanney.ScheduledJobs.desktop

%files
%license LICENSE
%doc README.md CHANGELOG.md
%{_bindir}/scheduled-jobs
%{_libexecdir}/scheduled-jobs-runner
%{_libexecdir}/cron-jobs-runner
%{python3_sitelib}/scheduled_jobs/
%{_datadir}/applications/io.github.bfanney.ScheduledJobs.desktop
%{_datadir}/metainfo/io.github.bfanney.ScheduledJobs.metainfo.xml
%{_datadir}/icons/hicolor/scalable/apps/io.github.bfanney.ScheduledJobs.svg
%{_datadir}/icons/hicolor/symbolic/apps/io.github.bfanney.ScheduledJobs-symbolic.svg

%changelog
* Fri Dec 11 2026 bfanney <4070712+bfanney@users.noreply.github.com> - 0.4.1-1
- Supply a complete icon theme and SVG loader for the GUI

* Thu Dec 10 2026 bfanney <4070712+bfanney@users.noreply.github.com> - 0.4.0-1
- Add a user-installable AppImage with a stable scheduled runner
- Replace the application icon with a clock and play design

* Thu Dec 10 2026 bfanney <4070712+bfanney@users.noreply.github.com> - 0.3.0-1
- Rename the application and preserve access to existing jobs and history

* Thu Dec 10 2026 bfanney <4070712+bfanney@users.noreply.github.com> - 0.2.0-1
- Release systemd user timers, migration, and schedule controls

* Thu Dec 10 2026 bfanney <4070712+bfanney@users.noreply.github.com> - 0.1.0-7
- Add time and day controls for systemd user timer schedules

* Thu Dec 10 2026 bfanney <4070712+bfanney@users.noreply.github.com> - 0.1.0-6
- Add app-managed systemd user timers and two-way migration

* Thu Dec 10 2026 bfanney <4070712+bfanney@users.noreply.github.com> - 0.1.0-5
- Add Try Again action for access checks and updated guidance

* Thu Dec 10 2026 bfanney <4070712+bfanney@users.noreply.github.com> - 0.1.0-4
- Check whether the host crond service exists and is enabled

* Thu Dec 10 2026 bfanney <4070712+bfanney@users.noreply.github.com> - 0.1.0-3
- Explain missing crontab and runner access in the application

* Thu Dec 10 2026 bfanney <4070712+bfanney@users.noreply.github.com> - 0.1.0-2
- Include MIT license and AppStream metadata
