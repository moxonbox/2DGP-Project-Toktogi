#pragma once
#include <d3d11_1.h>

// Isolated proof: the existing SDL renderer supplies the only D3D11 device.
static LONG singleDeviceInstances=0;
struct SingleDeviceProbe {
    DWORD thread=GetCurrentThreadId();
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<ID3D11Device1> device1;
    ComPtr<ID3D11DeviceContext1> context1;
    ComPtr<ID3DDeviceContextState> privateState,previousState;
    ComPtr<ID3D11RenderTargetView> target;
    ComPtr<ID3D11DepthStencilView> previousDepth;
    std::unique_ptr<Engine> engine;
    std::unique_ptr<Texture> image;
    ComPtr<ID3D11ComputeShader> pattern;
    ComPtr<ID3D11VertexShader> vertex;
    ComPtr<ID3D11PixelShader> pixel;
    ComPtr<ID3D11Buffer> constants;
    ComPtr<ID3D11RasterizerState> raster;
    ComPtr<ID3D11DepthStencilState> depthOff;
    bool active=false,ready=false,poisoned=false,restoreMatches=true;
    UINT width=0,height=0,targetFormat=0;
    uint64_t begins=0,ends=0,dispatches=0,blits=0,bytecode=0;
    static ComPtr<ID3D11Device> sdlDevice(void* renderer){
        HMODULE module=GetModuleHandleW(L"SDL2.dll");
        if(!module)throw std::runtime_error("Existing SDL2.dll module not found");
        using Getter=ID3D11Device*(__cdecl*)(void*);
        auto get=reinterpret_cast<Getter>(GetProcAddress(module,"SDL_RenderGetD3D11Device"));
        if(!get)throw std::runtime_error("SDL_RenderGetD3D11Device export unavailable");
        ComPtr<ID3D11Device> result;result.Attach(get(renderer));
        if(!result)throw std::runtime_error("Existing SDL renderer has no D3D11 device");
        return result; // SDL returns one owned reference, released by this ComPtr.
    }
    void owningThread(){if(GetCurrentThreadId()!=thread)throw std::runtime_error("Single-device proof belongs to its creating thread");}
    void alive(){owningThread();if(poisoned||!engine)throw std::runtime_error("Single-device Engine is closed or poisoned");}
    void inFrame(){alive();if(!active)throw std::runtime_error("Single-device operation requires begin/end frame guard");}
    ComPtr<ID3DBlob> compile(const char* source,UINT length,const char* entry,const char* profile){
        ComPtr<ID3DBlob> code,diagnostic;
        HRESULT hr=D3DCompile(source,length,"single_device.hlsl",nullptr,nullptr,entry,profile,
            D3DCOMPILE_ENABLE_STRICTNESS|D3DCOMPILE_IEEE_STRICTNESS|D3DCOMPILE_OPTIMIZATION_LEVEL3,0,&code,&diagnostic);
        if(FAILED(hr)&&diagnostic)throw std::runtime_error(std::string(static_cast<const char*>(diagnostic->GetBufferPointer()),diagnostic->GetBufferSize()));
        check(hr,entry);
        if(code->GetBufferSize()>262144)throw std::runtime_error("Single-device bytecode exceeds proof cap");
        bytecode+=code->GetBufferSize();return code;
    }
    SingleDeviceProbe(ID3D11Device* supplied,const char* general,const char* source,UINT length):device(supplied){
        device->GetImmediateContext(context.GetAddressOf());
        if(device->GetFeatureLevel()<D3D_FEATURE_LEVEL_11_0)throw std::runtime_error("Single-device proof requires feature level 11.0");
        check(device.As(&device1),"Single-device proof requires ID3D11Device1");
        check(context.As(&context1),"Single-device proof requires ID3D11DeviceContext1");
        D3D_FEATURE_LEVEL level=device->GetFeatureLevel(),chosen{};
        UINT flags=(device->GetCreationFlags()&D3D11_CREATE_DEVICE_SINGLETHREADED)?D3D11_1_CREATE_DEVICE_CONTEXT_STATE_SINGLETHREADED:0;
        check(device1->CreateDeviceContextState(flags,&level,1,D3D11_SDK_VERSION,__uuidof(ID3D11Device1),&chosen,privateState.GetAddressOf()),"Create isolated single-device state");
        if(chosen!=level)throw std::runtime_error("Single-device context feature level changed");
        engine=std::make_unique<Engine>(general,device.Get()); // AddRef, never creates another device.
        image=rig_texture(engine.get(),64,64);
        auto cs=compile(source,length,"PatternCS","cs_5_0");
        auto vs=compile(source,length,"PatternVS","vs_5_0");
        auto ps=compile(source,length,"PatternPS","ps_5_0");
        check(device->CreateComputeShader(cs->GetBufferPointer(),cs->GetBufferSize(),nullptr,&pattern),"Create pattern CS");
        check(device->CreateVertexShader(vs->GetBufferPointer(),vs->GetBufferSize(),nullptr,&vertex),"Create pattern VS");
        check(device->CreatePixelShader(ps->GetBufferPointer(),ps->GetBufferSize(),nullptr,&pixel),"Create pattern PS");
        D3D11_BUFFER_DESC b{};b.ByteWidth=48;b.BindFlags=D3D11_BIND_CONSTANT_BUFFER;
        check(device->CreateBuffer(&b,nullptr,&constants),"Create single-device constants");
        D3D11_RASTERIZER_DESC r{};r.FillMode=D3D11_FILL_SOLID;r.CullMode=D3D11_CULL_NONE;r.DepthClipEnable=TRUE;r.ScissorEnable=TRUE;
        check(device->CreateRasterizerState(&r,&raster),"Create single-device rasterizer");
        D3D11_DEPTH_STENCIL_DESC z{};z.DepthEnable=FALSE;z.DepthWriteMask=D3D11_DEPTH_WRITE_MASK_ZERO;z.DepthFunc=D3D11_COMPARISON_ALWAYS;
        check(device->CreateDepthStencilState(&z,&depthOff),"Create single-device depth state");
    }
    void begin(void* renderer,UINT expectedW,UINT expectedH){
        alive();if(active)throw std::runtime_error("Nested single-device frame guard");
        if(!renderer||!expectedW||!expectedH||expectedW>4096||expectedH>4096)throw std::runtime_error("Invalid single-device output");
        auto current=sdlDevice(renderer);ComPtr<IUnknown> a,b;
        check(current.As(&a),"Query current SDL identity");check(device.As(&b),"Query injected SDL identity");
        if(a.Get()!=b.Get()){poisoned=true;throw std::runtime_error("SDL D3D11 device changed; recreate proof");}
        ComPtr<ID3D11RenderTargetView> next;ComPtr<ID3D11DepthStencilView> depth;
        context->OMGetRenderTargets(1,next.GetAddressOf(),depth.GetAddressOf());
        if(!next)throw std::runtime_error("SDL flush/point did not expose an actual RTV");
        D3D11_RENDER_TARGET_VIEW_DESC v{};next->GetDesc(&v);
        if(v.ViewDimension!=D3D11_RTV_DIMENSION_TEXTURE2D||(v.Format!=DXGI_FORMAT_R8G8B8A8_UNORM&&v.Format!=DXGI_FORMAT_B8G8R8A8_UNORM))
            throw std::runtime_error("Single-device target requires non-sRGB RGBA8/BGRA8 Texture2D");
        ComPtr<ID3D11Resource> resource;next->GetResource(&resource);ComPtr<ID3D11Texture2D> texture;
        check(resource.As(&texture),"Query actual SDL target texture");D3D11_TEXTURE2D_DESC d{};texture->GetDesc(&d);
        if(d.Width!=expectedW||d.Height!=expectedH||d.SampleDesc.Count!=1||d.ArraySize!=1)
            throw std::runtime_error("Single-device actual SDL target dimensions differ");
        // No mutation precedes this full-state swap. SDL calls must stop until end().
        context1->SwapDeviceContextState(privateState.Get(),previousState.GetAddressOf());
        if(!previousState){poisoned=true;throw std::runtime_error("SDL previous context state unavailable");}
        target=next;previousDepth=depth;width=d.Width;height=d.Height;targetFormat=v.Format;
        active=true;ready=false;engine->contextActive=true;begins++;
    }
    void compute(){
        inFrame();auto* c=engine->active_context();
        c->CSSetShader(pattern.Get(),nullptr,0);c->CSSetUnorderedAccessViews(0,1,image->uav.GetAddressOf(),nullptr);
        c->Dispatch(8,8,1);ID3D11UnorderedAccessView* empty=nullptr;c->CSSetUnorderedAccessViews(0,1,&empty,nullptr);
        check(device->GetDeviceRemovedReason(),"Single-device compute device status");ready=true;dispatches++;
    }
    void blit(int x,int y,UINT scale){
        inFrame();if(!ready)throw std::runtime_error("Single-device pattern compute must precede blit");
        if(scale<1||scale>3||x < -1000000||x>1000000||y < -1000000||y>1000000)throw std::runtime_error("Invalid single-device blit");
        D3D11_RECT clip{std::max(0,x),std::max(0,y),std::min(int(width),x+64*int(scale)),std::min(int(height),y+64*int(scale))};
        if(clip.left>=clip.right||clip.top>=clip.bottom)return;
        auto* c=engine->active_context();UINT params[12]={UINT(x),UINT(y),scale,0,64,64,width,height,99,108,112,255};
        c->UpdateSubresource(constants.Get(),0,nullptr,params,0,0);c->OMSetRenderTargets(1,target.GetAddressOf(),nullptr);
        c->OMSetBlendState(nullptr,nullptr,0xffffffff);c->OMSetDepthStencilState(depthOff.Get(),0);
        D3D11_VIEWPORT viewport{0,0,float(width),float(height),0,1};c->RSSetViewports(1,&viewport);c->RSSetScissorRects(1,&clip);c->RSSetState(raster.Get());
        c->IASetInputLayout(nullptr);c->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        c->VSSetShader(vertex.Get(),nullptr,0);c->PSSetShader(pixel.Get(),nullptr,0);
        c->PSSetConstantBuffers(0,1,constants.GetAddressOf());c->PSSetShaderResources(0,1,image->srv.GetAddressOf());c->Draw(3,0);blits++;
    }
    void end(){
        owningThread();if(!active)throw std::runtime_error("Single-device frame guard is not active");
        if(engine->canvasMode)throw std::runtime_error("End Canvas generation before Proof frame");
        // Clear our private state, not SDL's restored state. No Flush or Present here.
        engine->active_context()->ClearState();context1->SwapDeviceContextState(previousState.Get(),nullptr);
        engine->contextActive=false;active=false;previousState.Reset();ends++;
        ComPtr<ID3D11RenderTargetView> after;ComPtr<ID3D11DepthStencilView> depth;
        context->OMGetRenderTargets(1,after.GetAddressOf(),depth.GetAddressOf());
        restoreMatches=after.Get()==target.Get()&&depth.Get()==previousDepth.Get();target.Reset();previousDepth.Reset();
        if(!restoreMatches){poisoned=true;throw std::runtime_error("SDL RTV/DSV restoration failed");}
        HRESULT status=device->GetDeviceRemovedReason();if(FAILED(status))poisoned=true;
        check(status,"Single-device frame completion status");
    }
    void closeEngine(){owningThread();if(active)throw std::runtime_error("Cannot close injected Engine during a frame");if(engine&&engine->canvasAttached)throw std::runtime_error("Close Canvas before injected Engine");engine.reset();}
    ~SingleDeviceProbe(){InterlockedExchange(&singleDeviceInstances,0);} // Closing releases refs only; no SDL state calls.
};

