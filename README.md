# snapvault

Turn any link into a clean Markdown note, from your terminal or from your phone.
No account, API key or server.

![Saving a link from a terminal and from an Android phone, each ending in a Markdown note](docs/images/overview.gif)

```sh
pipx install snapvault
snapvault https://en.wikipedia.org/wiki/Markdown
```

This writes a note such as `2026-12-27-markdown.md` to the current folder and prints its path.
It needs Python 3.11 or newer; `uv tool install snapvault` works too.

- Give several links to save one note for each. A link that cannot be saved does not stop the
  others.
- `--to FOLDER` saves somewhere else, for example your Obsidian vault.
- `--print` prints the note instead, so you can pipe it into another program or an AI agent.
- `--json` prints one JSON object per link, with its `url`, `title`, `source_type`,
  `metadata`, `warnings` and `markdown`, and writes no file. It cannot be used with `--to`
  or `--print`.
- `--title "My title"` uses your title for the note and its file name instead of the page's
  title. It works with one link at a time.
- `--readme` adds the README of a GitHub repository after its description, under a level 2
  heading. The README stops at a block boundary around 10,000 characters and ends with a
  link to the repository; a missing README keeps the note and adds a warning.
- Existing files are never overwritten. If a page cannot be read, the note still holds the
  link and a warning is printed.
- YouTube transcripts need an optional package: `pipx install --force 'snapvault[youtube]'`.
  The note then has the transcript in the spoken language, with a link to the video for each
  minute. (`--force` also updates a snapvault that you installed without the option.)

