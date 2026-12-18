# Security policy

## Supported versions

REWIND has not had a published release yet. Security fixes go to the `main` branch and into the next release. Once releases exist, only the latest minor version receives fixes.

| Version | Supported |
| --- | --- |
| `main` and 0.6.x | yes |
| 0.5.x and older | no (upgrade; journals migrate forward with `rewind journal migrate`) |

## Reporting a vulnerability

Please do not report a vulnerability in a public issue, pull request or discussion.

Use GitHub's private reporting instead: on the repository page, open **Security**, then **Report a vulnerability**. This opens a private security advisory that only the maintainers can see. If that button is not shown, private reporting has not been enabled yet: open an issue that says only that you have a security report and asks for a private contact, with no details.

Please include the REWIND version or commit, the operating system and Python version, what you did, what you expected, and what happened. A journal file can contain business keys and hashes from real calls; remove or replace them before you share one.

You can expect an acknowledgement and a first assessment. Fixes are released as described in [docs/release.md](docs/release.md) and credited in the CHANGELOG unless you ask not to be named.

## Scope

In scope: the `rewind` package and its command-line program, the journal format and its integrity checks, the contract loader and evaluator, the release workflows in `.github/workflows/`.

Examples of what counts:

- a way to make REWIND report an outcome as observed when it was not, or to change or delete recorded evidence through REWIND's own commands;
- a way to make the proxy forward a call the contract denies, or send a call twice;
- a way to make REWIND write to a journal without the fence (lock, epoch and token), or to accept a damaged database instead of refusing it;
- a crash or unbounded resource use triggered by a frame, contract or source file from an untrusted party.

## What REWIND does not protect against

REWIND is a local proxy and journal, not a security boundary around the upstream server. It does not authenticate the client or the upstream, does not encrypt the journal, and does not protect against a process that writes the SQLite file directly or a user who can read the journal directory. It does not provide exactly-once execution. The details are in [docs/threat-model.md](docs/threat-model.md).
