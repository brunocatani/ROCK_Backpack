#include "PCH.h"
#include "VirtualHolsters.h"
#include "api/VirtualHolstersAPI.h"
#include <cstring>

namespace rock_backpack::virtual_holsters
{
    namespace
    {
        // Written once by the F4SE message handler and read by game-thread
        // inventory captures. The provider object lives as long as its DLL.
        VirtualHolstersAPI* api{};
    }
    void connect() noexcept
    {
        if (api) return;
        auto* candidate = RequestVirtualHolstersAPI();
        // v1 functions form the table prefix of every later version.
        if (candidate && candidate->GetVersion() >= 1) api = candidate;
        if (api) logger::info("Virtual Holsters connected: holstered weapons are carried outside the backpack");
        else if (GetModuleHandleW(L"VirtualHolsters.dll")) logger::warn("Virtual Holsters loaded without its v1 API; holstered weapons count as backpack items");
        else logger::info("Virtual Holsters absent");
    }
    bool available() noexcept { return api && api->IsInitialized(); }
    bool occupied(Names& names) noexcept
    {
        if (!api || !api->IsInitialized()) return false;
        bool any{};
        for (std::uint32_t slot = 1; slot <= holster_slots::kCount; ++slot) {
            names[slot].clear();
            if (api->IsHolsterFree(slot)) continue;
            // The returned pointer is the provider's own string; copy it now.
            const char* name = api->GetHolsteredWeaponName(slot);
            if (name && *name && std::strcmp(name, "Empty") != 0) { names[slot] = name; any = true; }
        }
        return any;
    }
}
