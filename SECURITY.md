# Security

## Reporting a vulnerability

Please report security problems privately through
[GitHub's vulnerability report form](https://github.com/bilalfarukozdemir/snapvault/security/advisories/new),
not in a public issue. Include the version or commit, the steps to reproduce and the impact.
Never include a real access token or personal captures.

## Security model

Snapvault processes captures written to the owner's repository using the
owner's token. The GitHub Action runs a single process on a short-lived,
isolated runner. Repository configuration, templates, workflow code, and
the repository owner are trusted. A concurrent local attacker is outside
this deployment model.

Shared URLs and fetched page content are untrusted. Malformed or outdated
clients may create invalid captures, and processing may be interrupted.

### Controls

- The optional MCP server talks to a local client over standard input and output and opens no
  port. It uses the same fetch rules as the rest of snapvault. The optional transcript package
  gets a connection with these rules too, and it can only reach youtube.com over HTTPS. Notes are written only to the
  folder given when it starts, under a generated name, and existing files are never changed.
  Page text can still try to mislead the agent that reads it (prompt injection), so review what
  the agent does with other tools.
- HTTP(S) fetches check every redirect and all resolved addresses against
  public-address rules, including embedded IPv4 addresses. Requests connect
  to a checked numeric address with the original Host and TLS server name.
  Proxy environment variables are ignored. TLS verification stays enabled.
  DNS rebinding between validation and connection is prevented by address
  pinning. Validated addresses are tried in order. Request-specific headers
  and authentication are confined to the original origin.
- Redirect bodies are closed unread. A bounded worker limits elapsed fetch
  time, including DNS, and socket timeouts and response byte limits also
  apply. A timed-out daemon worker may finish later if a system DNS lookup
  or socket read cannot be interrupted immediately.
- Extractors return structured blocks and inline nodes. The renderer escapes
  literal text, generates its own CommonMark structure, validates HTTP(S)
  and mailto destinations, and uses fences longer than any backtick run in
  a code block. User notes are literal text. No raw HTML markup is emitted.
  Remote content rendering is bounded by a 200 KB text/block budget, a 2 MB
  total input budget and a nesting limit. Truncated content is marked.
  User-authored text and notes are bounded by the 1 MB manifest limit and
  undergo the same escaping and sanitization without size truncation. Markdown renderer
  extensions may have different parsing rules. Use a renderer with its own
  HTML and URL sanitization for untrusted notes.
- Capture URL syntax follows a shared schema pattern, with additional Python
  URL parsing and fetch-time checks. ECMA and Python parsing edge cases can
  differ, and schema acceptance alone does not guarantee fetch eligibility.
- Capture validation checks paths, file types, sizes and checksums, and caps
  the attachment count and total attachment size per capture so a capture
  cannot exhaust the runner's disk. Pending
  records track output paths and digests; existing attachments without
  recorded ownership are rejected. Pending and completion records must
  contain a valid digest matching the capture manifest before recovery or cleanup.
- File reads use directory descriptors and reject symbolic links throughout
  the path. Atomic writes use unique temporary files and check parent
  components. Directory creation, renames and recursive cleanup still use
  pathname operations, so a concurrent local attacker could race those
  checks (TOCTOU). This lower-risk scenario is outside the isolated
  single-process runner assumption; full directory-descriptor conversion
  would add substantial complexity to the transaction and cleanup code.
- Untrusted names and messages are written to the action log with control
  characters escaped (for example `\x0a`), so a capture folder name cannot
  forge a GitHub Actions workflow command.
- The publication workflow stages literal file paths recorded by processing.
  It retries rejected pushes on the latest fetched branch, at most three
  times, on its dedicated checkout.

Remote images are rendered as ordinary links by default to avoid automatic
network requests (including tracking pixels and local-network destinations)
when a note is opened. Set `embed_remote_images: true` in `snapvault.yml`
to enable remote image embedding. Local attachments can still be embedded.
Code fences use an explicit language allowlist and template delimiters are
interrupted with zero-width joiners. Control and bidirectional override
characters are removed from rendered text. Remote content is subject to a 4 MB output budget, with a truncation
notice when content exceeds the rendering budget. The rendered note may
exceed 4 MB to retain user-authored text or notes in full.
