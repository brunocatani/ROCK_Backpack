#pragma once

#include <RPS/Runtime/SavedForm.h>

#include <cstdint>
#include <optional>

// The backpack's co-save forms by plugin and local ID (RPS SavedForm), so
// light plugins and load-order changes survive a load. Save and load
// callbacks only (game main thread); a directory is made per callback.
namespace rock_backpack::saved_forms
{
    namespace SF = RPS::Runtime::SavedForms;
    using Directory = SF::EngineFormDirectory<RE::TESDataHandler, RE::TESForm>;

    // A form the load order cannot name is written as none, which loads as 0,
    // as a raw ID F4SE could not remap did.
    inline bool write(const F4SE::SerializationInterface* serial, const Directory& directory, const std::uint32_t formID)
    {
        auto saved = SF::save(formID, directory);
        if (!saved) {
            logger::warn("Backpack co-save: form {:08X} names no loaded plugin; saved as none", formID);
            saved = SF::SavedForm{};
        }
        return SF::write(*saved, [&](const void* data, const std::uint32_t bytes) { return serial->WriteRecordData(data, bytes); });
    }

    // nullopt: the record is short or malformed. 0: no form, or one that no
    // longer resolves (logged with its plugin and local ID).
    inline std::optional<std::uint32_t> read(const F4SE::SerializationInterface* serial, const Directory& directory, std::uint32_t& remaining)
    {
        const auto saved = SF::read([&](void* data, const std::uint32_t bytes) { return serial->ReadRecordData(data, bytes); }, remaining);
        if (!saved) {
            return std::nullopt;
        }
        const auto resolved = SF::resolve(*saved, directory);
        if (!resolved && resolved.status != SF::Status::None) {
            logger::info("Backpack co-save: {} {:06X} {}", saved->file, saved->id, SF::statusName(resolved.status));
        }
        return resolved.formID;
    }

    // A raw read bounded by the record.
    template <class T>
    [[nodiscard]] bool take(const F4SE::SerializationInterface* serial, std::uint32_t& remaining, T& value)
    {
        if (remaining < sizeof(value) || serial->ReadRecordData(&value, sizeof(value)) != sizeof(value)) {
            return false;
        }
        remaining -= static_cast<std::uint32_t>(sizeof(value));
        return true;
    }
}
