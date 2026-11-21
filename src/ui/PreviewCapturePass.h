#pragma once
#include "ItemImage.h"
#include <d3dcompiler.h>

namespace rock_backpack::ui
{
    // Captures the bound native forward target into an owned sRGB image at half
    // resolution. The native forward lighting pass writes linear light and no
    // coverage alpha, so the downsample shader derives alpha from RGB and the
    // target applies the display encoding. Only the owned image is written:
    // the native target and every D3D binding the pass changes are left or
    // restored as they were. Compile on plugin load, not during a native draw.
    class PreviewCapturePass
    {
    public:
        bool compile();
        // Immediate context only, while the forward target is bound.
        bool capture(ID3D11DeviceContext* context, ItemImage& image);
        void clearDevice();
    private:
        bool ensureDevice(ID3D11Device* device);
        Microsoft::WRL::ComPtr<ID3DBlob> _vertexCode, _alphaCode, _rgbOnlyCode;
        Microsoft::WRL::ComPtr<ID3D11Device> _device;
        Microsoft::WRL::ComPtr<ID3D11VertexShader> _vertex;
        Microsoft::WRL::ComPtr<ID3D11PixelShader> _alpha, _rgbOnly;
        Microsoft::WRL::ComPtr<ID3D11BlendState> _blend;
        Microsoft::WRL::ComPtr<ID3D11DepthStencilState> _depth;
        Microsoft::WRL::ComPtr<ID3D11RasterizerState> _raster;
        ItemImage _source;
    };
}
