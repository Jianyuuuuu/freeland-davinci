# freeland-davinci

Give an AI agent a safe pair of hands in DaVinci Resolve.

`freeland-davinci` lets agents inspect a locally running Resolve instance, prepare repeatable editing work, and carry out explicitly approved operations through Blackmagic Design's documented scripting API. It returns structured JSON, so an agent can reason from the actual project rather than guessing from a screen.

> This project is independent and is not affiliated with or endorsed by Blackmagic Design.

## What an agent can help you do

### Start safely, even on a new machine

Before touching a production project, an agent can check whether Resolve is available, whether Local scripting is configured, and whether a project is open. It can also preview a disposable demo project—useful for a first-run screenshot or a quick confidence check.

```bash
uv run davinci doctor
uv run davinci demo start --dry-run
```

### Turn a folder of rushes into an edit-ready plan

Ask an agent to prepare a review-cut workspace: preview importing footage into a named bin and creating a named timeline before it changes anything in Resolve.

```bash
uv run davinci media import /absolute/path/to/rushes --bin "Interview selects" --dry-run
uv run davinci timeline create "Client review v1" --fps 24 --dry-run
```

### Let the agent understand the cut before it suggests a change

An agent can read the current project, timeline, tracks, media pool, render queue, and storage first. That makes prompts like “what is ready for review?” or “what still needs delivery?” grounded in the actual project state.

```bash
uv run davinci project current
uv run davinci timeline current
uv run davinci timeline tracks
uv run davinci render job list
```

### Make technical Resolve work repeatable

The CLI exposes the scripting primitives for media organization, timelines, markers, metadata, Color, Fusion, Fairlight, renders, and exports. An agent can combine those primitives into a review workflow that fits your own production conventions, while showing the intended change before it writes.

The public release deliberately does **not** include any third-party manuals, media, Resolve projects, example client data, or experimental workflow automation.

## Designed for agents, not just terminals

Every command returns machine-readable JSON on standard output and sends diagnostics to standard error. That gives an agent a dependable loop: inspect the project, explain its plan, preview a supported operation where available, then act only with your approval.

For example, instead of asking an agent to click around the interface, you can ask it to inspect the current edit, organize incoming footage, create a review timeline, report the render queue, or work with the Color, Fusion, Fairlight, and Deliver surfaces that Resolve exposes to scripts.

## Requirements

- Python 3.10 or later.
- [uv](https://docs.astral.sh/uv/).
- DaVinci Resolve installed on the same machine and a project open.
- Resolve scripting enabled for **Local** access in `Preferences > System > General > External scripting using`.

Do not enable network scripting access solely for this CLI. Keep Resolve access local unless you have independently secured and reviewed a network workflow.

## Install

```bash
git clone https://github.com/Jianyuuuuu/freeland-davinci.git
cd freeland-davinci
uv sync --locked
```

### Install as an Agent skill

Agents that support the Skills CLI can install the complete local Resolve workflow with one command:

```bash
npx skills add Jianyuuuuu/freeland-davinci
```

After installation, the agent follows [SKILL.md](SKILL.md), runs `uv sync --locked`, and begins with `davinci doctor`. Resolve stays on the same machine and uses Local scripting access; no project mutation is performed until the user explicitly approves it.

Run the first diagnostics before changing a project:

```bash
uv run davinci inspect environment
uv run davinci app version
uv run davinci project current
uv run davinci timeline list
```

For a new installation, start with the explicit readiness report instead:

```bash
uv run davinci doctor
uv run davinci demo start --dry-run
```

`doctor` is read-only: it checks local scripting paths, the Resolve process, bridge availability, and whether a project is open. `demo start` creates a uniquely prefixed, isolated project only when run without `--dry-run`; it restores the previously open project afterwards and returns a cleanup preview command. Cleanup requires the exact demo project name as `--confirm` and cannot target normal projects.

## Official reference manual for agents

An agent can download the current English DaVinci Resolve reference manual from Blackmagic Design directly, with no path, URL, or interactive input required:

```bash
uv run davinci manual sync
```

The equivalent standalone script is `uv run python scripts/sync_official_manual.py`.

The command discovers the current URL on Blackmagic's official product page, permits only HTTPS on the expected Blackmagic hosts, caps redirects and transfer time, checks basic PDF structure, limits the download to 500 MiB, and stores it only in a private operating-system cache. It returns JSON with the local path, official source URL, and SHA-256. It does not download during installation or during normal Resolve operations.

The PDF and its generated metadata remain outside the repository and are not redistributed by this project. The manual is Blackmagic Design material and remains subject to its terms. Blackmagic does not publish a detached signature or checksum for this manual, so the command relies on HTTPS to its official endpoints rather than claiming independent publisher-content verification.

## Safe operating model

Resolve projects can contain valuable production work. Start with a copied project or a disposable timeline, use `--dry-run` whenever the command offers it, and make backups before any write operation.

For example:

```bash
# Preview a new timeline without changing Resolve.
uv run davinci timeline create "Review Cut" --fps 24 --dry-run

# Preview importing a media folder.
uv run davinci media import /absolute/path/to/media --bin "Media" --dry-run

# Read-only inspection.
uv run davinci project current
uv run davinci media bin-list
uv run davinci render job list
```

`--dry-run` is command-specific. Read each command's `--help` output before use.

## Command groups

```text
davinci app
davinci project
davinci media
davinci storage
davinci clip
davinci timeline
davinci timeline-advanced
davinci item
davinci color
davinci fusion
davinci fairlight
davinci render
davinci deliver
davinci demo
davinci doctor
davinci export
davinci inspect
davinci manual
```

Use `uv run davinci <group> --help` to discover the current commands and options.

## Development and release checks

```bash
uv sync --locked
python3 -m unittest discover -s tests -v
bash scripts/audit.sh
```

The automated suite validates CLI registration, input guards, repository hygiene, structured assets, and Python syntax. It does not replace live Resolve integration testing. Test any mutation against a throwaway project on every Resolve version and operating system you intend to support.

## Security

Please report vulnerabilities privately as described in [SECURITY.md](SECURITY.md). Do not file public issues for suspected security vulnerabilities.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Contributions must include tests and must not add client media, credentials, proprietary manuals, personal paths, or machine-specific configuration.

## License

The source code is available under the [MIT License](LICENSE).
