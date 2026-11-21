#include "PanelView.h"
#include "Theme.h"
#include "HolsterSlots.h"
#include <RPS_UI_Framework/ThemeStyle.h>
#include <algorithm>
#include <array>
#include <cfloat>
#include <climits>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <string_view>

namespace rock_backpack::ui
{
    // RPS UI has already styled the panel's context with the theme and made its
    // Interface face the default; the desktop preview gets the same style here.
    void initializeStyle()
    {
        auto& io = ImGui::GetIO();
        io.IniFilename = nullptr; io.LogFilename = nullptr;
        rpsui::imgui_host::applyTheme(theme::current());
    }
    namespace
    {
        using rpsui::api::framework::FontRole;
        const rpsui::api::framework::Theme& roles() { return theme::current(); }
        ImU32 ink(float alpha = 1.f) { return theme::packed(roles().text, alpha); }
        ImU32 muted(float alpha = 1.f) { return theme::packed(roles().textMuted, alpha); }
        ImU32 accent(float alpha = 1.f) { return theme::packed(roles().accent, alpha); }
        ImU32 edge() { return theme::packed(roles().border); }
        ImU32 rule() { return theme::packed(roles().divider); }
        struct Rect {
            ImVec2 min, max;
            bool contains(ImVec2 p) const { return p.x >= min.x && p.y >= min.y && p.x < max.x && p.y < max.y; }
            float width() const { return max.x - min.x; }
            float height() const { return max.y - min.y; }
            Rect inset(float x, float y) const { return {{min.x + x, min.y + y}, {max.x - x, max.y - y}}; }
        };

        // Layout in the panel's 1000 x 840 units: a title bar, the exterior or
        // body column on the left, the interior on the right, and the selected
        // item across the bottom.
        constexpr float kTitleRule = 82, kColumnTop = 96, kContentTop = 154, kContentBottom = 556, kDetailRule = 570;
        constexpr float kInteriorLeft = 362, kInteriorRight = 980;
        constexpr Rect kRifleLeft{{20, kContentTop}, {112, 470}}, kRifleRight{{238, kContentTop}, {330, 470}}, kBottomMount{{20, 482}, {330, kContentBottom}};
        constexpr Rect kExteriorChip{{20, kColumnTop}, {172, 142}}, kBodyChip{{178, kColumnTop}, {330, 142}};
        constexpr Rect kClose{{926, 14}, {980, 68}};
        constexpr Rect kPicture{{20, 584}, {226, 746}};
        constexpr float kWeaponTop = 656, kWeaponBottom = 746, kStatusTop = 812;
        constexpr std::array<std::string_view, 6> kDamageTypes{"Physical", "Poison", "Fire", "Energy", "Cryo", "Radiation"};
        constexpr std::array<std::string_view, 5> kMeleeSpeeds{"Very slow", "Slow", "Medium", "Fast", "Very fast"};

