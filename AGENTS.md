# AGENTS.md — ROCK_Backpack

ROCK_Backpack is the backpack addon, a consumer of ROCK's provider APIs. ROCK ownership and API rules come from the ROCK suite workspace instructions.

- Deploys to the mod folder set by `COPY_PLUGIN_BASE_PATH` in `CMakeUserPresets.json`.
- Config: `Documents\My Games\Fallout4VR\Mods_Config\ROCK_Backpack\ROCK_Backpack.toml`, written through RPS Framework's settings store (`RPSFramework_DIR` names its staged package). Every number is an adjustment to the shipped calibration. The first start migrates a format-2 `ROCKBackpack.ini` and deletes it; an older absolute-format INI is left unread. Item preview images live under `Mods_Config\ROCKBackpack\ItemPreviews\`.
- The desktop preview reads and saves the same file; opening it before the game creates the file the same way.
- Test controls live beside it in `ROCK_Backpack_Developer.toml` (`[Testing]`): `SummonToHand` puts the backpack into a hand through the shoulder pull's retrieval and `OpenInventory` opens the panel, each once when its value changes, so a test bench can script them.
- Item pictures are rendered only for what the panel draws. The forward pass writes linear light; the capture stores sRGB.
- Backpack policy stays in this addon. Change ROCK only when the task explicitly identifies a provider-contract need.
