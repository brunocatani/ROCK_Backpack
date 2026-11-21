#include "PreviewInventory.h"
#include "HolsterSlots.h"
#include <nlohmann/json.hpp>
#include <Windows.h>
#include <fstream>
#include <cmath>

namespace rock_backpack::ui
{
    bool savePreviewInventory(const Model& model, const std::filesystem::path& path)
    {
        try {
            if (path.empty() || !path.is_absolute() || !model.available) return false;
            nlohmann::json data{{"schema",5},{"columns",model.grid.columns()},{"rows",model.grid.rows()},{"holsters",model.holstersAvailable}};
            data["items"] = nlohmann::json::array();
            for (const auto& item : model.items) if (const auto* entry = model.grid.find(item.storageId)) {
                data["items"].push_back({{"id",entry->id},{"appearance",item.appearance},{"name",item.name},{"form",item.formId},
                    {"kind",unsigned(entry->kind)},{"category",unsigned(item.category)},{"count",entry->count},{"stack",entry->stackKey},
                    {"location",unsigned(entry->placement.location)},{"x",entry->placement.x},{"y",entry->placement.y},
                    {"rotated",entry->placement.rotated},{"weight",item.weight},{"usable",item.usable},{"equipped",item.equipped},{"holster",item.holster}});
                if (const auto& w = item.weapon)
                    data["items"].back()["weapon"] = {{"caliber",w->caliber},{"ammo",w->ammo},{"ammoCount",w->ammoCount},{"usesAmmo",w->usesAmmo},
                        {"damage",w->damage},{"melee",w->melee},{"rateOfFire",w->rateOfFire},{"range",w->range},{"accuracy",w->accuracy},
                        {"capacity",w->capacity},{"value",w->value},{"meleeSpeed",w->meleeSpeed}};
            }
            std::filesystem::create_directories(path.parent_path());
            auto temporary = path; temporary += L".tmp";
            { std::ofstream stream(temporary, std::ios::binary | std::ios::trunc); stream << data.dump(2); if (!stream) return false; }
            return MoveFileExW(temporary.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING) != 0;
        } catch (...) { return false; }
    }
    std::optional<Model> loadPreviewInventory(const std::filesystem::path& path)
    {
        try {
            std::error_code error;
            const auto bytes = std::filesystem::file_size(path, error);
            if (error || !bytes) return {};
            std::ifstream stream(path, std::ios::binary);
            const auto data = nlohmann::json::parse(stream, nullptr, false);
            if (data.is_discarded() || (data.at("schema") < 2 || data.at("schema") > 5)) return {};
            const auto columns = data.at("columns").get<unsigned>(), rows = data.at("rows").get<unsigned>();
            if (!columns || !rows || columns > 32 || rows > 32 || !data.at("items").is_array()) return {};
            Model result; result.generation = 1; result.available = true; result.holstersAvailable = data.value("holsters", false);
            result.grid = storage::Grid(columns, rows);
            result.status = "CAPTURED BACKPACK / DESKTOP SIMULATION  -  F5 reloads the last captured inventory and models.";
            for (const auto& value : data.at("items")) {
                Item item;
                item.storageId = value.at("id"); item.appearance = value.at("appearance");
                item.id = std::to_string(item.storageId); item.name = value.at("name"); item.formId = value.at("form");
                item.count = value.at("count"); item.weight = value.at("weight"); item.usable = value.at("usable");
                item.equipped=value.value("equipped",false); item.holster=value.value("holster",std::uint8_t{});
                if (const auto w = value.find("weapon"); w != value.end() && w->is_object()) {
                    WeaponInfo info;
                    info.caliber = w->value("caliber", std::string{}); info.ammo = w->value("ammo", std::string{});
                    info.ammoCount = w->value("ammoCount", 0u); info.usesAmmo = w->value("usesAmmo", false);
                    info.damage = w->value("damage", info.damage); info.melee = w->value("melee", false);
                    info.rateOfFire = w->value("rateOfFire", 0.f); info.range = w->value("range", 0.f); info.accuracy = w->value("accuracy", 0.f);
                    info.capacity = w->value("capacity", std::uint16_t{}); info.value = w->value("value", -1); info.meleeSpeed = w->value("meleeSpeed", std::int8_t{-1});
                    if (info.caliber.size() > 128 || info.ammo.size() > 256) return {};
                    item.weapon = std::move(info);
                }
                const auto kind = value.at("kind").get<unsigned>(), category = value.at("category").get<unsigned>(), location = value.at("location").get<unsigned>();
                if (kind > unsigned(storage::Kind::Knife) || category >= 6 || item.holster > holster_slots::kCount || location > unsigned(data.at("schema")==5?storage::Location::Holstered:data.at("schema")==4?storage::Location::Equipped:data.at("schema")==3?storage::Location::Overflow:storage::Location::RetiredLegHolster) ||
                    item.name.size() > 512 || !std::isfinite(item.weight) || item.weight < 0) return {};
                item.category = inventory_policy::Category(category);
                storage::Entry entry{item.storageId, storage::Kind(kind), item.count, value.at("stack").get<std::uint64_t>(),
                    {storage::savedLocation(std::uint8_t(location)), value.at("x").get<unsigned>(), value.at("y").get<unsigned>(), value.at("rotated").get<bool>()}};
                if (result.grid.insert(entry) != storage::Result::Ok) return {};
                result.weight += item.weight * item.count; result.items.push_back(std::move(item));
            }
            result.indexItems(); return result;
        } catch (...) { return {}; }
    }
}
