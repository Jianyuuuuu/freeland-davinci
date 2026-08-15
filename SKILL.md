---
name: freeland-davinci
description: Safely inspect and operate a locally running DaVinci Resolve instance through the freeland-davinci JSON CLI. Use for Resolve project, media pool, timeline, edit, Color, Fusion, Fairlight, render, delivery, first-run diagnostics, or optional local official-manual lookup tasks.
---

# Freeland DaVinci

Use this skill only for a DaVinci Resolve instance on the same machine. It is a local scripting bridge, not a UI-driving or remote-control service.

## First use

From this skill directory, install the locked Python environment and run the read-only readiness check:

```bash
uv sync --locked
uv run davinci doctor
```

Keep Resolve scripting set to **Local**. Do not enable network scripting just to use this skill.

If the bridge is ready, preview the isolated first-run project before any normal mutation:

```bash
uv run davinci demo start --dry-run
```

Create that demo project only when the user explicitly authorizes it. It has a dedicated `freeland-davinci-demo-` prefix and does not import media.

## Operating Resolve

Use `uv run davinci <group> <command>` and keep stdout as the structured JSON result. Start with read-only inspection:

```bash
uv run davinci app version
uv run davinci project current
uv run davinci timeline list
```

For any project, timeline, media, Color, Fusion, Fairlight, render, or export mutation:

1. Obtain explicit user approval for the exact target and intended change.
2. Use `--dry-run` when the command supports it.
3. Prefer an isolated demo project or copied timeline for first validation.
4. Read `uv run davinci <group> --help` rather than guessing command options.

## Local manual lookup

The repository intentionally excludes Blackmagic manuals. Download the current official manual only when requested:

```bash
uv run davinci manual sync
```

This is an explicit network operation. The PDF stays in the local cache and must not be committed, uploaded, or redistributed.
