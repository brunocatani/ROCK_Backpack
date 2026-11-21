#pragma once
#include "HolsterSlots.h"
#include <array>
#include <string>

namespace rock_backpack::virtual_holsters
{
    // Weapon name Virtual Holsters records per slot (index 1..7); empty = free.
    using Names = std::array<std::string, holster_slots::kCount + 1>;
    // Game thread. Binds the Virtual Holsters API once its DLL has loaded.
    void connect() noexcept;
    // Game thread. True while Virtual Holsters is bound and initialized.
    bool available() noexcept;
    // Game thread only: Virtual Holsters updates its slot names from the game's
    // main loop, so reading them on any other thread would race that writer.
    // False when the mod is absent, not initialized or holds no weapon.
    bool occupied(Names& names) noexcept;
}
