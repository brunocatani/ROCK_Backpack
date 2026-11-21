#include "PreviewCapturePass.h"
#include <array>
#include <cstring>

namespace rock_backpack::ui
{
    using Microsoft::WRL::ComPtr;
    namespace
    {
        constexpr char vertexCode[] = R"(
            float4 main(uint id : SV_VertexID) : SV_POSITION {
                float2 uv = float2((id << 1) & 2, id & 2);
                return float4(uv * float2(2, -2) + float2(-1, 1), 0, 1);
            })";
        // Each output pixel averages a 2x2 source block with coverage weights,
        // so silhouettes keep soft edges and transparent background adds no
        // colour. RGB_ONLY targets sample alpha 1 and get coverage from RGB.
        constexpr char pixelCode[] = R"(
            Texture2D source : register(t0);
            float4 covered(int2 p) {
                float4 c = source.Load(int3(p, 0));
                float coverage = max(abs(c.r), max(abs(c.g), abs(c.b))) > 0.001 ? 1.0 : 0.0;
            #ifdef RGB_ONLY
                float a = coverage;
            #else
                float a = saturate(max(c.a, coverage));
            #endif
                return float4(saturate(c.rgb) * a, a);
            }
            float4 main(float4 p : SV_POSITION) : SV_TARGET {
                int2 base = int2(p.xy) * 2;
                float4 sum = covered(base) + covered(base + int2(1, 0)) + covered(base + int2(0, 1)) + covered(base + int2(1, 1));
                return sum.a > 0 ? float4(sum.rgb / sum.a, sum.a * 0.25) : float4(0, 0, 0, 0);
            })";

        template<class Shader> struct ShaderBinding
        {
            ComPtr<Shader> shader;
            std::array<ComPtr<ID3D11ClassInstance>, D3D11_SHADER_MAX_INTERFACES> classes;
            UINT count{};
            template<class Getter> void save(Getter get)
            {
                std::array<ID3D11ClassInstance*, D3D11_SHADER_MAX_INTERFACES> raw{};
                count = static_cast<UINT>(raw.size());
                get(shader.GetAddressOf(), raw.data(), &count);
                for (UINT i = 0; i < count; ++i) classes[i].Attach(raw[i]);
            }
            template<class Setter> void restore(Setter set)
            {
                std::array<ID3D11ClassInstance*, D3D11_SHADER_MAX_INTERFACES> raw{};
                for (UINT i = 0; i < count; ++i) raw[i] = classes[i].Get();
                set(shader.Get(), raw.data(), count);
            }
        };
        struct SavedState
        {
            ID3D11DeviceContext* context;
            ShaderBinding<ID3D11VertexShader> vs;
            ShaderBinding<ID3D11PixelShader> ps;
            ShaderBinding<ID3D11GeometryShader> gs;
            ShaderBinding<ID3D11HullShader> hs;
            ShaderBinding<ID3D11DomainShader> ds;
            ComPtr<ID3D11InputLayout> layout;
            ComPtr<ID3D11ShaderResourceView> texture;
            ComPtr<ID3D11BlendState> blend;
            ComPtr<ID3D11DepthStencilState> depth;
            ComPtr<ID3D11RasterizerState> raster;
            std::array<ComPtr<ID3D11RenderTargetView>, D3D11_SIMULTANEOUS_RENDER_TARGET_COUNT> targets;
            ComPtr<ID3D11DepthStencilView> depthTarget;
            FLOAT factors[4]{};
            UINT mask{}, stencil{}, viewportCount{ D3D11_VIEWPORT_AND_SCISSORRECT_OBJECT_COUNT_PER_PIPELINE };
            D3D11_PRIMITIVE_TOPOLOGY topology{};
            std::array<D3D11_VIEWPORT, D3D11_VIEWPORT_AND_SCISSORRECT_OBJECT_COUNT_PER_PIPELINE> viewports;
            explicit SavedState(ID3D11DeviceContext* value) : context(value)
            {
                vs.save([&](auto... args) { context->VSGetShader(args...); });
                ps.save([&](auto... args) { context->PSGetShader(args...); });
                gs.save([&](auto... args) { context->GSGetShader(args...); });
                hs.save([&](auto... args) { context->HSGetShader(args...); });
                ds.save([&](auto... args) { context->DSGetShader(args...); });
                context->IAGetInputLayout(&layout); context->IAGetPrimitiveTopology(&topology);
                context->PSGetShaderResources(0, 1, &texture);
                context->OMGetBlendState(&blend, factors, &mask);
                context->OMGetDepthStencilState(&depth, &stencil);
                std::array<ID3D11RenderTargetView*, D3D11_SIMULTANEOUS_RENDER_TARGET_COUNT> raw{};
                context->OMGetRenderTargets(UINT(raw.size()), raw.data(), &depthTarget);
                for (std::size_t i = 0; i < raw.size(); ++i) targets[i].Attach(raw[i]);
                context->RSGetState(&raster); context->RSGetViewports(&viewportCount, viewports.data());
            }
            ~SavedState()
            {
                std::array<ID3D11RenderTargetView*, D3D11_SIMULTANEOUS_RENDER_TARGET_COUNT> raw{};
                for (std::size_t i = 0; i < raw.size(); ++i) raw[i] = targets[i].Get();
                context->OMSetRenderTargets(UINT(raw.size()), raw.data(), depthTarget.Get());
                vs.restore([&](auto... args) { context->VSSetShader(args...); });
                ps.restore([&](auto... args) { context->PSSetShader(args...); });
                gs.restore([&](auto... args) { context->GSSetShader(args...); });
                hs.restore([&](auto... args) { context->HSSetShader(args...); });
                ds.restore([&](auto... args) { context->DSSetShader(args...); });
                context->IASetInputLayout(layout.Get()); context->IASetPrimitiveTopology(topology);
                auto* srv = texture.Get(); context->PSSetShaderResources(0, 1, &srv);
                context->OMSetBlendState(blend.Get(), factors, mask);
                context->OMSetDepthStencilState(depth.Get(), stencil);
                context->RSSetState(raster.Get()); context->RSSetViewports(viewportCount, viewports.data());
            }
        };
        bool compileShader(const char* code, const char* name, const char* profile, const D3D_SHADER_MACRO* defines, ComPtr<ID3DBlob>& out)
        {
            ComPtr<ID3DBlob> errors;
            return SUCCEEDED(D3DCompile(code, std::strlen(code), name, defines, nullptr, "main", profile,
                D3DCOMPILE_OPTIMIZATION_LEVEL3, 0, &out, &errors));
        }
    }

    bool PreviewCapturePass::compile()
    {
        const D3D_SHADER_MACRO rgbOnly[]{ { "RGB_ONLY", "1" }, { nullptr, nullptr } };
        return compileShader(vertexCode, "BackpackPreviewCaptureVS", "vs_5_0", nullptr, _vertexCode) &&
            compileShader(pixelCode, "BackpackPreviewCapturePS", "ps_5_0", nullptr, _alphaCode) &&
            compileShader(pixelCode, "BackpackPreviewCaptureRgbPS", "ps_5_0", rgbOnly, _rgbOnlyCode);
    }
    void PreviewCapturePass::clearDevice()
    {
        _source = {}; _vertex.Reset(); _alpha.Reset(); _rgbOnly.Reset();
        _blend.Reset(); _depth.Reset(); _raster.Reset(); _device.Reset();
    }
    bool PreviewCapturePass::ensureDevice(ID3D11Device* device)
    {
        if (_device.Get() == device) return true;
        clearDevice();
        if (!device || !_vertexCode || !_alphaCode || !_rgbOnlyCode) return false;
        D3D11_BLEND_DESC blend{};
        blend.RenderTarget[0].RenderTargetWriteMask = D3D11_COLOR_WRITE_ENABLE_ALL;
        D3D11_DEPTH_STENCIL_DESC depth{};
        D3D11_RASTERIZER_DESC raster{};
        raster.FillMode = D3D11_FILL_SOLID; raster.CullMode = D3D11_CULL_NONE;
        if (FAILED(device->CreateVertexShader(_vertexCode->GetBufferPointer(), _vertexCode->GetBufferSize(), nullptr, &_vertex)) ||
            FAILED(device->CreatePixelShader(_alphaCode->GetBufferPointer(), _alphaCode->GetBufferSize(), nullptr, &_alpha)) ||
            FAILED(device->CreatePixelShader(_rgbOnlyCode->GetBufferPointer(), _rgbOnlyCode->GetBufferSize(), nullptr, &_rgbOnly)) ||
            FAILED(device->CreateBlendState(&blend, &_blend)) || FAILED(device->CreateDepthStencilState(&depth, &_depth)) ||
            FAILED(device->CreateRasterizerState(&raster, &_raster))) { clearDevice(); return false; }
        _device = device;
        return true;
    }
    bool PreviewCapturePass::capture(ID3D11DeviceContext* context, ItemImage& image)
    {
        if (!context || context->GetType() != D3D11_DEVICE_CONTEXT_IMMEDIATE) return false;
        ComPtr<ID3D11Device> device; context->GetDevice(&device);
        if (!ensureDevice(device.Get())) return false;
        ComPtr<ID3D11RenderTargetView> bound;
        context->OMGetRenderTargets(1, &bound, nullptr);
        if (!bound) return false;
        D3D11_RENDER_TARGET_VIEW_DESC view{}; bound->GetDesc(&view);
        if ((view.ViewDimension != D3D11_RTV_DIMENSION_TEXTURE2D || view.Texture2D.MipSlice != 0) &&
            view.ViewDimension != D3D11_RTV_DIMENSION_TEXTURE2DMS) return false;
        ComPtr<ID3D11Resource> resource; bound->GetResource(&resource);
        ComPtr<ID3D11Texture2D> texture;
        // The bound target cannot be sampled; copy (or resolve) it first.
        if (FAILED(resource.As(&texture)) || !_source.copy(context, texture.Get())) return false;
        D3D11_TEXTURE2D_DESC source{}; _source.texture->GetDesc(&source);
        D3D11_TEXTURE2D_DESC desc{};
        desc.Width = (source.Width + 1) / 2; desc.Height = (source.Height + 1) / 2;
        desc.MipLevels = desc.ArraySize = desc.SampleDesc.Count = 1;
        // The forward pass writes linear light; the native composition we
        // capture ahead of applies the display encoding. The sRGB target does
        // that encoding while the shader averages in linear light.
        desc.Format = DXGI_FORMAT_R8G8B8A8_UNORM_SRGB; desc.Usage = D3D11_USAGE_DEFAULT;
        desc.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
        ItemImage next;
        ComPtr<ID3D11RenderTargetView> output;
        if (FAILED(device->CreateTexture2D(&desc, nullptr, &next.texture)) ||
            FAILED(device->CreateShaderResourceView(next.texture.Get(), nullptr, &next.view)) ||
            FAILED(device->CreateRenderTargetView(next.texture.Get(), nullptr, &output))) return false;
        {
            const SavedState restore(context);
            // Vertex/index buffers, scissor rectangles, samplers and constant
            // buffers are never changed by this pass.
            auto* target = output.Get(); context->OMSetRenderTargets(1, &target, nullptr);
            context->IASetInputLayout(nullptr); context->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            context->VSSetShader(_vertex.Get(), nullptr, 0);
            context->PSSetShader(source.Format == DXGI_FORMAT_R11G11B10_FLOAT ? _rgbOnly.Get() : _alpha.Get(), nullptr, 0);
            context->GSSetShader(nullptr, nullptr, 0); context->HSSetShader(nullptr, nullptr, 0); context->DSSetShader(nullptr, nullptr, 0);
            auto* srv = _source.view.Get(); context->PSSetShaderResources(0, 1, &srv);
            const float factors[4]{}; context->OMSetBlendState(_blend.Get(), factors, UINT_MAX);
            context->OMSetDepthStencilState(_depth.Get(), 0); context->RSSetState(_raster.Get());
            const D3D11_VIEWPORT viewport{ 0, 0, float(desc.Width), float(desc.Height), 0, 1 };
            context->RSSetViewports(1, &viewport);
            context->Draw(3, 0);
        }
        next.width = desc.Width; next.height = desc.Height;
        image = std::move(next);
        return true;
    }
}
