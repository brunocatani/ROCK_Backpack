#include "PCH.h"
#include "NativeWeaponStats.h"
#include <RE/Bethesda/BGSInventoryItem.h>
#include <RE/Bethesda/BSExtraData.h>
#include <RE/Bethesda/BSTArray.h>
#include <RE/Bethesda/BSTTuple.h>
#include <RE/Bethesda/PlayerCharacter.h>
#include <RE/Bethesda/TESBoundObjects.h>
#include <cstring>

namespace rock_backpack::weapon_stats
{
    namespace
    {
        // FO4VR 1.2.72. PipboyInventoryData::PopulateItemCardInfo (140C21A90)
        // fills a weapon's item card from exactly these functions: damage per
        // type, rate of fire, range and accuracy for guns, attack speed for
        // melee, the ammo's carried count and the stack's value. Names from the
        // address library database; signatures from their raw disassembly.
        struct Native { std::uintptr_t rva; std::array<std::uint8_t, 9> bytes; };
        constexpr Native kDamageTypes{ 0xC1E170, { 0x48, 0x8B, 0xC4, 0x48, 0x89, 0x50, 0x10, 0x55, 0x56 } };  // PipboyInventoryUtils::FillDamageTypeInfo
        constexpr Native kRateOfFire{ 0x650210, { 0x48, 0x83, 0xEC, 0x28, 0xE8, 0x47, 0x31, 0xCE, 0xFF } };   // CombatFormulas::GetWeaponDisplayRateOfFire
        constexpr Native kRange{ 0x650160, { 0x40, 0x53, 0x48, 0x83, 0xEC, 0x20, 0x48, 0x83, 0x39 } };        // CombatFormulas::GetWeaponDisplayRange
        constexpr Native kAccuracy{ 0x650240, { 0x40, 0x53, 0x48, 0x83, 0xEC, 0x30, 0x0F, 0x29, 0x74 } };     // CombatFormulas::GetWeaponDisplayAccuracy
        constexpr Native kObjectCount{ 0x3E3750, { 0x40, 0x53, 0x48, 0x83, 0xEC, 0x20, 0x48, 0x8B, 0xDA } };  // TESObjectREFR::GetInventoryObjectCount
        constexpr Native kValue{ 0x1B0890, { 0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x6C, 0x24 } };        // BGSInventoryItemUtils::GetInventoryValue
        constexpr Native kMeleeSpeed{ 0x333530, { 0x40, 0x53, 0x48, 0x83, 0xEC, 0x20, 0x8B, 0x59, 0x14 } };   // TESObjectWEAP::GetMeleeAttackSpeed
        constexpr std::array kNatives{ kDamageTypes, kRateOfFire, kRange, kAccuracy, kObjectCount, kValue, kMeleeSpeed };

        // BGSObjectInstanceT<TESObjectWEAP>: the range and accuracy formulas
        // read the form at +0 and the instance at +8 (140650160, 140650240).
        // The caller's inventory lock keeps the instance alive for the call.
        struct ObjectInstance { RE::TESForm* object; RE::TBO_InstanceData* instance; };
        static_assert(sizeof(ObjectInstance) == 0x10);
        using DamageList = RE::BSScrapArray<RE::BSTTuple<std::uint32_t, float>>;

        // Set by install() on the F4SE message thread before the game task
        // that calls describe() can run.
        std::atomic_bool verified{};

        template <class Function>
        Function at(const Native& native) { return reinterpret_cast<Function>(REL::Module::get().base() + native.rva); }

        // Short names may be stored with a "<ID=xxxxxxxx>" localization prefix.
        std::string localized(const RE::BGSLocalizedString& text)
        {
            std::string_view value{ text.c_str() ? text.c_str() : "" };
            if (value.starts_with("<ID=")) if (const auto end = value.find('>'); end != std::string_view::npos) value.remove_prefix(end + 1);
            return std::string(value);
        }
    }

