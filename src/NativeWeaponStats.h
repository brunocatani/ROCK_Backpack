#pragma once
#include "ui/PanelModel.h"
#include <cstdint>
#include <optional>

namespace RE { class PlayerCharacter; }

namespace rock_backpack::weapon_stats
{
    // Verifies the game's item-card formulas once; false leaves weapon
    // details out of the panel and is logged.
    bool install() noexcept;
    // Game thread. The Pip-Boy item card's numbers for the player's weapon
    // stack with this identity (a comparison witness, never dereferenced),
    // or nothing when that stack no longer exists.
    std::optional<ui::WeaponInfo> describe(RE::PlayerCharacter& player, std::uint32_t form, std::uintptr_t stackIdentity) noexcept;
}
