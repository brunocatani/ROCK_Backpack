#pragma once
#include <RPS_UI_Framework/ImGuiPanelHost.h>
#include <ShlObj.h>
#include <array>
#include <filesystem>
#include <fstream>
#include <vector>

namespace preview
{
    // RPS UI's faces, found as RPS UI finds them: its Fonts folder, then
    // Windows' fonts. Each preview ImGui context adds them to its own atlas,
    // so the panel is drawn with the faces and sizes the game uses.
    class Faces
    {
    public:
        Faces()
        {
            const auto own = known(FOLDERID_Documents) / "My Games" / "Fallout4VR" / "Mods_Config" / "RPS_UI_Framework" / "Fonts";
            const auto windows = known(FOLDERID_Fonts);
            for (std::size_t role = 0; role < _bytes.size(); ++role) {
                const std::filesystem::path file{ std::string(rpsui::theme_defaults::kFonts[role].file) };
                _bytes[role] = read(own / file);
                if (_bytes[role].empty()) _bytes[role] = read(windows / file);
            }
        }
        // Adds the faces to the current context; the result is valid for it.
        std::array<void*, rpsui::api::framework::kFontRoleCount> addToCurrentContext() const
        {
            rpsui::imgui_host::FaceSet faces{};
            for (std::size_t role = 0; role < _bytes.size(); ++role) faces[role] = { _bytes[role].data(), _bytes[role].size() };
            const auto fonts = rpsui::imgui_host::addThemeFonts(rpsui::theme_defaults::defaultTheme(), faces);
            std::array<void*, rpsui::api::framework::kFontRoleCount> result{};
            for (std::size_t role = 0; role < result.size(); ++role) result[role] = fonts[role];
            return result;
        }
    private:
        static std::filesystem::path known(REFKNOWNFOLDERID id)
        {
            PWSTR raw{};
            std::filesystem::path result;
            if (SUCCEEDED(SHGetKnownFolderPath(id, 0, nullptr, &raw))) result = raw;
            CoTaskMemFree(raw);
            return result;
        }
        static std::vector<char> read(const std::filesystem::path& path)
        {
            std::ifstream stream(path, std::ios::binary);
            return stream ? std::vector<char>(std::istreambuf_iterator<char>(stream), {}) : std::vector<char>{};
        }
        std::array<std::vector<char>, rpsui::api::framework::kFontRoleCount> _bytes;
    };
}
