# Publishing and releasing

The source tree is prepared for `https://github.com/bfanney/scheduled-jobs`. Do not add `dist/`, Python caches, local state, credentials, or a real crontab to Git.

1. Confirm that the GitHub repository URL in `data/io.github.bfanney.ScheduledJobs.metainfo.xml` points to the repository you intend to publish. Keep the Scheduled Jobs application ID stable for future releases.
2. Run `PYTHONPATH=. python3 -m unittest discover -s tests -q`, `desktop-file-validate data/io.github.bfanney.ScheduledJobs.desktop`, and `appstreamcli validate --no-net data/io.github.bfanney.ScheduledJobs.metainfo.xml`.
3. Before the first commit, choose a Git author email that you are comfortable showing publicly. GitHub's exact noreply address is available in account email settings. Review `git status --short` and `git diff --cached --stat` before the first push. The `.gitignore` excludes generated packages, but review the staged file list for private material.
4. Push source and let GitHub Actions run. Its jobs build RPM and AppImage artifacts from this source; old packages under `dist/` are not part of the repository or release.
5. Test the built RPM on a clean Fedora system. Test the AppImage `--check` and `--install` on Fedora and Ubuntu, then create a harmless cron job and user timer with each package. Close the GUI and confirm the scheduled runner still runs. Do not use a real report or email job as a release test.
6. Create a draft GitHub release for the version tag, attach the verified RPM, source RPM, and AppImage, and publish it only after reviewing the release notes and assets. GitHub Actions artifacts are build outputs, not a signed public release.

Scheduled Jobs currently has no Flatpak manifest or host integration. Do not advertise a Flatpak release until host crontab access, scheduled execution outside the GUI, and host service checks have been tested in that package.
