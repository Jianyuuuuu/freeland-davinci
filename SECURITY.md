# Security Policy

## Supported versions

Security fixes are applied to the latest released version.

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability. Send a private report to the repository maintainer through the security contact configured on the public repository. Include a minimal reproduction, affected version, impact, and suggested mitigation when possible.

The project will acknowledge reports, assess scope, and coordinate disclosure before publishing a fix.

## Security boundaries

- The CLI talks only to the locally running Resolve scripting bridge; it does not run an HTTP server or transmit project data.
- Treat project names, media paths, metadata, and command output as potentially sensitive production data.
- Use Resolve's Local scripting setting unless a separately secured network deployment is required.
- Never commit credentials, media, project files, database backups, or personal machine paths.
