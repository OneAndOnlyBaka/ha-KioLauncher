# Working on the integration

It is tested against two versions of Home Assistant: the latest, and the oldest it supports.

```sh
uv venv -p 3.14 .venv && uv venv -p 3.14 .venv-min
VIRTUAL_ENV=.venv uv pip install homeassistant ruff
VIRTUAL_ENV=.venv-min uv pip install homeassistant==2026.11.0
for env in .venv .venv-min; do
  $env/bin/python dev/requirements.py > /tmp/requirements.txt
  VIRTUAL_ENV=$env uv pip install -r /tmp/requirements.txt pytest pytest-asyncio
done
dev/test.sh                                # both versions at the same time
git config core.hooksPath dev/hooks        # looks for private data before every push
```

GitHub runs the same tests, hassfest and the check of the Marketplace for every push.

Work on a branch from `develop` and open the pull request against `develop`. A change that people notice also gets a line in
`CHANGELOG.md` and its place in `docs/guide.md`; a new text goes into all eight files in `translations/`.
