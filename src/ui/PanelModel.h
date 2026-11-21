#pragma once

#include "InventoryPolicy.h"
#include <RobCoPALM/Icons.h>
#include "StorageGrid.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>
#include <unordered_map>

namespace rock_backpack::ui
{
    inline constexpr unsigned kWidth = 1000, kHeight = 840;
    // A weapon's numbers as the Pip-Boy item card computes them (perks,
    // mods and the stack's condition applied by the game's own formulas).
    struct WeaponInfo
    {
        std::string caliber, ammo;       // ammo short name ("10mm") and full name
        std::uint32_t ammoCount{};       // rounds of that ammo the player carries
        bool usesAmmo{};
        // Physical, Poison, Fire, Energy, Cryo, Radiation, as the item card orders them.
        std::array<float, 6> damage{};
        bool melee{};
        float rateOfFire{}, range{}, accuracy{};
        std::uint16_t capacity{};
        std::int32_t value{ -1 };
        std::int8_t meleeSpeed{ -1 };    // MELEE_ATTACK_SPEED, very slow (0) to very fast (4)
    };
    struct Item
    {
        std::string id, name, slots;
        inventory_policy::Category category{};
        palm::api::Icon icon{ palm::api::Icon::OpenHand };
        std::uint32_t count{}, zones{};
        float weight{};
        bool equipped{}, usable{};
        std::uint32_t formId{};
        storage::ItemId storageId{};
        std::uint64_t appearance{};
        std::uint8_t holster{}; // Virtual Holsters slot of a holstered unit
        std::optional<WeaponInfo> weapon;
    };
    struct Model
    {
        std::uint64_t generation{};
        bool available{}, vitalsAvailable{}, capacityKnown{};
        bool holstersAvailable{}; // Virtual Holsters is loaded and ready
        float weight{}, capacity{}, health{}, maxHealth{};
        // Weight of what the backpack holds (interior, mounts, overflow) and of
        // the weapons carried on the body (hands, holsters), which is not in it.
        float packWeight{}, carriedWeight{};
        std::string status;
        std::vector<Item> items;
        std::array<std::vector<std::size_t>, 6> categories;
        std::vector<std::size_t> equipped;
        std::vector<std::size_t> overflow;
        std::vector<std::size_t> carried;
        std::unordered_map<storage::ItemId,std::size_t> itemByStorageId;
        storage::Grid grid{};

        // Built on the publishing task. Rendering visits only clipped visible
        // rows, irrespective of the player's total inventory size.
        void indexItems()
        {
            for (auto& category : categories) category.clear();
            equipped.clear();
            overflow.clear(); carried.clear(); itemByStorageId.clear();
            packWeight = carriedWeight = 0;
            for (std::size_t i = 0; i < items.size(); ++i) {
                const auto category = static_cast<std::size_t>(items[i].category);
                if (category < categories.size()) categories[category].push_back(i);
                if (items[i].category == inventory_policy::Category::Armor && items[i].equipped) equipped.push_back(i);
                itemByStorageId.emplace(items[i].storageId,i);
            }
            for(const auto& entry:grid.entries()) if(entry.kind!=storage::Kind::Misc && entry.placement.location==storage::Location::Overflow)
                if(const auto item=itemByStorageId.find(entry.id);item!=itemByStorageId.end()) overflow.push_back(item->second);
            for(const auto& entry:grid.entries()) if(const auto item=itemByStorageId.find(entry.id);item!=itemByStorageId.end()) {
                const float total=items[item->second].weight*entry.count;
                if(!storage::onBody(entry.placement.location)) { packWeight+=total; continue; }
                carriedWeight+=total; carried.push_back(item->second);
            }
            // Hands first, then holsters in slot order.
            std::stable_sort(carried.begin(),carried.end(),[&](std::size_t a,std::size_t b){return items[a].holster<items[b].holster;});
        }
    };
    enum class ActionKind { Grab, Drop, Use, ToggleWeapon, EquipArmor, UnequipArmor, Move, Split, Merge, Close, Open };
    enum class Hand { None, Left, Right };
    struct Action
    {
        ActionKind kind{};
        std::uint64_t generation{}, presentation{};
        std::array<char, 65> rowId{};
        Hand hand{};
        storage::ItemId target{};
        storage::Placement destination{};
        std::uint32_t quantity{1};
        bool exactHand{};
    };
}