        ImVec2 measure(FontRole role, float size, std::string_view text, float wrap = 0)
        { return theme::font(role)->CalcTextSizeA(size, FLT_MAX, wrap, text.data(), text.data() + text.size()); }
        void write(ImDrawList* draw, FontRole role, float size, ImVec2 at, ImU32 color, std::string_view text, float wrap = 0)
        { draw->AddText(theme::font(role), size, at, color, text.data(), text.data() + text.size(), wrap); }
        // One line inside rect, shrunk toward the theme's small size when it is
        // too wide and clipped below that; align 0 is left, .5 centred.
        void fitted(ImDrawList* draw, FontRole role, float size, Rect rect, ImU32 color, std::string_view text, float align = 0)
        {
            const float smallest = (std::min)(size, roles().smallFontSize);
            auto extent = measure(role, size, text);
            if (extent.x > rect.width() && extent.x > 0) {
                size = (std::max)(smallest, size * rect.width() / extent.x);
                extent = measure(role, size, text);
            }
            draw->PushClipRect(rect.min, rect.max, true);
            write(draw, role, size, {rect.min.x + (std::max)(0.f, rect.width() - extent.x) * align, rect.min.y + (rect.height() - extent.y) * .5f}, color, text);
            draw->PopClipRect();
        }
        // The settings menu's box: an accent tint and doubled accent outline
        // when chosen, a lighter tint under the pointer.
        void card(ImDrawList* draw, Rect rect, bool chosen, bool hovered, bool filled = true)
        {
            const auto& t = roles();
            if (filled) draw->AddRectFilled(rect.min, rect.max, theme::packed(t.surface), t.rounding);
            if (chosen || hovered) draw->AddRectFilled(rect.min, rect.max, accent(chosen ? .20f : .12f), t.rounding);
            draw->AddRect(rect.min, rect.max, chosen ? accent() : edge(), t.rounding, chosen ? t.borderWidth * 2 : t.borderWidth);
        }
        bool chip(const char* id, Rect rect, std::string_view label, bool chosen, ImU32 idle = 0)
        {
            ImGui::SetCursorScreenPos(rect.min);
            const bool clicked = ImGui::InvisibleButton(id, {rect.width(), rect.height()});
            const bool hovered = ImGui::IsItemHovered();
            auto* draw = ImGui::GetWindowDrawList();
            card(draw, rect, chosen, hovered);
            fitted(draw, FontRole::Interface, roles().fontSize + 2, rect.inset(12, 0), chosen || hovered ? accent() : idle ? idle : muted(), label, .5f);
            return clicked;
        }
        // A pressable action. The primary one is the page's solid accent fill.
        bool button(const char* id, Rect rect, std::string_view label, bool enabled = true, bool primary = false)
        {
            ImGui::SetCursorScreenPos(rect.min);
            ImGui::BeginDisabled(!enabled);
            const bool clicked = ImGui::InvisibleButton(id, {rect.width(), rect.height()});
            const bool hovered = enabled && ImGui::IsItemHovered(), held = enabled && ImGui::IsItemActive();
            ImGui::EndDisabled();
            const auto& t = roles();
            auto* draw = ImGui::GetWindowDrawList();
            ImU32 color{};
            if (primary && enabled) {
                draw->AddRectFilled(rect.min, rect.max, theme::packed(t.accent, held ? .75f : hovered ? 1.f : .88f), t.rounding);
                color = theme::packed(t.onAccent);
            } else {
                draw->AddRectFilled(rect.min, rect.max, theme::packed(held ? t.pressed : hovered ? t.hover : t.surface), t.rounding);
                draw->AddRect(rect.min, rect.max, hovered ? accent() : edge(), t.rounding, t.borderWidth);
                color = !enabled ? theme::packed(t.textDisabled) : hovered ? accent() : ink();
            }
            fitted(draw, FontRole::Interface, t.fontSize, rect.inset(10, 0), color, label, .5f);
            return clicked && enabled;
        }
        ImU32 mixed(const rpsui::api::framework::ThemeColor& from, const rpsui::api::framework::ThemeColor& to, float amount, float alpha = 1.f)
        {
            return ImGui::ColorConvertFloat4ToU32({from.r + (to.r - from.r) * amount, from.g + (to.g - from.g) * amount,
                from.b + (to.b - from.b) * amount, alpha});
        }
        // Item models are mostly dark metal and cloth. A neutral grey studio
        // backdrop, lighter at the top and only lightly tinted by the theme,
        // keeps them readable on the dark panel instead of black on black.
        void itemBackdrop(ImDrawList* draw, Rect rect, bool busy)
        {
            const auto& t = roles();
            if (busy) { draw->AddRectFilled(rect.min, rect.max, theme::packed(t.pending, .2f), t.rounding); return; }
            constexpr rpsui::api::framework::ThemeColor light{ .50f, .52f, .50f, 1.f }, dark{ .27f, .29f, .28f, 1.f };
            const auto top = mixed(light, t.text, .10f), bottom = mixed(dark, t.text, .06f);
            draw->AddRectFilledMultiColor(rect.min, rect.max, top, top, bottom, bottom);
        }
        // Fits the picture into rect, keeping its aspect; turn draws it rotated a quarter.
        void itemPicture(ImDrawList* draw, Rect rect, const ItemImage& image, bool turn, float inset)
        {
            const auto width = float(turn ? image.height : image.width), height = float(turn ? image.width : image.height);
            const float scale = (std::min)((rect.width() - inset * 2) / width, (rect.height() - inset * 2) / height);
            const ImVec2 p{(rect.min.x + rect.max.x - width * scale) * .5f, (rect.min.y + rect.max.y - height * scale) * .5f};
            const ImVec2 end{p.x + width * scale, p.y + height * scale};
            const auto texture = reinterpret_cast<ImTextureID>(image.view.Get());
            if (turn) draw->AddImageQuad(texture, p, {end.x, p.y}, end, {p.x, end.y}, {0, 1}, {0, 0}, {1, 0}, {1, 1});
            else draw->AddImage(texture, p, end);
        }
        bool drawable(const ItemImage* image) { return image && image->view && image->width && image->height; }
        const Item* itemFor(const Model& model, storage::ItemId id)
        {
            const auto it = model.itemByStorageId.find(id);
            return it == model.itemByStorageId.end() ? nullptr : &model.items[it->second];
        }
        std::string_view placeName(const storage::Entry& entry, const Item& item)
        {
            switch (entry.placement.location) {
            case storage::Location::LeftRifle: return "Left mount";
            case storage::Location::RightRifle: return "Right mount";
            case storage::Location::Pistol: return "Bottom mount";
            case storage::Location::Overflow: return "Overflow";
            case storage::Location::Equipped: return "In hand";
            case storage::Location::Holstered: return holster_slots::name(item.holster);
            default: return "In the bag";
            }
        }
    }

    bool drawInventoryButton(float inventoryFullSeconds)
    {
        ImGui::SetNextWindowPos({0,0}); ImGui::SetNextWindowSize({float(kButtonWidth),float(kButtonHeight)});
        ImGui::Begin("Backpack inventory control", nullptr, ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoSavedSettings);
        const Rect face{{8,8},{float(kButtonWidth-8),float(kButtonHeight-8)}};
        ImGui::SetCursorScreenPos(face.min);
        const bool pressed = ImGui::InvisibleButton("##Inventory", {face.width(), face.height()});
        const bool hovered = ImGui::IsItemHovered();
        auto* draw = ImGui::GetWindowDrawList();
        card(draw, face, false, hovered);
        const float lift = inventoryFullSeconds > 0 ? 20.f : 0.f;
        fitted(draw, FontRole::Strong, 52, {{face.min.x, face.min.y - lift}, {face.max.x, face.max.y - lift}}, hovered ? accent() : ink(), "Inventory", .5f);
        if (inventoryFullSeconds > 0) {
            const float alpha = std::clamp(inventoryFullSeconds / .35f, 0.f, 1.f);
            fitted(draw, FontRole::Interface, 26, {{face.min.x, face.max.y - 64}, {face.max.x, face.max.y - 20}},
                theme::packed(roles().pending, alpha), "Inventory full", .5f);
        }
        ImGui::End();
        const auto mouse = ImGui::GetIO().MousePos;
        if (mouse.x >= 0 && mouse.y >= 0 && mouse.x <= kButtonWidth && mouse.y <= kButtonHeight) {
            auto* foreground = ImGui::GetForegroundDrawList();
            foreground->AddCircleFilled(mouse,12,theme::packed(roles().background,.9f));
            foreground->AddCircle(mouse,9,ink(),24,3);
            foreground->AddCircleFilled(mouse,3,ink());
        }
        return pressed;
    }

