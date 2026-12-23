# Security

## Reporting a problem

Please report a vulnerability privately, not in a public issue: on this
repository's **Security** tab, choose **Report a vulnerability**. Only the
maintainer sees it. Say what you did, what happened, and which version
(`GET /v1/health` tells you).

This is a small project looked after by one person in their own time, so there
is no promised response time. You will be told when it has been read, and
credited in the changelog if you wish.

## Which versions get fixes

The newest release. There are no long-term versions yet.

## What to expect of it

- Plain HTTP is refused on any address beyond the machine itself.
- The server keeps only hashes of passwords and of the keys it issues.
- Signed answers let a session tell what a person's device really sent. The
  README's section on the pages says what a signature covers and what it doesn't.
- A server can read everything it relays: it is not end-to-end encrypted. Run
  your own, or use one run by somebody you trust with the questions and answers.
