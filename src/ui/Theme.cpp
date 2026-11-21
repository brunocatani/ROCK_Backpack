#include "Theme.h"
#include <RPS_UI_Framework/ThemeDefaults.h>
#include <array>

namespace rock_backpack::ui::theme
{
    namespace
    {
        // Render thread only: the callbacks that bind it run there.
        const rpsui::api::framework::Theme*& bound() noexcept
        {
            static const rpsui::api::framework::Theme* value{};
            return value;
        }
    }

    void bind(const rpsui::api::framework::Theme* value) noexcept { bound() = value; }

    namespace
    {
        // Render thread only, like bound(). The desktop preview binds its own
        // faces once for its single context.
        std::array<ImFont*, rpsui::api::framework::kFontRoleCount>& faces() noexcept
        {
            static std::array<ImFont*, rpsui::api::framework::kFontRoleCount> value{};
            return value;
        }
    }

    void bindFonts(void* const* fonts) noexcept
    {
        for (std::size_t role = 0; role < faces().size(); ++role) faces()[role] = fonts ? static_cast<ImFont*>(fonts[role]) : nullptr;
    }

    ImFont* font(rpsui::api::framework::FontRole role) noexcept
    {
        const auto index = static_cast<std::size_t>(role);
        auto* value = index < faces().size() ? faces()[index] : nullptr;
        return value ? value : ImGui::GetFont();
    }

    const rpsui::api::framework::Theme& current() noexcept
    {
        static const auto builtIn = rpsui::theme_defaults::defaultTheme();
        return bound() ? *bound() : builtIn;
    }
}
