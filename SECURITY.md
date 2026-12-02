# Security

Nimbus is built so you can share your library with people you barely know without them being able to delete,
change or read anything beyond what you allow. If you find a way around that, please tell us privately first.

## Reporting a vulnerability

- Use **GitHub's private vulnerability reporting**: the repository's **Security** tab → **Report a vulnerability**.
  Please don't open a public issue for security problems.
- Include the Nimbus version you installed and the build line from Settings → Advanced → Diagnostics, which server core (Python or Rust),
  the platform, and the steps to reproduce.
- You'll get an answer within a week. Fixes ship in the next release and are credited in the release notes unless
  you'd rather stay anonymous.

## Supported versions

Only the latest release gets security fixes. The apps update themselves (Mac) or prompt you to update.

## What's in scope

- Anything that lets a signed-in member, a guest, a linked server or someone on the network do more than their role
  allows: read or change other people's profiles, PINs, devices or settings; delete or modify library files;
  escalate their role; bypass device limits or parental controls.
- Ways in without signing in, through the HTTPS listener, the remote-access tunnel or the pairing flow.
- Leaks of passwords, tokens, API keys or file paths.

## How Nimbus is tested

- `server/tests/test_redteam.py` attacks the server as a hostile member, including 10,000 random requests, and
  checks that the library, settings and everyone else's data are untouched afterwards.
- `server-rs/compat/` runs the same permission, accounts, linked-server and object-access suites against the
  Python and the Rust server.
- `server/tests/test_robustness.py` checks that damaged state files, missing tools or drives never crash the server
  or reopen first-run setup.
