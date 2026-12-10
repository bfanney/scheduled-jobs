# Contributing to Scheduled Jobs

Issues and pull requests are welcome. Describe the behavior you observed, what you expected, your Fedora and GNOME versions, and whether you installed from source or an RPM. Remove commands, paths, logs, and screenshots that contain private data before posting them.

## Development

Scheduled Jobs uses Python 3, PyGObject, GTK 4, and libadwaita. The UI lives in `scheduled_jobs/app.py`; crontab parsing and preservation live in `scheduled_jobs/cron.py`; the independent execution and log writer live in `scheduled_jobs/runner.py`.

Run the focused suite from the repository root:

```sh
PYTHONPATH=. python3 -m unittest discover -s tests -v
```

Keep tests isolated from your real crontab and real scheduled jobs. Prefer temporary directories and mocked `crontab` calls. Do not run another person's jobs, including example report scripts, as a test.

Before opening a pull request, run the tests, `desktop-file-validate data/io.github.bfanney.ScheduledJobs.desktop`, and check that no private files or build output are staged. Explain user-visible changes and any limits of your verification. GitHub Actions runs tests and builds an RPM.

The project uses the MIT License. By contributing, you agree that your contribution can be distributed under that license.
