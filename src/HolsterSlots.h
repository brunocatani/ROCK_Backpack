#pragma once
#include <cstdint>
#include <string_view>

namespace rock_backpack::holster_slots
{
    // Virtual Holsters API v1 slot indices. 0 means the unit is not holstered.
    inline constexpr std::uint8_t kCount = 7;
    constexpr std::string_view name(std::uint8_t slot) noexcept
    {
        switch (slot) {
        case 1: return "Left shoulder";
        case 2: return "Right shoulder";
        case 3: return "Left hip";
        case 4: return "Right hip";
        case 5: return "Lower back";
        case 6: return "Left chest";
        case 7: return "Right chest";
        default: return "Holster";
        }
    }
}
