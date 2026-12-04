# Pi agent configuration

Personal skills for the [Pi coding agent](https://github.com/badlogic/pi-mono) live under `skills/` and use the [Agent Skills](https://agentskills.io/) directory format.

Link an individual skill into Pi's user skill directory:

```sh
mkdir -p ~/.agents/skills
ln -s ~/Documents/dev/agents/skills/NAME ~/.agents/skills/NAME
```

Reload Pi after adding or updating a link. Skills marked for explicit invocation may not remain manual-only in other harnesses that ignore Pi's `disable-model-invocation` field; configure an equivalent manual-only policy before using them elsewhere.