YouTube, Reddit, X, Bluesky, Hacker News, Stack Overflow, GitHub, Wikipedia, npm, PyPI and
[other sites](#known-limits) have their own extractors. Other pages use a
generic article extractor.

## Use it from an AI agent (MCP)

snapvault can run as a local [MCP](https://modelcontextprotocol.io) server, so Claude, Cursor and
other agents can read a link as clean Markdown or save it in your notes folder.

```sh
pipx install --force 'snapvault[mcp,youtube]'
mkdir -p ~/notes
claude mcp add snapvault -- snapvault mcp --to ~/notes
```

This adds it to Claude Code for the current project; use `claude mcp add --scope user` for all
projects. The folder has to exist. `claude mcp get snapvault` shows whether it connects, and a new
session has the tools. If the `snapvault` command is not found, run `pipx ensurepath` and open a
new terminal, or use the full path of the command.

For other apps, add this to their MCP settings, with the full path of your folder:

```json
{
  "mcpServers": {
    "snapvault": {
      "command": "snapvault",
      "args": ["mcp", "--to", "/home/me/notes"]
    }
  }
}
```

- `read_link` returns the note and writes nothing. Long notes come in parts; the first part
  ends with the note's headings and the `start` value to jump to each one. Its `readme`
  parameter (false by default) adds the README of a GitHub repository after its
  description, like `--readme` on the command line.
- `save_link` writes a new note in the folder you chose and returns its path. The agent cannot
  choose another folder or change existing notes. Without `--to` there is no `save_link`.
- The text of a page is untrusted and may contain instructions aimed at the agent. The server
  tells the agent to ignore them, but that is not a guarantee.

## Save from your phone

The same project can save links, text and files you share on your phone as notes in your own
GitHub repository. GitHub Actions extracts the content without a separate server.

- **Android:** download the signed APK from [GitHub Releases](../../releases)
  or build from source. See the [installation and setup guide](android/README.md).
  There is no app store release.
- **Python:** try the repository processor locally using the commands below.
- **iOS and desktop:** on the roadmap.

> **Want to contribute?** snapvault saves cleaner notes from sites it knows, such as
> YouTube, Reddit and Steam. If you know some Python, you can teach it another one
> in about 20 minutes. No Android setup is needed. Pick a
> [good first issue](https://github.com/bilalfarukozdemir/snapvault/issues?q=is%3Aissue%20is%3Aopen%20label%3A%22good%20first%20issue%22)
> and follow the [step-by-step guide](CONTRIBUTING.md).

![Android share flow from a link to a generated Markdown note](docs/images/demo.gif)

```mermaid
flowchart LR
    A[Android share] --> B[GitHub inbox]
    B --> C[GitHub Actions]
    C --> D[Python extractors]
    L[Local CLI] --> I[Local inbox]
    I --> D
    D --> E[Markdown notes and attachments]
```

## Try the repository processor locally

In a disposable checkout of this repository, run these commands from its root
with Python 3.11 or newer (Linux/macOS shell). No GitHub token is needed.

**Warning:** `process` deletes successfully processed capture folders from
`inbox/` by default. Use `after_process: move` in `snapvault.yml` to keep them
under `processed/`. A dry run previews the output without writing.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python -m snapvault new --text 'Remember to water the plants.'
python -m snapvault process --dry-run
python -m snapvault process
cat notes/*.md
```

`new` creates a validated capture with `capture.json` and `READY`. Use `--url`
instead of `--text` to save a link. Use `new --title "My note"` with either
input to add a user note. Both commands accept `--repo-root DIR`,
which defaults to the current directory. The CLI is invoked as `python -m snapvault`.

The processor prints the generated note path. With no ready captures it prints
`Nothing to process: the inbox has no READY captures.`

### Example note

A note generated by the local text example (ID, date and platform vary):

```markdown
---
id: 1cb27652
title: Remember to water the plants.
created_at: '2026-12-21T21:41:07Z'
source_type: text
platform: linux
url: ''
attachments: []
metadata: {}
warnings: []
---

# Remember to water the plants.

Remember to water the plants.
```

## Set up GitHub and Android

1. On GitHub, select **Use this template** to create your own repository, or
   **Fork** if the template option is unavailable. For private captures, create
   a private repository from the template or copy the project into one. Public
   forks are visible to everyone.
2. In your repository's **Actions** tab, enable workflows if prompted.
3. Under **Settings > Actions > General > Workflow permissions**, enable
   **Read and write permissions** so the processing workflow can commit notes.
4. In your GitHub account settings, open **Developer settings > Personal access
   tokens > Fine-grained tokens**. Generate a token, select only your snapvault
   repository and grant **Contents: Read and write** (Metadata: Read is automatic).
   Choose an expiration. Keep the token private and never paste it into issues or logs.
   See [GitHub’s token guide](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens).
5. Follow the [Android installation and configuration guide](android/README.md). Enter
   your repository, branch and token in the app, test the connection, and share a link.
   Instead of step 4 you can use **Sign in with GitHub** in the app's settings and pick
   your repository there.

The client writes to `inbox/` and uploads `READY` last. The
[workflow](.github/workflows/process.yml) runs `python -m snapvault publish "$GITHUB_REF_NAME"`
on the branch receiving the capture, processing the inbox and committing the
result back to GitHub. You can also run it manually from the Actions tab.
See the [capture protocol](SPEC.md) to build another client or submit files manually.

## Update your repository

Your repository is a copy, so new extractors and fixes do not reach it by themselves.
The Android app and your repository are updated separately. In a local clone of your
repository, with Git and Python 3.11 or newer:

```sh
git pull
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python -m snapvault update          # shows what would change
python -m snapvault update --apply  # writes it as one commit
git push
```

- `inbox/`, `processed/`, your notes and `.snapvault/` are never touched.
- `snapvault.yml` and `templates/` stay as they are. The command tells you when a release
  changes them.
- Files you edited or removed stay that way. If you did that to the processor itself and the
  release changes the same file, the update stops and lists it.
- Nothing that is not committed is overwritten; the update stops instead. Git hooks do not run
  for the update commit.
- If the update is interrupted (for example the computer turns off), your commits are safe. Run
  `git reset --hard`, delete any file the next run reports as in the way, and update again.
- Use `--to v0.3.0` to choose a release. To undo an update, revert its commit.

**Repositories created before v0.3.0 do not have this command yet.** Run it once from a copy
of this repository, and point it at yours:

```sh
git clone https://github.com/bilalfarukozdemir/snapvault snapvault-release
cd snapvault-release
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python -m snapvault update --repo-root ../my-notes          # path to your clone
python -m snapvault update --repo-root ../my-notes --apply
cd ../my-notes && git push
```

## Configuration

Edit [snapvault.yml](snapvault.yml) to change output paths, cleanup, attachment
limits or templates. For Obsidian, set `template: templates/examples/obsidian.md`. Its
[frontmatter](templates/examples/obsidian.md) shows up as properties: source, status, tags and
more. There is also a [Turkish card](templates/examples/obsidian-inbox-card.md).

Notes use `{date}-{slug}.md` by default. The slug uses lowercase ASCII letters,
digits and hyphens; an empty slug uses the capture ID. A collision adds the ID
before `.md`. Set `filename_pattern: "{id}.md"` for ID-based filenames.

Templates support `{{title}}`, `{{body}}`, `{{user_note}}`, `{{url}}`, `{{id}}`,
`{{created_at}}`, `{{source_type}}`, `{{platform}}`, `{{attachments}}`,
`{{attachment_urls}}`, `{{metadata}}`, `{{warnings}}`, `{{source_section}}` and
`{{files_section}}`, `{{obsidian_source_section}}`, `{{obsidian_files_section}}`,
`{{obsidian_url_field}}` and `{{obsidian_attachments_field}}`. Append `_yaml` to a field for safe YAML frontmatter values.
The `user_agent` setting overrides the default HTTP identification header.

## Known limits

- Dedicated extractors cover YouTube metadata (description, length and publication date), X
  posts and photos, Hacker News and Lobsters stories with comments, Reddit post titles, GitHub
  repository descriptions, issues, pull requests, commits and files, GitLab and Codeberg
  project descriptions, Stack Overflow questions with the accepted answer, PubMed articles,
  Bluesky posts and photos, Steam games, Vimeo videos, Spotify links, SoundCloud tracks, Apple
  Music albums, Apple Podcasts shows, App Store and Flathub apps, Firefox add-ons, npm, PyPI,
  crates.io and RubyGems packages and Wikipedia introductions in any language. Other
  links, including blogs, use a generic HTML article extractor. YouTube transcripts need the
  `youtube` extra and work only from a computer: YouTube refuses most cloud addresses, such as
  those of GitHub Actions, so notes saved from the phone do not have them.
  Login-only or JavaScript-rendered pages may yield incomplete notes.
- Extraction is best effort. Article notes may have extra whitespace, a Source
  section and image links such as `[Image: picture](<https://example.org/image.png>)`.
  For example, `new --url https://www.paulgraham.com/read.html` may include
  spacer GIF links and translation links alongside the article. Remote images
  are links by default, and remote text may be truncated.
- Fetches allow public HTTP(S) only, with up to five redirects, 5 MB and 30 seconds
  per request. Failed extraction can produce a fallback note with a warning in
  its frontmatter and the Actions log.
- Default attachment limits are 25 MB per file, 200 MB and 100 attachments per
  capture. Failed captures stay in `inbox/` with `ERROR.md` for troubleshooting.
- Captures and notes are stored in Git history. Use a Markdown viewer with
  HTML and URL sanitization. See [SECURITY.md](SECURITY.md) for the threat model.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and pick a [good first issue](docs/good-first-issues.md).
Thanks to everyone who has contributed:

[![snapvault contributors](https://contrib.rocks/image?repo=bilalfarukozdemir/snapvault)](https://github.com/bilalfarukozdemir/snapvault/graphs/contributors)

Licensed under [MIT](LICENSE).
