# Marvel Super Heroes (PS1) Restored (PlayStation)

Marvel Super Heroes (USA, SLUS_002.57 + MSH.EXE) enhanced: 1:1 CPS2 arcade animation restoration,
fast hybrid DSM1/Row-Delta sprite codec (~58.6 FPS in 2 MB mode), 8 MB RAM mode (locked 60.00 FPS
raw tile arena + LRU CD RAM cache), upgraded CPS2 QSound fighter & announcer audio, native EX Options,
playable hidden bosses (Dr. Doom & Thanos), and 30 built-in achievements.

## Toolkit

Shared tools come from the `pepa` package (pepa-tools, `C:/projects/pepa-tools`), installed
editable in this project's uv env. Before writing a new tool, check whether pepa
has it (`uv run pepa list`). Read first:
- `C:/projects/pepa-tools/docs/lessons.md` (rules learnt across all projects)
- `C:/projects/pepa-tools/docs/systems/ps1.md` (system gotchas)
- `C:/projects/pepa-tools/docs/testing.md` (automatic test layers & `pepa check`)

A tool that turns out generic belongs in pepa-tools (with a provenance line), not here.

## Layout

- `disc/` original dump (never committed) · `build/` output · `work/` scratch · `release/` patches
- `asm/` MIPS R3000A sprite decoder (`msh_dsm.S`) and C runtime hooks (`msh_port.c`)
- `common/ex_ach/` MSH-specific EX Options & achievements runtime (`ex_ach.c/.h`)
- `tools/` this game's build/audio/benchmark scripts; `tools/paths.py` holds `ROOT`/`DISC`/`BUILD`/`WORK`
- `tests/` automatic `unit` / `build` / `scenario` tests (`uv run pepa check`)

## Rules

- Never commit game data: images, extracted files, dumps, savestates, memory cards, arcade ROM audio/tiles.
- Machine paths: `~/.pepa/config.json`, overrides in git-ignored `local_paths.json`. Never in code.
- Automatic tests (`uv run pepa check`) must pass before play-testing or release.
- One change per play-test; tag before experiments.
- Commits: no AI attribution.