    bool install() noexcept
    {
        const auto base = REL::Module::get().base();
        for (const auto& native : kNatives) {
            if (std::memcmp(reinterpret_cast<const void*>(base + native.rva), native.bytes.data(), native.bytes.size()) != 0) {
                logger::warn("Weapon details unavailable: item card formula at {:X} does not match FO4VR 1.2.72", native.rva);
                return false;
            }
        }
        verified = true;
        return true;
    }

    std::optional<ui::WeaponInfo> describe(RE::PlayerCharacter& player, std::uint32_t form, std::uintptr_t stackIdentity) noexcept
    {
        if (!verified || !player.inventoryList || !form || !stackIdentity) return {};
        try {
            ui::WeaponInfo info;
            RE::TESAmmo* ammo{};
            bool found{};
            {
                const RE::BSAutoReadLock lock(player.inventoryList->rwLock);
                for (auto& item : player.inventoryList->data) {
                    if (!item.object || item.object->GetFormID() != form) continue;
                    auto* weapon = item.object->As<RE::TESObjectWEAP>();
                    if (!weapon) return {};
                    for (auto* stack = item.stackData.get(); stack && !found; stack = stack->nextStack.get()) {
                        if (reinterpret_cast<std::uintptr_t>(stack) != stackIdentity) continue;
                        found = true;
                        const auto* extra = stack->extra ? stack->extra->GetByType<RE::ExtraInstanceData>() : nullptr;
                        // A weapon stack's instance is always TESObjectWEAP::InstanceData.
                        auto* instance = extra ? static_cast<RE::TESObjectWEAP::InstanceData*>(extra->data.get()) : nullptr;
                        const RE::TESObjectWEAP::InstanceData& values = instance ? *instance : weapon->weaponData;
                        ammo = values.ammo;
                        info.capacity = values.ammoCapacity;
                        // The item card's own test: weapon types up to two-handed axe are melee.
                        info.melee = std::uint8_t(weapon->weaponData.type.get()) <= std::uint8_t(RE::WEAPON_TYPE::kTwoHandAxe);
                        ObjectInstance view{ weapon, instance };
                        if (info.melee) info.meleeSpeed = std::int8_t(at<std::int32_t (*)(RE::TESObjectWEAP*)>(kMeleeSpeed)(weapon));
                        else {
                            info.rateOfFire = at<float (*)(RE::TESObjectWEAP*, RE::TESObjectWEAP::InstanceData*)>(kRateOfFire)(weapon, instance);
                            info.range = at<float (*)(ObjectInstance*)>(kRange)(&view);
                            info.accuracy = at<float (*)(ObjectInstance*, RE::Actor*)>(kAccuracy)(&view, &player);
                        }
                        DamageList damage;
                        at<void (*)(RE::BGSInventoryItem*, RE::BGSInventoryItem::Stack*, DamageList*)>(kDamageTypes)(&item, stack, &damage);
                        for (const auto& entry : damage)
                            if (entry.first >= 1 && entry.first <= info.damage.size()) info.damage[entry.first - 1] = entry.second;
                        // The value formula reads the stack's extra data; a stack without any shows no value.
                        if (stack->extra) info.value = at<std::int32_t (*)(RE::TESBoundObject*, RE::ExtraDataList*)>(kValue)(item.object, stack->extra.get());
                    }
                    if (found) break;
                }
            }
            if (!found) return {};
            if (ammo) {
                info.usesAmmo = true;
                const char* name = static_cast<const RE::TESFullName&>(*ammo).GetFullName();
                info.ammo = name ? name : "";
                info.caliber = localized(ammo->shortDesc);
                if (info.caliber.empty()) info.caliber = info.ammo;
                // Counted after the read lock is released: the count takes it itself.
                info.ammoCount = at<std::uint32_t (*)(RE::TESObjectREFR*, RE::TESBoundObject*)>(kObjectCount)(&player, ammo);
            }
            return info;
        } catch (...) {
            return {};
        }
    }
}
