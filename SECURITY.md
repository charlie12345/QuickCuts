# Security policy

## Reporting a vulnerability

Please report security issues privately. Do not open a public issue containing
exploit details, real user media, credentials, tokens, or personal data.

### When GitHub private vulnerability reporting is enabled

Maintainers can enable this in the repository under **Settings → Advanced
Security → Private vulnerability reporting** (see [GitHub's configuration
guide](https://docs.github.com/en/code-security/security-advisories/working-with-repository-security-advisories/configuring-private-vulnerability-reporting-for-a-repository)).
Once enabled, use the repository's **Security → Report a vulnerability** form.
That form is the private channel; no email address is published by this
document.

Include the affected version or commit, reproduction steps, impact, and any
suggested fix. Use synthetic fixtures rather than private media.

### Before private vulnerability reporting is enabled

If the repository's Security tab does not offer **Report a vulnerability**,
do not publish exploit details. Open a minimal public issue asking the
maintainers for a private reporting channel, or contact the repository owner
through a private channel already listed on their GitHub profile. Share the
details only after a private channel is agreed. Maintainers should enable
private vulnerability reporting before a public release and record that
enablement in the release checklist.

## Supported versions

Security fixes are applied to the current development line and the latest
production package built from it. Older local builds may not receive fixes.

## Security model and packaging notes

- QuickCuts binds to `127.0.0.1` by default. Remote access is opt-in via
  `QUICKCUTS_REMOTE=1` and requires a generated token; `/api/health` remains
  public.
- Production packages contain only the locked core backend dependencies and
  the built frontend. Optional engines and models are obtained separately at
  runtime and are not bundled.
- The packaged source archive is generated from a strict allowlist and is
  scanned for host-specific paths, credentials, disallowed files, and unsafe
  archive paths. It must not contain user media, caches, local configuration,
  environment files, credentials, virtual environments, `node_modules`, build
  output, or `.git`.
- Production packaging runs an automated scan for banned engine/model files
  and native links before the package is considered ready.
- Never commit secrets, tokens, private keys, or user data to the repository or
  include them in a package.

## Remote access token guidance

- Prefer localhost use. Only enable `QUICKCUTS_REMOTE=1` on a trusted network
  or behind an authenticated encrypted tunnel; the built-in server is plain
  HTTP and the token is not transport encryption.
- Treat the generated token and any tokenized URL as secrets, including the
  launcher's newly opened `#token=...` link and legacy `?token=...` URLs. Do
  not paste them into issues, chat, screenshots, recordings, shell history, or
  shared logs. Launcher notifications omit the token, and the remote launcher
  runs the backend with access logging disabled, but media requests may still
  carry the token in the query string and URLs may be retained by browser
  history or other proxies/logs.
- The token file is stored under the user state directory (by default
  `~/.local/state/quickcuts/auth-token`). Keep that directory private to your
  account and do not sync or back it up to shared storage.
- `QUICKCUTS_AUTH_TOKEN` is useful for non-interactive launches, but exporting
  it in a shared shell or committing it to a script leaks it. Prefer a
  short-lived private environment and unset it afterwards.
- Rotate a token by stopping QuickCuts, removing the token file (or changing
  `QUICKCUTS_AUTH_TOKEN`), and restarting. Revoke access immediately if a
  token or tokenized URL may have been exposed.
- Use a private browser window when opening a tokenized URL on a shared
  machine, and close the tab when finished.