    std::optional<Action> drawPanel(const Model& model, ViewState& state,
        const IconTextures&, Hand hand, const ItemImage* stimpak, const char*, std::span<const ItemPicture> pictures)
    {
        std::optional<Action> action;
        if (state.dragHand != hand) {
            state.pressed = 0; state.dragging = false; state.dragHand = hand;
        }
        if (state.modelGeneration != model.generation) {
            state.pressed = 0; state.dragging = false; state.modelGeneration = model.generation;
            state.selectedIndex = model.items.size();
            for (std::size_t i = 0; i < model.items.size(); ++i) if (model.items[i].id == state.selected) state.selectedIndex = i;
        }
        // Overflow is offered only while something actually overflows.
        if (model.overflow.empty()) state.overflow = false;
        const auto submit = [&](const Item* item, ActionKind kind, storage::Placement destination = {}, storage::ItemId target = 0, unsigned quantity = 1) {
            if (action || hand == Hand::None || !model.available || (item && (item->id.empty() || item->id.size() >= Action{}.rowId.size()))) return;
            Action value{.kind = kind, .generation = model.generation, .presentation = state.presentation, .hand = hand,
                .target = target, .destination = destination, .quantity = quantity};
            if (item) std::memcpy(value.rowId.data(), item->id.data(), item->id.size());
            action = value;
        };
        const auto select = [&](const Item& item) {
            state.selected = item.id; state.selectedIndex = static_cast<std::size_t>(&item - model.items.data());
        };
        state.missingPictures.clear();
        const auto imageFor = [&](const Item& item) -> const ItemImage* {
            for (const auto& picture : pictures) if (picture.appearance == item.appearance && picture.image) return picture.image.get();
            if (item.formId == kStimpakForm && stimpak) return stimpak;
            if (item.appearance && std::find(state.missingPictures.begin(), state.missingPictures.end(), item.appearance) == state.missingPictures.end())
                state.missingPictures.push_back(item.appearance);
            return nullptr;
        };
        // An item's picture filling rect, or its actual name when no picture
        // exists yet; never an unrelated stand-in icon.
        // A weapon's caliber at the right of a slot's caption line.
        const auto caliberTag = [&](ImDrawList* draw, Rect slot, const Item& item, float captionWidth) {
            if (!item.weapon || !item.weapon->usesAmmo) return;
            fitted(draw, FontRole::Interface, roles().smallFontSize, {{slot.min.x + captionWidth + 18, slot.min.y + 3}, {slot.max.x - 8, slot.min.y + 26}}, accent(), item.weapon->caliber, 1.f);
        };
        const auto showItem = [&](ImDrawList* draw, Rect rect, const Item& item, bool busy, bool turn, float inset, bool named = true) {
            if (const auto* image = imageFor(item); drawable(image)) { itemBackdrop(draw, rect, busy); itemPicture(draw, rect, *image, turn, inset); }
            else {
                draw->AddRectFilled(rect.min, rect.max, theme::packed(roles().background), roles().rounding * .5f);
                draw->AddRectFilled(rect.min, rect.max, busy ? theme::packed(roles().pending, .2f) : theme::packed(roles().selected), roles().rounding * .5f);
                if (named) {
                    draw->PushClipRect(rect.inset(4, 3).min, rect.inset(4, 3).max, true);
                    write(draw, FontRole::Interface, roles().smallFontSize, {rect.min.x + 6, rect.min.y + 4}, ink(), item.name, rect.width() - 12);
                    draw->PopClipRect();
                }
            }
        };

        ImGui::SetNextWindowPos({0, 0}); ImGui::SetNextWindowSize({float(kWidth), float(kHeight)});
        ImGui::Begin("Backpack", nullptr, ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoSavedSettings);
        auto* draw = ImGui::GetWindowDrawList();
        const auto& t = roles();
        const auto pointer = ImGui::GetIO().MousePos;

        // Title bar.
        write(draw, FontRole::Interface, 16, {24, 14}, accent(), "ROCK BACKPACK");
        write(draw, FontRole::Strong, 32, {24, 34}, ink(), "Military Backpack");
        {
            // What the pack holds, and apart from it what the body carries.
            char pack[32], body[32];
            std::snprintf(pack, sizeof(pack), "%.1f", model.packWeight);
            std::snprintf(body, sizeof(body), "%.1f", model.carriedWeight);
            float right = kClose.min.x - 24;
            for (const auto& [caption, value] : {std::pair{"PACK", pack}, std::pair{"ON YOU", body}}) {
                const float width = (std::max)(measure(FontRole::Interface, t.smallFontSize, caption).x, measure(FontRole::Strong, 28, value).x);
                write(draw, FontRole::Interface, t.smallFontSize, {right - width, 14}, muted(), caption);
                write(draw, FontRole::Strong, 28, {right - width, 36}, ink(), value);
                right -= width + 32;
            }
        }
        if (button("##close", kClose, "X")) submit(nullptr, ActionKind::Close);
        draw->AddLine({0, kTitleRule}, {float(kWidth), kTitleRule}, rule());

        // Left column: the bag's exterior mounts, or what is carried on the body.
        if (chip("##exterior", kExteriorChip, "Backpack", !state.body)) state.body = false;
        if (chip("##body", kBodyChip, "On you", state.body)) state.body = true;
        draw->AddLine({346, kColumnTop}, {346, kContentBottom}, rule());
        if (!state.body) {
            for (const auto& [rect, label] : {std::pair{kRifleLeft, "Left"}, std::pair{kRifleRight, "Right"}, std::pair{kBottomMount, "Bottom"}}) {
                card(draw, rect, false, false);
                const auto location = rect.min.x == kRifleLeft.min.x && rect.max.y == kRifleLeft.max.y ? storage::Location::LeftRifle :
                    rect.min.x == kRifleRight.min.x ? storage::Location::RightRifle : storage::Location::Pistol;
                // An occupied mount's caption is its weapon's caliber instead.
                const auto* mounted = model.grid.at(location);
                const auto* item = mounted ? itemFor(model, mounted->id) : nullptr;
                if (!item || !item->weapon || !item->weapon->usesAmmo)
                    write(draw, FontRole::Interface, t.smallFontSize, {rect.min.x + 10, rect.min.y + 5}, muted(), label);
            }
        } else {
            const auto carried = [&](bool holstered, std::uint8_t slot) -> const Item* {
                for (const auto index : model.carried) {
                    const auto* entry = model.grid.find(model.items[index].storageId);
                    if (entry && (entry->placement.location == storage::Location::Holstered) == holstered && (!holstered || model.items[index].holster == slot))
                        return &model.items[index];
                }
                return nullptr;
            };
            const auto bodySlot = [&](const char* id, Rect rect, std::string_view label, const Item* item) {
                ImGui::SetCursorScreenPos(rect.min);
                const bool clicked = ImGui::InvisibleButton(id, {rect.width(), rect.height()});
                const bool hovered = item && ImGui::IsItemHovered();
                const bool chosen = item && state.selected == item->id;
                card(draw, rect, chosen, hovered);
                write(draw, FontRole::Interface, t.smallFontSize, {rect.min.x + 10, rect.min.y + 5}, chosen || hovered ? accent() : muted(), label);
                const Rect inner{{rect.min.x + 6, rect.min.y + 28}, {rect.max.x - 6, rect.max.y - 6}};
                if (item) { showItem(draw, inner, *item, false, false, 3); caliberTag(draw, rect, *item, measure(FontRole::Interface, t.smallFontSize, label).x); }
                else fitted(draw, FontRole::Interface, t.smallFontSize, inner, theme::packed(t.textDisabled), "Empty", .5f);
                if (clicked && item) select(*item);
            };
            bodySlot("##hand", {{20, kContentTop}, {330, 224}}, "In hand", carried(false, 0));
            if (model.holstersAvailable) {
                // Laid out as worn: shoulders, chest, hips, then the lower back.
                constexpr std::array<std::pair<std::uint8_t, Rect>, 7> slots{{
                    {1, {{20, 232}, {172, 307}}}, {2, {{178, 232}, {330, 307}}},
                    {6, {{20, 315}, {172, 390}}}, {7, {{178, 315}, {330, 390}}},
                    {3, {{20, 398}, {172, 473}}}, {4, {{178, 398}, {330, 473}}},
                    {5, {{20, 481}, {330, kContentBottom}}}}};
                for (const auto& [slot, rect] : slots) {
                    char id[16]; std::snprintf(id, sizeof(id), "##holster%u", unsigned(slot));
                    bodySlot(id, rect, holster_slots::name(slot), carried(true, slot));
                }
            } else {
                const auto text = "Virtual Holsters is not loaded. Only the weapon in your hand is carried outside the backpack.";
                write(draw, FontRole::Interface, t.smallFontSize, {24, 244}, muted(), text, 300);
            }
        }

        // Right column: the interior grid, or the overflow that did not fit.
        const float cell = std::floor((std::min)((kInteriorRight - kInteriorLeft) / (std::max)(1u, model.grid.columns()),
            (kContentBottom - kContentTop) / (std::max)(1u, model.grid.rows())));
        // The board is centred in its column; its title and overflow chip align to it.
        const ImVec2 origin{std::floor(kInteriorLeft + (kInteriorRight - kInteriorLeft - cell * model.grid.columns()) * .5f), kContentTop};
        const Rect board{origin, {origin.x + cell * model.grid.columns(), origin.y + cell * model.grid.rows()}};
        const Rect overflowChip{{board.max.x - 190, kColumnTop}, {board.max.x, 142}};
        {
            unsigned used{};
            for (const auto index : model.grid.spatialIndices()) {
                const auto& entry = model.grid.entries()[index];
                if (entry.placement.location != storage::Location::Interior) continue;
                const auto size = storage::footprint(entry.kind, entry.placement.rotated); used += size.width * size.height;
            }
            const char* title = state.overflow ? "Overflow" : "Interior";
            write(draw, FontRole::Strong, 26, {board.min.x, 104}, ink(), title);
            char detail[64];
            if (state.overflow) std::snprintf(detail, sizeof(detail), "Did not fit");
            else std::snprintf(detail, sizeof(detail), "%u of %u cells", used, model.grid.columns() * model.grid.rows());
            const float x = board.min.x + measure(FontRole::Strong, 26, title).x + 16;
            fitted(draw, FontRole::Interface, t.fontSize, {{x, 104}, {model.overflow.empty() ? board.max.x : overflowChip.min.x - 10, 134}}, muted(), detail);
        }
        if (!model.overflow.empty()) {
            char label[48];
            if (state.overflow) std::snprintf(label, sizeof(label), "Back to bag");
            else std::snprintf(label, sizeof(label), "Overflow (%zu)", model.overflow.size());
            if (chip("##overflow", overflowChip, label, state.overflow, theme::packed(t.pending))) {
                state.overflow = !state.overflow; state.pressed = 0; state.dragging = false;
            }
        }
        if (!state.overflow) for (unsigned y = 0; y < model.grid.rows(); ++y) for (unsigned x = 0; x < model.grid.columns(); ++x) {
            const ImVec2 p{origin.x + x * cell, origin.y + y * cell};
            draw->AddRectFilled(p, {p.x + cell, p.y + cell}, theme::packed(t.surface));
            draw->AddRect(p, {p.x + cell, p.y + cell}, rule());
        }
        if (!state.overflow) draw->AddRect(board.min, board.max, edge(), 0, t.borderWidth);

        const auto rectangle = [&](const storage::Entry& entry) {
            switch (entry.placement.location) {
            case storage::Location::LeftRifle: return kRifleLeft;
            case storage::Location::RightRifle: return kRifleRight;
            case storage::Location::Pistol: return kBottomMount;
            default: {
                const auto size = storage::footprint(entry.kind, entry.placement.rotated);
                const ImVec2 p{origin.x + cell * entry.placement.x, origin.y + cell * entry.placement.y};
                return Rect{p, {p.x + cell * size.width, p.y + cell * size.height}};
            }
            }
        };
        const storage::Entry* hovered{};
        for (const auto index : model.grid.spatialIndices()) {
            const auto& entry = model.grid.entries()[index];
            const bool interior = entry.placement.location == storage::Location::Interior;
            if ((state.overflow && interior) || (state.body && !interior)) continue;
            const auto* item = itemFor(model, entry.id); if (!item) continue;
            const auto rect = rectangle(entry);
            const bool turn = entry.placement.rotated || entry.placement.location == storage::Location::LeftRifle || entry.placement.location == storage::Location::RightRifle;
            // A mount keeps its caption above the item, like the body slots.
            const Rect area = interior ? rect.inset(2, 2) : Rect{{rect.min.x + 6, rect.min.y + 28}, {rect.max.x - 6, rect.max.y - 6}};
            showItem(draw, area, *item, entry.busy, turn, 4);
            if (!interior && item->weapon && item->weapon->usesAmmo)
                fitted(draw, FontRole::Interface, t.smallFontSize, {{rect.min.x + 10, rect.min.y + 3}, {rect.max.x - 8, rect.min.y + 26}}, accent(), item->weapon->caliber);
            if (entry.count > 1) {
                char number[24]; std::snprintf(number, sizeof(number), "%u", entry.count);
                const auto extent = measure(FontRole::Mono, t.smallFontSize, number);
                const ImVec2 at{rect.max.x - extent.x - 6, rect.max.y - extent.y - 4};
                draw->AddRectFilled({at.x - 3, at.y - 1}, {rect.max.x - 3, rect.max.y - 3}, theme::packed(t.background, .78f), t.rounding * .5f);
                write(draw, FontRole::Mono, t.smallFontSize, at, ink(), number);
            }
            const bool chosen = state.selected == item->id;
            draw->AddRect(rect.min, rect.max, chosen ? accent() : edge(), t.rounding * .5f, chosen ? t.borderWidth * 2 + 1 : t.borderWidth);
            if (rect.contains(pointer)) hovered = &entry;
        }
        if (state.overflow) {
            ImGui::SetCursorPos(board.min);
            ImGui::BeginChild("Overflow items", {board.width(), kContentBottom - kContentTop}, ImGuiChildFlags_None);
            constexpr float row = 70;
            ImGui::PushStyleVar(ImGuiStyleVar_ItemSpacing, {0, 6});
            ImGuiListClipper clipper;
            clipper.Begin(int(model.overflow.size()), row);
            while (clipper.Step()) for (int line = clipper.DisplayStart; line < clipper.DisplayEnd; ++line) {
                const auto& item = model.items[model.overflow[std::size_t(line)]];
                const auto* entry = model.grid.find(item.storageId); if (!entry) continue;
                ImGui::PushID(item.id.c_str());
                const auto p = ImGui::GetCursorScreenPos();
                const float width = ImGui::GetContentRegionAvail().x;
                (void)ImGui::InvisibleButton("##row", {width, row - 6});
                const bool rowHovered = ImGui::IsItemHovered();
                if (ImGui::IsItemClicked(ImGuiMouseButton_Left)) {
                    select(item);
                    if (!entry->busy) { state.pressed = entry->id; state.pressPosition = pointer; state.rotated = entry->placement.rotated; state.offsetX = state.offsetY = 0; }
                }
                auto* list = ImGui::GetWindowDrawList();
                const Rect box{p, {p.x + width, p.y + row - 6}};
                card(list, box, state.selected == item.id, rowHovered);
                showItem(list, {{p.x + 8, p.y + 6}, {p.x + 148, p.y + row - 12}}, item, entry->busy, false, 3, false);
                char meta[48]; std::snprintf(meta, sizeof(meta), "x%u   %.1f", entry->count, item.weight * entry->count);
                const float metaWidth = measure(FontRole::Mono, t.fontSize, meta).x;
                fitted(list, FontRole::Interface, t.fontSize, {{p.x + 162, p.y}, {box.max.x - metaWidth - 24, box.max.y}}, ink(), item.name);
                write(list, FontRole::Mono, t.fontSize, {box.max.x - metaWidth - 14, p.y + (row - 6 - t.fontSize) * .5f}, muted(), meta);
                ImGui::PopID();
            }
            ImGui::PopStyleVar();
            ImGui::EndChild();
        }
        if (hovered && !state.dragging) if (const auto* item = itemFor(model, hovered->id)) {
            ImGui::BeginTooltip(); ImGui::TextUnformatted(item->name.c_str());
            if (const auto* image = imageFor(*item); drawable(image)) {
                const auto p = ImGui::GetCursorScreenPos();
                const Rect area{p, {p.x + 220, p.y + 110}};
                auto* tip = ImGui::GetWindowDrawList();
                itemBackdrop(tip, area, false); itemPicture(tip, area, *image, false, 6);
                ImGui::Dummy({220, 110});
            }
            ImGui::TextDisabled("x%u   %.2f weight", hovered->count, item->weight * hovered->count);
            if (item->weapon && item->weapon->usesAmmo) ImGui::Text("Ammo: %s   x%u", item->weapon->caliber.c_str(), item->weapon->ammoCount);
            if (hovered->busy) ImGui::TextUnformatted("Transfer in progress");
            ImGui::EndTooltip();
        }
        if (hovered && ImGui::IsMouseClicked(ImGuiMouseButton_Left) && !hovered->busy) {
            select(*itemFor(model, hovered->id));
            state.pressed = hovered->id; state.pressPosition = pointer; state.rotated = hovered->placement.rotated;
            state.offsetX = state.offsetY = 0;
            if (hovered->placement.location == storage::Location::Interior) {
                state.offsetX = unsigned((pointer.x - origin.x) / cell) - hovered->placement.x;
                state.offsetY = unsigned((pointer.y - origin.y) / cell) - hovered->placement.y;
            }
        }
        if (state.pressed && ImGui::IsMouseDown(ImGuiMouseButton_Left) && ImGui::IsMouseDragging(ImGuiMouseButton_Left, 5)) {
            // Dragging an overflow item brings the bag back under the pointer.
            if (!state.dragging && state.overflow) state.overflow = false;
            state.dragging = true;
        }
        const auto* dragged = model.grid.find(state.pressed);
        // RPS UI keeps feeding a press that began on the panel after the ray
        // leaves it, so a release beyond the panel's edge drops the item.
        const bool pointerOutside = pointer.x > -FLT_MAX * .5f &&
            (pointer.x < 0 || pointer.y < 0 || pointer.x >= float(kWidth) || pointer.y >= float(kHeight));
        std::string dragStatus;
        if (state.dragging && dragged && pointerOutside) {
            const auto* item = itemFor(model, dragged->id);
            dragStatus = "Release to drop " + (item ? item->name : std::string("the item"));
            draw->AddRect({2, 2}, {float(kWidth) - 2, float(kHeight) - 2}, theme::packed(t.pending), t.rounding, 4.f);
            if (ImGui::IsMouseReleased(ImGuiMouseButton_Left)) submit(item, ActionKind::Drop);
        } else if (state.dragging && dragged) {
            dragStatus = "Drag beyond the panel's edge to drop";
            if (ImGui::IsKeyPressed(ImGuiKey_R, false)) { state.rotated = !state.rotated; std::swap(state.offsetX, state.offsetY); }
            std::optional<storage::Placement> destination;
            if (!state.body && kRifleLeft.contains(pointer)) destination = storage::Placement{storage::Location::LeftRifle};
            else if (!state.body && kRifleRight.contains(pointer)) destination = storage::Placement{storage::Location::RightRifle};
            else if (!state.body && kBottomMount.contains(pointer)) destination = storage::Placement{storage::Location::Pistol};
            else if (!state.overflow && board.contains(pointer)) {
                const auto x = unsigned((pointer.x - origin.x) / cell), y = unsigned((pointer.y - origin.y) / cell);
                if (x >= state.offsetX && y >= state.offsetY) destination = storage::Placement{storage::Location::Interior, x - state.offsetX, y - state.offsetY, state.rotated};
            }
            if (destination) {
                auto ghost = *dragged; ghost.placement = *destination;
                const bool legal = model.grid.fits(ghost.kind, *destination, ghost.id) == storage::Result::Ok &&
                    (destination->location == storage::Location::Interior || ghost.count == 1);
                const auto rect = rectangle(ghost);
                draw->AddRectFilled(rect.min, rect.max, legal ? theme::packed(t.success, .25f) : theme::packed(t.invalid, .3f), t.rounding * .5f);
                draw->AddRect(rect.min, rect.max, legal ? accent() : theme::packed(t.invalid), t.rounding * .5f, 2.f);
                if (ImGui::IsMouseReleased(ImGuiMouseButton_Left)) {
                    if (legal) submit(itemFor(model, dragged->id), ActionKind::Move, *destination);
                    else if (hovered && hovered->id != dragged->id && hovered->stackKey && hovered->stackKey == dragged->stackKey &&
                        hovered->placement.location == storage::Location::Interior && dragged->placement.location == storage::Location::Interior)
                        submit(itemFor(model, dragged->id), ActionKind::Merge, {}, hovered->id);
                }
            }
        }
        if (ImGui::IsMouseReleased(ImGuiMouseButton_Left) || !ImGui::IsMouseDown(ImGuiMouseButton_Left)) { state.pressed = 0; state.dragging = false; }

        // The selected item.
        draw->AddLine({0, kDetailRule}, {float(kWidth), kDetailRule}, rule());
        const Item* selected = state.selectedIndex < model.items.size() ? &model.items[state.selectedIndex] : nullptr;
        const auto* selectedEntry = selected ? model.grid.find(selected->storageId) : nullptr;
        if (selectedEntry && selectedEntry->kind == storage::Kind::Misc) selectedEntry = nullptr;
        float statusLeft = 24;
        if (selected && selectedEntry) {
            statusLeft = 242;
            const auto* weaponInfo = selected->weapon ? &*selected->weapon : nullptr;
            card(draw, kPicture, false, false, false);
            showItem(draw, kPicture.inset(1, 1), *selected, selectedEntry->busy, false, 8);
            fitted(draw, FontRole::Strong, 28, {{242, 580}, {980, 616}}, ink(), selected->name);
            char meta[128];
            const auto where = placeName(*selectedEntry, *selected);
            std::snprintf(meta, sizeof(meta), "%.*s   Quantity %u   Weight %.2f%s", int(where.size()), where.data(), selectedEntry->count,
                selected->weight * selectedEntry->count, selectedEntry->kind == storage::Kind::Armor && selected->equipped ? "   Worn" : "");
            fitted(draw, FontRole::Interface, t.fontSize, {{242, 618}, {980, 644}}, muted(), meta);
            if (weaponInfo) {
                // The ammunition first and large, so it can be matched against
                // ammo on the ground at a glance; then the item card's numbers.
                if (weaponInfo->usesAmmo) {
                    const Rect ammo{{242, kWeaponTop}, {470, kWeaponBottom}};
                    card(draw, ammo, true, false);
                    write(draw, FontRole::Interface, t.smallFontSize, {ammo.min.x + 12, ammo.min.y + 5}, muted(), "AMMO");
                    char carried[24]; std::snprintf(carried, sizeof(carried), "x%u", weaponInfo->ammoCount);
                    const float countWidth = measure(FontRole::Mono, t.fontSize, carried).x;
                    write(draw, FontRole::Mono, t.fontSize, {ammo.max.x - countWidth - 12, ammo.min.y + 5}, weaponInfo->ammoCount ? ink() : theme::packed(t.invalid), carried);
                    fitted(draw, FontRole::Strong, 34, {{ammo.min.x + 12, ammo.min.y + 26}, {ammo.max.x - 12, ammo.min.y + 64}}, accent(), weaponInfo->caliber);
                    if (weaponInfo->ammo != weaponInfo->caliber)
                        fitted(draw, FontRole::Interface, t.smallFontSize, {{ammo.min.x + 12, ammo.min.y + 64}, {ammo.max.x - 12, ammo.max.y - 4}}, muted(), weaponInfo->ammo);
                }
                // Stat cells: a caption over its value, four columns in two rows.
                const float left = weaponInfo->usesAmmo ? 482.f : 242.f;
                const float column = (980.f - left - 3 * 6) / 4;
                const auto stat = [&](unsigned col, unsigned row, unsigned span, std::string_view caption, std::string_view value, std::string_view extra = {}) {
                    const Rect box{{left + col * (column + 6), kWeaponTop + row * 46}, {left + (col + span) * (column + 6) - 6, kWeaponTop + row * 46 + 44}};
                    card(draw, box, false, false);
                    write(draw, FontRole::Interface, t.smallFontSize - 2, {box.min.x + 8, box.min.y + 2}, muted(), caption);
                    const float valueWidth = measure(FontRole::Strong, 22, value).x;
                    write(draw, FontRole::Strong, 22, {box.min.x + 8, box.min.y + 18}, ink(), value);
                    if (!extra.empty()) fitted(draw, FontRole::Interface, t.smallFontSize, {{box.min.x + valueWidth + 16, box.min.y + 18}, {box.max.x - 6, box.max.y - 2}}, accent(.9f), extra);
                };
                char text[48], extra[96]{};
                // Damage: the first type the weapon deals, then every other type it adds.
                std::size_t first = weaponInfo->damage.size();
                for (std::size_t i = 0; i < weaponInfo->damage.size(); ++i) if (weaponInfo->damage[i] >= .5f) { first = i; break; }
                if (first < weaponInfo->damage.size()) {
                    std::snprintf(text, sizeof(text), "%.0f", weaponInfo->damage[first]);
                    std::size_t used{};
                    if (first) used += std::snprintf(extra, sizeof(extra), "%.*s", int(kDamageTypes[first].size()), kDamageTypes[first].data());
                    for (std::size_t i = first + 1; i < weaponInfo->damage.size() && used < sizeof(extra) - 1; ++i) if (weaponInfo->damage[i] >= .5f)
                        used += std::snprintf(extra + used, sizeof(extra) - used, "%s+%.0f %.*s", used ? "  " : "", weaponInfo->damage[i], int(kDamageTypes[i].size()), kDamageTypes[i].data());
                } else std::snprintf(text, sizeof(text), "-");
                stat(0, 0, 2, "DAMAGE", text, extra);
                if (weaponInfo->melee) {
                    const auto speed = weaponInfo->meleeSpeed >= 0 && std::size_t(weaponInfo->meleeSpeed) < kMeleeSpeeds.size() ? kMeleeSpeeds[std::size_t(weaponInfo->meleeSpeed)] : std::string_view{"-"};
                    stat(2, 0, 2, "SPEED", speed);
                } else {
                    std::snprintf(text, sizeof(text), "%.0f", weaponInfo->rateOfFire); stat(2, 0, 1, "FIRE RATE", text);
                    std::snprintf(text, sizeof(text), "%.0f", weaponInfo->range); stat(3, 0, 1, "RANGE", text);
                    std::snprintf(text, sizeof(text), "%.0f", weaponInfo->accuracy); stat(0, 1, 1, "ACCURACY", text);
                }
                if (weaponInfo->capacity && weaponInfo->usesAmmo) { std::snprintf(text, sizeof(text), "%u", unsigned(weaponInfo->capacity)); stat(weaponInfo->melee ? 0 : 1, 1, 1, "MAGAZINE", text); }
                std::snprintf(text, sizeof(text), "%.1f", selected->weight); stat(2, 1, 1, "WEIGHT", text);
                if (weaponInfo->value >= 0) { std::snprintf(text, sizeof(text), "%d", weaponInfo->value); stat(3, 1, 1, "VALUE", text); }
            }
            const float actionTop = weaponInfo ? kWeaponBottom + 12 : 656;
            if (selectedEntry->placement.location == storage::Location::Holstered) {
                write(draw, FontRole::Interface, t.fontSize, {242, actionTop + 12}, ink(), "Held by Virtual Holsters. Draw it from the holster to use it.");
            } else {
                const bool enabled = !selectedEntry->busy && !state.dragging;
                const bool weapon = storage::isWeapon(selectedEntry->kind);
                float x = 242;
                const auto next = [&](const char* id, std::string_view label, bool on = true, bool primary = false) {
                    const float width = (std::max)(104.f, measure(FontRole::Interface, t.fontSize, label).x + 32);
                    const Rect rect{{x, actionTop}, {x + width, actionTop + 46}};
                    x += width + 8;
                    return button(id, rect, label, enabled && on, primary);
                };
                if (next("##take", weapon ? (selected->equipped ? "Unequip" : "Equip") : "Grab", true, true))
                    submit(selected, selected->equipped && weapon ? ActionKind::ToggleWeapon : ActionKind::Grab);
                if (next("##drop", "Drop")) submit(selected, ActionKind::Drop);
                if (selected->usable && next("##use", "Use")) submit(selected, ActionKind::Use);
                if (selectedEntry->kind == storage::Kind::Armor && next("##wear", selected->equipped ? "Take off" : "Wear"))
                    submit(selected, selected->equipped ? ActionKind::UnequipArmor : ActionKind::EquipArmor);
                if (selectedEntry->placement.location == storage::Location::Overflow) {
                    const auto destination = model.grid.firstFit(selectedEntry->kind);
                    if (next("##tobag", "To bag", destination.has_value()) && destination) submit(selected, ActionKind::Move, *destination);
                }
                if (weapon && !selected->equipped && next("##place", "Mount...")) ImGui::OpenPopup("Place weapon");
                if (selectedEntry->placement.location == storage::Location::Interior && storage::footprint(selectedEntry->kind).width > 1 && next("##rotate", "Rotate")) {
                    auto destination = selectedEntry->placement; destination.rotated = !destination.rotated;
                    submit(selected, ActionKind::Move, destination);
                }
                if (selectedEntry->count > 1 && selectedEntry->stackKey && next("##split", "Split...")) {
                    state.splitQuantity = 1; ImGui::OpenPopup("Split stack");
                }
                if (ImGui::BeginPopup("Place weapon")) {
                    constexpr std::array<const char*, 3> names{"Left mount", "Right mount", "Bottom mount"};
                    for (unsigned i = 0; i < names.size(); ++i) {
                        const storage::Placement destination{storage::Location(i + 1)};
                        const bool fits = model.grid.fits(selectedEntry->kind, destination, selectedEntry->id) == storage::Result::Ok;
                        ImGui::BeginDisabled(!fits);
                        if (ImGui::Selectable(names[i], false, 0, {220, t.targetHeight})) { submit(selected, ActionKind::Move, destination); ImGui::CloseCurrentPopup(); }
                        ImGui::EndDisabled();
                    }
                    ImGui::EndPopup();
                }
                if (ImGui::BeginPopup("Split stack")) {
                    const int most = int((std::min)(selectedEntry->count - 1, std::uint32_t(INT_MAX)));
                    ImGui::TextUnformatted("Units to split off");
                    ImGui::SetNextItemWidth(320);
                    ImGui::SliderInt("##quantity", &state.splitQuantity, 1, most);
                    state.splitQuantity = std::clamp(state.splitQuantity, 1, most);
                    const auto free = model.grid.firstFit(selectedEntry->kind);
                    ImGui::BeginDisabled(!free);
                    if (ImGui::Button("Split into free cells", {320, t.targetHeight}) && free) {
                        submit(selected, ActionKind::Split, *free, 0, unsigned(state.splitQuantity)); ImGui::CloseCurrentPopup();
                    }
                    ImGui::EndDisabled(); ImGui::EndPopup();
                }
            }
        } else {
            write(draw, FontRole::Strong, 26, {24, 584}, ink(), "Select an item");
            write(draw, FontRole::Interface, t.fontSize, {24, 624}, muted(),
                "Point at an item to inspect it; a weapon shows its ammo and stats. Drag items to arrange the bag, and release one inside the backpack to store it.", 950);
        }
        fitted(draw, FontRole::Interface, t.smallFontSize, {{statusLeft, kStatusTop}, {980, kStatusTop + 26}},
            dragStatus.empty() ? muted(.85f) : theme::packed(t.pending), dragStatus.empty() ? std::string_view(model.status) : std::string_view(dragStatus));
        ImGui::End(); return action;
    }
}
