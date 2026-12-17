# Security and private reports

Please report security concerns through [GitHub private vulnerability reporting](https://github.com/Aniket-pd/sift/security/advisories/new) when available. If the private form is unavailable, open a public issue asking the maintainer for a private contact channel. Leave sensitive details out of the public issue. Include the version and operating system in private reports and use synthetic reproductions.

Sift is a command wrapper. Only run programs you trust. It does not isolate child processes, redact output or encrypt local files. Avoid running secret-printing commands. The archive, local dashboard, handoff, history, panel URL and terminal output may contain private information. Do not attach them to public issues. See [storage and cleanup](docs/guide.md#privacy-and-cleanup).

The optional macOS helper uses local permissions for specific features. Review the [guide](docs/guide.md) before enabling them. The log preview and retrieval commands work without these permissions.
