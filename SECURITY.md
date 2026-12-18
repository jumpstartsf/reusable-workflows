# Security

These workflows run in client repositories with those clients' cloud
credentials, so a weakness here matters. Please report one privately:
use **Report a vulnerability** on this repository's Security tab (GitHub
private vulnerability reporting). Don't open a public issue or pull request
for it.

Include the workflow file, the input or event that triggers the problem, and
what an attacker would gain. We aim to answer within three working days.

Supported versions: the release `v1` points at. Fixes ship as a new
`vX.Y.Z` and `v1` moves to it, so every caller on `@v1` gets the fix on its
next run. The old `latest` tag is frozen at v1.0.0; move off it.
