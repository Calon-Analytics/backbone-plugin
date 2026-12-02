# backbone

Standalone command line for Backbone. Its one dependency is `keyring`, which keeps your
sign-in in your computer's own credential store.

## Install

It lives in the `backbone-cli` folder of the Backbone plugin repository. Install it with
[uv](https://docs.astral.sh/uv/), the same in zsh and PowerShell (keep the quotes):

```
uv tool install "git+https://github.com/Calon-Analytics/backbone-plugin#subdirectory=backbone-cli"
backbone --help
```

If `uv` says its tool folder is not on your PATH, run `uv tool update-shell` and reopen the
terminal. `uv tool upgrade backbone` updates it.

## Sign in

```
backbone login
```

This opens your browser at the Backbone web app. Sign in there and press Continue. The
browser then hands a one-time code back to the command, which swaps it for your personal
token and keeps that token in your computer's credential store: the macOS Keychain, the
Windows Credential Manager, or the Secret Service on Linux. You never see, type or paste
the token. When it finishes it says who you are signed in as, the last characters of the
token and when it expires (90 days).

- If the browser does not open, the command prints an address: paste it into your
  browser yourself.
- You have five minutes to finish signing in; after that, run `backbone login` again.
- With no settings it signs you in to production through https://app.databackbone.io.
  `BACKBONE_URL` (or `--url`) chooses another Backbone API, as for `connect`; that API
  then needs its own web app in `BACKBONE_WEB_URL` (or `--web-url`). A sign-in is kept
  separately for each API address.
- You can have 10 command-line sign-ins at once. Revoke old ones on the web app's
  Tokens page.
- On a computer with no credential store (a headless Linux server, for example) the
  command refuses. Set `BACKBONE_TOKEN` there instead; the token is never written to a
  file.

## Sign out

```
backbone logout
```

Removes the stored token from this computer. Running it again does no harm. To stop the
token working everywhere, revoke it on the web app's Tokens page.

## Use the sign-in from the Claude plugin

```
backbone auth header --mcp
```

Prints the sign-in header that `backbone login` stored, for the Backbone plugin's MCP
server. The plugin runs it itself (`headersHelper`) each time it connects, so you never
run it and never see the sign-in. It makes no network call. With `--mcp`, the form the
plugin uses, it prints nothing unless Claude Code names the server it is connecting to,
and then only the sign-in stored for that server. If `BACKBONE_TOKEN` is set, that is used
instead. If you are not signed in it prints `Not signed in: run backbone login` and exits
with code 1.

## Connect a Snowflake service user

Run this in your own terminal. The key file is read locally and sent over HTTPS to
Backbone; an agent watching the session sees only `connected` or the error.

If you signed in with `backbone login`, `connect` uses that sign-in and you can skip to
running the command. Otherwise (for example on a machine with no credential store) set
the token with a prompt, so it never appears in your shell history or on a command line.

macOS / Linux:

```
read -rs BACKBONE_TOKEN && export BACKBONE_TOKEN
# only for an encrypted key (otherwise you are asked for it when the command runs):
read -rs BACKBONE_KEY_PASSPHRASE && export BACKBONE_KEY_PASSPHRASE
```

Windows PowerShell:

```
$t = Read-Host -AsSecureString "Backbone token"
$env:BACKBONE_TOKEN = [System.Net.NetworkCredential]::new("", $t).Password
# only for an encrypted key:
$p = Read-Host -AsSecureString "Key passphrase"
$env:BACKBONE_KEY_PASSPHRASE = [System.Net.NetworkCredential]::new("", $p).Password
```

Then run it:

```
backbone connect --tenant TID --key PATH \
  --account ACCOUNT --user USER --warehouse WH --role ROLE \
  --database DB --dev-database DEV_DB
```

The package is not on PyPI, so do not run a bare `uvx backbone`: that would fetch some
other package of that name. Install it from the git address above.

- The URL defaults to the hosted Backbone address. `--url` (or `BACKBONE_URL`) may
  name only that host or localhost. Any other host must be named again with
  `--allow-host HOST`; the command then prints `sending to HOST` before it sends.
  URLs containing a user name or password are refused.
- The token comes from `BACKBONE_TOKEN` when it is set, otherwise from your
  `backbone login` sign-in. There is no token or passphrase flag.
- The key file must hold exactly one PKCS#8 (`PRIVATE KEY`, `ENCRYPTED PRIVATE KEY`) or
  `RSA PRIVATE KEY` block.
- Exit codes: 0 connected, 1 refused or failed, 2 usage.
