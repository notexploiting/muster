# Notes for coding agents

## Documentation is for everyone

Muster is meant to be set up by anyone, on their own server. Write `README.md`, `.env.example`,
script comments and any other instructions for that reader, not for the maintainer's own setup.

- Say "server". Synology is one example: put what only applies to it in a clearly marked note,
  and say what other Linux servers do instead.
- Use placeholders such as `you@your-server`, `/opt/muster`, `your-github-name` and
  `your-server.example.ts.net`. Never write real names, accounts, machine or network names,
  addresses, home folder paths, hardware models or tokens.
- Give server steps as commands run over SSH, not as clicks in one vendor's admin pages. A
  vendor's admin page may be named where it is the only way, such as turning SSH on.
- Say what has only been tried on one kind of server, and do not claim more.

`tests/test_release.py` checks the main files for some of this. It cannot catch everything, so
read your changes with these rules in mind.

`HANDOFF.md` and `docs/superpowers/` are the project's working notes, not user documentation.

## Checks

```bash
/usr/bin/python3 -m unittest discover -s tests -t .
```
