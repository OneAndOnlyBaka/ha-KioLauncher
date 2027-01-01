# KioLauncher for Home Assistant – instructions for Claude

Custom integration `kiolauncher`, companion of the Android launcher in the repository `KioLauncher`, whose
`docs/homeassistant.md` (MQTT) and `docs/openapi/setup-v1.yaml` (setup page) are the contract. GPL-3.0-or-later.

## Build and test

`CONTRIBUTING.md` says how to set up the two environments: `.venv` with the latest Home Assistant, `.venv-min` with the
oldest supported.

```sh
dev/test.sh        # ruff, then the tests with both at the same time
podman run --rm -v $PWD:/github/workspace:ro,z ghcr.io/home-assistant/hassfest
```

`tests/conftest.py` starts a real Home Assistant core without a user interface and stands in for the broker and for
tablets that sign as the launcher does. What people see is tried in a test installation with a tablet as well: say
plainly what was checked and what was not.

## Conventions

- Everything in the repository is English; other languages only in `translations/`. A text goes into all eight
  languages (en, de, es, fr, it, nl, pl, pt) in the same change.
- Every source file starts with `# SPDX-License-Identifier: GPL-3.0-or-later`. Comments explain why.
- Rules and arithmetic stand in modules without Home Assistant (`signing`, `pairing`, `keyfile`, `mosquitto`) and have
  unit tests; the rest is tested through the core.
- The version in `manifest.json` is the tag of the release. Every merge into `main` is a release.

## Things that must stay true

- The integration signs every command, and acts only on what the tablet signed, just now and once. Unsigned states
  are for showing.
- Encryption and signatures are the default. An exception is confirmed in words, never preselected, never taken over
  for the next tablet, and stays visible.
- Never stored here: the password for the broker, the token, telephone accounts and door codes. Never logged or in
  diagnostics: keys, tokens, addresses, names, texts of messages, names of pictures.
- The setup page of a tablet goes off however the assistant ends.
- A user the assistant made is removed only when the tablet surely does without: what was sent to a stored tablet is in its entry at once, the one before
  goes after that, and closing waits for an answer that is on its way.
- Microphone, answering a call and handing it on need a touch at the tablet. Nothing here may work around that.
- Which photos a tablet shows is decided in the albums, by administrators. It is never part of a command, a profile or a
  backup. Folders only within `media_dirs`; what is in them is never moved or deleted.
- What a tablet reports without a signature (`config`, `state/…`) is never signed back to it, and never decides what
  happens in Home Assistant beyond what is shown. Blueprints that act on it all the same say so in their description.
- Every file of diagnostics holds the ids of our notes under Repairs, and a persistent note whole: no names or
  addresses in an id, nothing persistent (`leftovers.py`).
- Setting up is for administrators; showing pages, messages and music is for every user, and gives no key, number or
  code back.
- The integration never touches a broker, a container or a firewall by itself. It shows what to do.
- No keys, tokens, private addresses, host names or e-mail addresses in the repository.

## Documentation

In the same change that makes it wrong: `README.md` (what it is, and "What it cannot do yet", honestly), `docs/guide.md` (using it),
`docs/security.md` (what is stored and sent, what is a problem now), `CHANGELOG.md` (what is new for the people who use it; the
text of a release is made from it). Names stand there as in `translations/en.json`. `tests/test_docs.py` checks every example of an
action in the guide. Claim no test that was not run. Pictures show no real names, addresses or codes that still work.

## Git

Gitflow as in the launcher's repository: `feature/*` and `bugfix/*` from `develop`, `main` by pull request only.
`dev/hooks/pre-push` looks through every new commit (`git config core.hooksPath dev/hooks`).

A release is a merge into `main`, with the version of `manifest.json` and a section for it in `CHANGELOG.md`. A build to try out is a tag such
as `v1.0.0-feature.1` on a commit that is pushed and green, with a section of its own. Both only when the user says so.