EXPORT void* single_device_create(void* renderer,const char* general,UINT generalN,const char* shader,UINT shaderN){
    bool reserved=false;
    try{
        if(!renderer||!general||!generalN||generalN>262144||memchr(general,0,generalN)||!shader||!shaderN||shaderN>65536||memchr(shader,0,shaderN))
            throw std::runtime_error("Invalid single-device proof source");
        if(InterlockedCompareExchange(&singleDeviceInstances,1,0)!=0)throw std::runtime_error("Single-device proof cap is one live instance");
        reserved=true;auto supplied=SingleDeviceProbe::sdlDevice(renderer);std::string text(general,generalN);
        return new SingleDeviceProbe(supplied.Get(),text.c_str(),shader,shaderN);
    }catch(const std::exception& ex){if(reserved)InterlockedExchange(&singleDeviceInstances,0);error=ex.what();return nullptr;}
}
EXPORT int single_device_begin(SingleDeviceProbe* p,void* renderer,UINT w,UINT h){try{if(!p)throw std::runtime_error("Missing single-device proof");p->begin(renderer,w,h);return 1;}catch(const std::exception& ex){error=ex.what();return 0;}}
EXPORT int single_device_compute(SingleDeviceProbe* p){try{if(!p)throw std::runtime_error("Missing single-device proof");p->compute();return 1;}catch(const std::exception& ex){error=ex.what();return 0;}}
EXPORT int single_device_blit(SingleDeviceProbe* p,int x,int y,UINT scale){try{if(!p)throw std::runtime_error("Missing single-device proof");p->blit(x,y,scale);return 1;}catch(const std::exception& ex){error=ex.what();return 0;}}
EXPORT int single_device_end(SingleDeviceProbe* p){try{if(!p)throw std::runtime_error("Missing single-device proof");p->end();return 1;}catch(const std::exception& ex){error=ex.what();return 0;}}
EXPORT int single_device_close_engine(SingleDeviceProbe* p){try{if(!p)throw std::runtime_error("Missing single-device proof");p->closeEngine();return 1;}catch(const std::exception& ex){error=ex.what();return 0;}}
// Borrowed pointer: the Python wrapper retains its Proof owner; it never calls gpu_close.
EXPORT void* single_device_borrowed_engine(SingleDeviceProbe* p){try{if(!p)throw std::runtime_error("Missing single-device proof");p->alive();return p->engine.get();}catch(const std::exception& ex){error=ex.what();return nullptr;}}
EXPORT int single_device_context_check(SingleDeviceProbe* p){try{if(!p)throw std::runtime_error("Missing single-device proof");p->alive();p->engine->active_context();return 1;}catch(const std::exception& ex){error=ex.what();return 0;}}
EXPORT int single_device_free(SingleDeviceProbe* p){try{if(p){p->owningThread();if(p->active)throw std::runtime_error("End single-device frame before close");if(p->engine&&p->engine->canvasAttached)throw std::runtime_error("Close Canvas before Proof");}delete p;return 1;}catch(const std::exception& ex){error=ex.what();return 0;}}
EXPORT uint64_t single_device_stats(SingleDeviceProbe* p,UINT field){
    if(!p)return 0;
    if(GetCurrentThreadId()!=p->thread){error="Single-device stats belong to the creating thread";return UINT64_MAX;}
    if(field==0)return 64*64*4;if(field==1)return 48+64;if(field==2)return 0;
    if(field==3)return p->begins;if(field==4)return p->ends;if(field==5)return p->dispatches;if(field==6)return p->blits;
    if(field==7)return p->active;if(field==8)return p->restoreMatches;if(field==9)return p->poisoned;
    if(field==10)return p->targetFormat;if(field==11)return p->device->GetFeatureLevel();if(field==12)return p->device->GetCreationFlags();
    if(field==13)return p->bytecode+(p->engine?p->engine->injectedBytecode:0);if(field==14)return sizeof(*p)+sizeof(Engine)+sizeof(Texture);
    return 0;
}
