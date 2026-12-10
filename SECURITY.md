# Security

Scheduled Jobs executes commands as the current user. A person who can edit that user's crontab or Scheduled Jobs settings can cause commands to run with that user's privileges. Install packages only from sources you trust and review commands before saving or adopting jobs.

Run logs and job settings may contain secrets or private paths. Scheduled Jobs keeps them in the user's state directory with private permissions, but anyone with access to that account can read them. Redact logs and screenshots before sharing them in an issue.

If you discover a vulnerability, do not post exploit details or private data in a public issue. Use GitHub's private vulnerability reporting for this repository if it is enabled. Otherwise, open a minimal issue requesting a security contact without disclosing the details.

Security fixes are accepted for the latest source version. There is no supported Flatpak release at present; a sandbox permission override does not make the existing source build a functional Flatpak.
