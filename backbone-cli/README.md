# backbone

Standalone command line for Backbone. It needs Python 3.11 or later, which `uv` fetches for
you if you have none. Its dependencies are:

- `keyring`, which keeps your sign-in in your computer's own credential store;
- `truststore`, which checks Backbone's HTTPS certificate against your computer's own trust
  store (the macOS Keychain, the Windows certificate store, or the system certificates on
  Linux), so it needs no certificate setup;
- `snowflake-connector-python`, `cryptography` and `mcp`, which the local warehouse server
  uses to read your Snowflake from your own computer.

## Install

It lives in the `backbone-cli` folder of the Backbone plugin repository. Copy the repository,
then install from the copy with [uv](https://docs.astral.sh/uv/), the same in zsh and
PowerShell (keep the quotes):

```
git clone https://github.com/Calon-Analytics/backbone-plugin "$HOME/backbone-plugin"
uv tool install --python 3.11 "$HOME/backbone-plugin/backbone-cli" -c "$HOME/backbone-plugin/backbone-cli/constraints.txt"
backbone --help
```

If the `backbone-plugin` folder is already there, do not clone again: follow the update steps
below.

`constraints.txt` fixes the version of every package the command line installs, so you get the
versions Backbone was tested with. Keep the `backbone-plugin` folder: it is what the command
line is installed and updated from. It holds no secrets.

If `uv` says its tool folder is not on your PATH, run `uv tool update-shell` and reopen the
terminal.

To update it:

```
git -C "$HOME/backbone-plugin" pull --ff-only
uv tool install --python 3.11 "$HOME/backbone-plugin/backbone-cli" -c "$HOME/backbone-plugin/backbone-cli/constraints.txt" --reinstall
```

Do not use `uv tool upgrade`: it takes no constraints file. If you installed an older version
straight from the git address, run the `git clone` line once, then the second line above.

To check that this computer reaches Backbone over verified HTTPS (no sign-in needed):

```
backbone check
```

It prints `Reached https://… over verified HTTPS (HTTP 200).`, or the reason it could not.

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
- If it fails, the message says which step failed: `the browser sign-in` (you did not
  finish in the browser within five minutes) or `the code exchange` (the command could not
  swap the browser's one-time code for your token). See Troubleshooting below.

## Troubleshooting

**`certificate verification failed`.** Your computer's trust store did not accept
Backbone's HTTPS certificate, and nothing was sent. The command checks certificates
against your operating system's own trust store, so this is not a Python setup problem.
Check that the computer's date and time are right. Otherwise something on your network
(a company proxy or security software) is usually replacing the certificate: ask your IT
team to install its root certificate in the system trust store, then try again. Never
turn certificate checks off.

- **macOS, a version installed before December 2026.** Older versions used Python's own
  certificate list, and the Python that uv installs on a Mac can have none, so sign-in failed
  after the browser step with `Could not reach Backbone`. Update it (see Install).
  Until you can, this works for one run:

  ```
  SSL_CERT_FILE=/etc/ssl/cert.pem backbone login
  ```

- **Windows** needs no workaround: Python on Windows reads the Windows certificate store.
  When it fails there, the usual cause is a company proxy that intercepts HTTPS; once IT
  has installed the proxy's root certificate in Windows, the command trusts it too.

**`Could not reach Backbone`.** No answer came back at all: check your connection (and
any VPN), then try again. `backbone check` tests the connection on its own.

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
other package of that name. Install it as shown under Install.

- The URL defaults to the hosted Backbone address. `--url` (or `BACKBONE_URL`) may
  name only that host or localhost. Any other host must be named again with
  `--allow-host HOST`; the command then prints `sending to HOST` before it sends.
  URLs containing a user name or password are refused.
- The token comes from `BACKBONE_TOKEN` when it is set, otherwise from your
  `backbone login` sign-in. There is no token or passphrase flag.
- The key file must hold exactly one PKCS#8 (`PRIVATE KEY`, `ENCRYPTED PRIVATE KEY`) or
  `RSA PRIVATE KEY` block.
- Exit codes: 0 connected, 1 refused or failed, 2 usage.

## Connect Snowflake on this computer only

When your dbt project runs in your own repository, Backbone holds no Snowflake key for you.
`connect --local` keeps a read-only Snowflake login in this computer's credential store, and
sends nothing to Backbone. With your own Snowflake user and single sign-on (preferred; your
browser opens, and no password or token is stored), in one line, the same in zsh and
PowerShell:

```
backbone connect --local TID --sso --account ACCOUNT --user USER --warehouse WH --role READ_ONLY_ROLE --dev-database DEV_DB --source-schema DATABASE.SCHEMA
```

Single sign-on needs a browser on this computer. Over SSH, or with no desktop, use a service
user. With a read-only service user, give `--key PATH` instead of `--sso`. Use a key made for
reading only, never the key your dbt runs use.

- **The role is the limit on this login, so use one made only for reading.** The command turns
  the user's other roles off (Snowflake's secondary roles), so `--role` is all it has.
  Snowflake's built-in administrator roles are refused by name. Any other role is accepted;
  the command warns you when it holds more than read privileges, inherits an administrator
  role, or has grants the command could not read.
- `--source-schema` names a schema that may be scanned; repeat it for more. The DEV database
  is never a source. To add one later:
  `backbone connect --local TID --source-schema DATABASE.SCHEMA`.
- The login is tried against each source schema and the DEV database first. If one fails,
  nothing is stored.
- A computer with no secure credential store is refused; the login is never written to a file.
- `backbone connect --local TID --remove` deletes the login from this computer.
