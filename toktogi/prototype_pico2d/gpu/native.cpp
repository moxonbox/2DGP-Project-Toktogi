// Offscreen Direct3D 11 compute; Pico2D retains the only window and SDL renderer.
#include <d3d11.h>
#include <d3dcompiler.h>
#include <dxgi.h>
#include <wrl/client.h>
#include <string>
#include <stdexcept>
#include <memory>
#include <cstring>
#include <cstdio>
#include <vector>
#include <algorithm>
#include <emmintrin.h>
#include <cmath>
using Microsoft::WRL::ComPtr;
static thread_local std::string error;
static void check(HRESULT hr,const char* stage) {
    if(FAILED(hr)){char code[32];sprintf_s(code," (0x%08lx)",hr);throw std::runtime_error(std::string(stage)+code);}
}
struct Engine;
static void unregister_texture(struct Texture*);
struct Texture {
    ComPtr<ID3D11Texture2D> image,staging;
    ComPtr<ID3D11ShaderResourceView> srv;
    ComPtr<ID3D11UnorderedAccessView> uav;
    UINT width,height,bytes;
    bool pending=false;
    Engine* owner=nullptr;uint64_t revision=0;
    bool finiteKnown=false,unitField=false,nonnegativeKnown=false;UINT validX=0,validY=0,validW=0,validH=0;
    ~Texture(){unregister_texture(this);}
};
struct Engine;
static void detach_rigs(Engine*);
struct Engine {
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<ID3D11ComputeShader> shaders[7];
    ComPtr<ID3D11Buffer> constants;
    std::string adapter;
    std::vector<void*> rigs;
    std::vector<std::pair<std::string,ComPtr<ID3DBlob>>> rig_code;
    std::vector<unsigned char> visibility;
    std::vector<Texture*> canvasTextures;
    bool canvasMode=false,canvasAttached=false;
    uint64_t resourceSerial=1;
    uint64_t suppressibleFlushes=0,skippedFlushes=0;
    uint64_t injectedBytecode=0;
    bool injected=false,contextActive=false;
    DWORD contextThread=GetCurrentThreadId();
    ID3D11DeviceContext* active_context(){
        if(injected&&(GetCurrentThreadId()!=contextThread||!contextActive))
            throw std::runtime_error("Injected Engine requires its creating-thread frame guard");
        return context.Get();
    }
    Engine(const char* source,ID3D11Device* injectedDevice=nullptr) {
        D3D_FEATURE_LEVEL requested=D3D_FEATURE_LEVEL_11_0,actual;
        if(injectedDevice){
            injected=true;device=injectedDevice;device->GetImmediateContext(context.GetAddressOf());
            if(device->GetFeatureLevel()<requested)throw std::runtime_error("Injected Engine requires feature level 11.0");
        }else{
        // Tiny compute passes do not benefit from an asynchronous driver worker pool.
        check(D3D11CreateDevice(nullptr,D3D_DRIVER_TYPE_HARDWARE,nullptr,
              D3D11_CREATE_DEVICE_SINGLETHREADED|D3D11_CREATE_DEVICE_PREVENT_INTERNAL_THREADING_OPTIMIZATIONS,
              &requested,1,D3D11_SDK_VERSION,&device,&actual,&context),"Create hardware D3D11 device");
        }
        ComPtr<IDXGIDevice> dxgi;check(device.As(&dxgi),"Query DXGI device");
        ComPtr<IDXGIAdapter> gpu;check(dxgi->GetAdapter(&gpu),"Get hardware adapter");
        DXGI_ADAPTER_DESC desc{};check(gpu->GetDesc(&desc),"Get adapter description");
        char name[512];WideCharToMultiByte(CP_UTF8,0,desc.Description,-1,name,sizeof(name),nullptr,nullptr);adapter=name;
        const char* entries[]={"Light","BlurH","BlurV","Composite","Water","Leaf","WaterMaterial"};
        for(int i=0;i<7;i++){
            ComPtr<ID3DBlob> code,diagnostic;
            HRESULT hr=D3DCompile(source,strlen(source),"toktogi.hlsl",nullptr,nullptr,entries[i],"cs_5_0",
                D3DCOMPILE_ENABLE_STRICTNESS|D3DCOMPILE_IEEE_STRICTNESS|D3DCOMPILE_OPTIMIZATION_LEVEL3,0,&code,&diagnostic);
            if(FAILED(hr)&&diagnostic)throw std::runtime_error(std::string((char*)diagnostic->GetBufferPointer(),diagnostic->GetBufferSize()));
            if(injected){injectedBytecode+=code?code->GetBufferSize():0;
                if((code&&code->GetBufferSize()>262144)||injectedBytecode>1835008)throw std::runtime_error("Injected Engine bytecode cap exceeded");}
            check(hr,entries[i]);check(device->CreateComputeShader(code->GetBufferPointer(),code->GetBufferSize(),nullptr,&shaders[i]),entries[i]);
        }
        D3D11_BUFFER_DESC cb{};cb.ByteWidth=64;cb.BindFlags=D3D11_BIND_CONSTANT_BUFFER;
        check(device->CreateBuffer(&cb,nullptr,&constants),"Create parameters");
    }
    ~Engine(){detach_rigs(this);for(auto* t:canvasTextures)t->owner=nullptr;canvasTextures.clear();if(context&&!injected){context->ClearState();context->Flush();}}
};
static void unregister_texture(Texture* t){if(t->owner){auto& v=t->owner->canvasTextures;v.erase(std::remove(v.begin(),v.end(),t),v.end());}}
static void register_texture(Engine* e,Texture* t){if(e->injected){t->owner=e;e->canvasTextures.push_back(t);}}
static void texture_touch(Texture* t){t->revision=t->owner?++t->owner->resourceSerial:t->revision+1;}
static void texture_cpu_valid(Texture* t,const void* data,UINT length){
    texture_touch(t);t->validX=t->validY=0;t->validW=t->width;t->validH=t->height;
    t->finiteKnown=false;t->unitField=false;t->nonnegativeKnown=false;
    if(!data){t->validW=t->validH=0;return;}if(t->bytes!=16)return;
    bool bounded=true,unit=true,positive=true;
    for(UINT i=0;i<length/16;i++){float q[4];memcpy(q,static_cast<const unsigned char*>(data)+i*16,16);
        for(float x:q)if(!std::isfinite(x)||std::abs(x)>1e20f)bounded=false;
        for(UINT j=0;j<3;j++)if(!std::isfinite(q[j])||q[j]<0)positive=false;
        if(!std::isfinite(q[0])||!std::isfinite(q[1])||!std::isfinite(q[2])||!std::isfinite(q[3])||
           q[3]<0||q[3]>1||double(q[0])*q[0]+double(q[1])*q[1]+double(q[2])*q[2]>1.0003)unit=false;
    }
    t->finiteKnown=bounded;t->unitField=unit;t->nonnegativeKnown=bounded&&positive;
}
static void stage(Engine* engine,Texture* texture,bool force=false){
    if(engine->canvasMode&&!force){texture->pending=false;return;}
    if(!texture->staging){D3D11_TEXTURE2D_DESC desc{};texture->image->GetDesc(&desc);
        desc.Usage=D3D11_USAGE_STAGING;desc.BindFlags=0;desc.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
        check(engine->device->CreateTexture2D(&desc,nullptr,&texture->staging),"Create staging texture");}
    engine->active_context()->CopyResource(texture->staging.Get(),texture->image.Get());
    texture->pending=true;
}
#define EXPORT extern "C" __declspec(dllexport)
EXPORT const char* gpu_error(){return error.c_str();}
EXPORT void* gpu_open(const char* source){try{return new Engine(source);}catch(const std::exception& e){error=e.what();return nullptr;}}
EXPORT void gpu_close(Engine* engine){
    if(engine&&engine->injected){error="Borrowed injected Engine is owned by SingleDeviceProof";return;}
    delete engine;
}
EXPORT int gpu_flush_checked(Engine* engine){try{if(!engine)throw std::runtime_error("Missing Engine");auto* context=engine->active_context();if(engine->canvasMode){engine->skippedFlushes++;return 1;}context->Flush();engine->suppressibleFlushes++;return 1;}catch(const std::exception& ex){error=ex.what();return 0;}}
EXPORT void gpu_flush(Engine* engine){gpu_flush_checked(engine);}
EXPORT const char* gpu_adapter(Engine* engine){return engine->adapter.c_str();}
EXPORT UINT gpu_flags(Engine* engine){return engine->device->GetCreationFlags();}
EXPORT void gpu_free(Texture* texture){delete texture;}
EXPORT void* gpu_texture(Engine* engine,UINT width,UINT height,UINT flags,const void* data,UINT length){
    try{
        if(!width||!height||width>1024||height>1024||flags>3)throw std::runtime_error("Invalid texture dimensions/flags");
        bool floating=(flags&1)!=0,readonly=(flags&2)!=0;
        auto texture=std::make_unique<Texture>();texture->width=width;texture->height=height;texture->bytes=floating?16:4;
        if(data&&length!=width*height*texture->bytes)throw std::runtime_error("Texture byte count mismatch");
        D3D11_TEXTURE2D_DESC desc{};desc.Width=width;desc.Height=height;desc.MipLevels=desc.ArraySize=1;
        desc.Format=floating?DXGI_FORMAT_R32G32B32A32_FLOAT:DXGI_FORMAT_R8G8B8A8_UNORM;
        desc.SampleDesc.Count=1;desc.BindFlags=D3D11_BIND_SHADER_RESOURCE|(readonly?0:D3D11_BIND_UNORDERED_ACCESS);
        D3D11_SUBRESOURCE_DATA initial{};initial.pSysMem=data;initial.SysMemPitch=width*texture->bytes;
        check(engine->device->CreateTexture2D(&desc,data?&initial:nullptr,&texture->image),"Create texture");
        check(engine->device->CreateShaderResourceView(texture->image.Get(),nullptr,&texture->srv),"Create SRV");
        if(!readonly)check(engine->device->CreateUnorderedAccessView(texture->image.Get(),nullptr,&texture->uav),"Create UAV");
        register_texture(engine,texture.get());if(engine->injected)texture_cpu_valid(texture.get(),data,length);
        return texture.release();
    }catch(const std::exception& e){error=e.what();return nullptr;}
}
EXPORT int gpu_write(Engine* engine,Texture* texture,const void* data,UINT length){
    try{
    if(!data||length!=texture->width*texture->height*texture->bytes){error="Upload byte count mismatch";return 0;}
    auto* context=engine->active_context();
    texture->pending=false;
    context->UpdateSubresource(texture->image.Get(),0,nullptr,data,texture->width*texture->bytes,0);
    if(engine->injected)texture_cpu_valid(texture,data,length);return 1;
    }catch(const std::exception& ex){error=ex.what();return 0;}
}
EXPORT int gpu_run(Engine* engine,UINT pass,Texture* a,Texture* b,Texture* c,Texture* out,Texture* extra,const void* parameters){
    try{
    if(pass>6||!out||!parameters){error="Invalid compute dispatch";return 0;}
    const int* integers=(const int*)((const char*)parameters+32);
    if(pass>=5&&(integers[4]<=0||integers[5]<=0||integers[2]<0||integers[3]<0||
       (UINT)integers[2]+integers[4]>out->width||(UINT)integers[3]+integers[5]>out->height)){
        error="Invalid material dispatch rectangle";return 0;}
    ID3D11ShaderResourceView* inputs[]={a?a->srv.Get():nullptr,b?b->srv.Get():nullptr,c?c->srv.Get():nullptr};
    ID3D11UnorderedAccessView* outputs[]={out->uav.Get(),extra?extra->uav.Get():nullptr};
    engine->active_context()->UpdateSubresource(engine->constants.Get(),0,nullptr,parameters,0,0);
    engine->active_context()->CSSetShader(engine->shaders[pass].Get(),nullptr,0);
    engine->active_context()->CSSetConstantBuffers(0,1,engine->constants.GetAddressOf());
    engine->active_context()->CSSetShaderResources(0,3,inputs);engine->active_context()->CSSetUnorderedAccessViews(0,2,outputs,nullptr);
    UINT width=extra?extra->width:out->width,height=extra?extra->height:out->height;
    if(pass>=5){width=integers[4];height=integers[5];}
    out->pending=false;if(extra)extra->pending=false;
    engine->active_context()->Dispatch((width+7)/8,(height+7)/8,1);
    if(engine->injected){
        bool bounded=true;const float* values=static_cast<const float*>(parameters);
        for(UINT i=0;i<8;i++)if(!std::isfinite(values[i])||std::abs(values[i])>1e6f)bounded=false;
        for(Texture* t:{out,extra})if(t){texture_touch(t);t->unitField=false;t->finiteKnown=false;t->nonnegativeKnown=false;
            t->validX=pass>=5?UINT(integers[2]):0;t->validY=pass>=5?UINT(integers[3]):0;t->validW=pass>=5?UINT(integers[4]):t->width;t->validH=pass>=5?UINT(integers[5]):t->height;
            if(pass==0&&t==extra){t->finiteKnown=bounded;t->nonnegativeKnown=bounded;}
            else if((pass==1||pass==2)&&b){t->finiteKnown=b->finiteKnown;t->nonnegativeKnown=b->nonnegativeKnown;}
            else if(pass==6)t->finiteKnown=bounded&&a&&a->unitField;
        }
    }
    ID3D11ShaderResourceView* empty[3]={};ID3D11UnorderedAccessView* none[2]={};
    engine->active_context()->CSSetShaderResources(0,3,empty);engine->active_context()->CSSetUnorderedAccessViews(0,2,none,nullptr);
    HRESULT hr=engine->device->GetDeviceRemovedReason();
    if(FAILED(hr)){char code[64];sprintf_s(code,"D3D11 device removed: 0x%08lx",hr);error=code;return 0;}return 1;
    }catch(const std::exception& ex){error=ex.what();return 0;}
}
EXPORT int gpu_stage(Engine* engine,Texture* texture){
    try{stage(engine,texture);return 1;}
    catch(const std::exception& e){error=e.what();return 0;}
}
EXPORT int gpu_read(Engine* engine,Texture* texture,void* output,UINT length){
    try{
        if(!output||length!=texture->width*texture->height*texture->bytes)throw std::runtime_error("Readback byte count mismatch");
        if(!texture->pending)stage(engine,texture,true);
        D3D11_MAPPED_SUBRESOURCE mapped{};
        HRESULT status=engine->active_context()->Map(texture->staging.Get(),0,D3D11_MAP_READ,D3D11_MAP_FLAG_DO_NOT_WAIT,&mapped);
        if(status==DXGI_ERROR_WAS_STILL_DRAWING){
            // Submit the short readback and poll without giving up a scheduler quantum.
            engine->active_context()->Flush();
            ULONGLONG deadline=GetTickCount64()+2000;
            do {
                if(GetTickCount64()>=deadline)throw std::runtime_error("GPU readback timed out");
                YieldProcessor();
                status=engine->active_context()->Map(texture->staging.Get(),0,D3D11_MAP_READ,D3D11_MAP_FLAG_DO_NOT_WAIT,&mapped);
            } while(status==DXGI_ERROR_WAS_STILL_DRAWING);
        }
        check(status,"Map readback");
        UINT pitch=texture->width*texture->bytes;
        for(UINT row=0;row<texture->height;row++)memcpy((char*)output+row*pitch,(char*)mapped.pData+row*mapped.RowPitch,pitch);
        engine->active_context()->Unmap(texture->staging.Get(),0);texture->pending=false;return 1;
    }catch(const std::exception& e){error=e.what();return 0;}
}

// Exact Pillow byte mask arithmetic. CPU SIMD composition; GPU materials/Bloom are unchanged.
static void visibility_mask(Engine* engine,UINT width,UINT height,const int* positions,const unsigned char* tiles,UINT count,UINT baseline){
    if(!engine||!width||!height||width>1024||height>1024||count>16||baseline>255||(count&&(!positions||!tiles)))throw std::runtime_error("Invalid visibility buffer");
        auto& mask=engine->visibility;mask.assign(size_t(width)*height,(unsigned char)baseline);
        for(UINT i=0;i<count;i++){
            int cx=positions[i*2],cy=positions[i*2+1];
            if(cx < -1000000||cx>1000000||cy < -1000000||cy>1000000)throw std::runtime_error("Invalid visibility position");
            int left=std::max(0,cx-128),right=std::min(int(width),cx+128);
            int top=std::max(0,cy-128),bottom=std::min(int(height),cy+128);
            for(int y=top;y<bottom;y++){
                auto* row=mask.data()+size_t(y)*width;
                const auto* light=tiles+size_t(i)*65536+size_t(y-cy+128)*256;
                int x=left;
                for(;x+16<=right;x+=16){
                    auto previous=_mm_loadu_si128((const __m128i*)(row+x));
                    auto value=_mm_loadu_si128((const __m128i*)(light+x-cx+128));
                    _mm_storeu_si128((__m128i*)(row+x),_mm_max_epu8(previous,value));
                }
                for(;x<right;x++)row[x]=std::max(row[x],light[x-cx+128]);
            }
        }
 }
EXPORT int cpu_visibility_mask(Engine* engine,unsigned char* output,UINT width,UINT height,const int* positions,const unsigned char* tiles,UINT count,UINT baseline){
    try{if(!output)throw std::runtime_error("Invalid visibility buffer");visibility_mask(engine,width,height,positions,tiles,count,baseline);memcpy(output,engine->visibility.data(),size_t(width)*height);return 1;}
    catch(const std::exception& e){error=e.what();return 0;}
}
EXPORT int cpu_visibility(Engine* engine,const unsigned char* source,unsigned char* output,
                         UINT width,UINT height,const int* positions,
                         const unsigned char* tiles,UINT count,UINT baseline){
    try{
        if(!engine||!source||!output||!width||!height||width>1024||height>1024||count>16||baseline>255||
           (count&&(!positions||!tiles)))throw std::runtime_error("Invalid visibility buffer");
        visibility_mask(engine,width,height,positions,tiles,count,baseline);auto& mask=engine->visibility;
        const auto zero=_mm_setzero_si128(),one=_mm_set1_epi16(1);
        size_t i=0;
        for(;i+4<=mask.size();i+=4){
            auto weights=_mm_set_epi32(int(0xff000000u|mask[i+3]*0x010101u),int(0xff000000u|mask[i+2]*0x010101u),
                                      int(0xff000000u|mask[i+1]*0x010101u),int(0xff000000u|mask[i]*0x010101u));
            auto pixels=_mm_loadu_si128((const __m128i*)(source+4*i));
            auto lo=_mm_add_epi16(_mm_mullo_epi16(_mm_unpacklo_epi8(pixels,zero),_mm_unpacklo_epi8(weights,zero)),one);
            auto hi=_mm_add_epi16(_mm_mullo_epi16(_mm_unpackhi_epi8(pixels,zero),_mm_unpackhi_epi8(weights,zero)),one);
            lo=_mm_srli_epi16(_mm_add_epi16(lo,_mm_srli_epi16(lo,8)),8);
            hi=_mm_srli_epi16(_mm_add_epi16(hi,_mm_srli_epi16(hi,8)),8);
            _mm_storeu_si128((__m128i*)(output+4*i),_mm_packus_epi16(lo,hi));
        }
        for(;i<mask.size();i++){
            unsigned int value=mask[i];
            output[4*i]=source[4*i]*value/255;output[4*i+1]=source[4*i+1]*value/255;
            output[4*i+2]=source[4*i+2]*value/255;output[4*i+3]=source[4*i+3];
        }
        return 1;
    }catch(const std::exception& e){error=e.what();return 0;}
}

// Immutable far layer is opaque. Fuse the two crops and Pillow source-over without intermediate images.
// GPU supplies reflected radiance and transmission; background is composed once on the CPU.
EXPORT int cpu_water_composite(const unsigned char* source,unsigned char* output,const float* material,
                               UINT width,UINT height,UINT pitch){
    try{
        if(!source||!output||!material||!width||!height||width>64||height>64||pitch<width||pitch>1024)
            throw std::runtime_error("Invalid E01 material buffer");
        static const auto linear=[](){std::vector<double> v(256);for(int i=0;i<256;i++){
            double c=i/255.;v[i]=c<=.04045?c/12.92:std::pow((c+.055)/1.055,2.4);}return v;}();
        static const auto display=[](){std::vector<unsigned char> v(4096);for(int i=0;i<4096;i++){
            double c=i/4095.;double s=c<=.0031308?c*12.92:1.055*std::pow(c,1/2.4)-.055;
            v[i]=(unsigned char)std::floor(s*255+.5);}return v;}();
        for(UINT y=0;y<height;y++)for(UINT x=0;x<width;x++){
            const float* m=material+4*(size_t(y)*pitch+x);size_t pixel=4*(size_t(y)*width+x);
            if(!std::isfinite(m[0])||!std::isfinite(m[1])||!std::isfinite(m[2])||!std::isfinite(m[3]))
                throw std::runtime_error("Nonfinite E01 material");
            if(m[3]==1&&m[0]==0&&m[1]==0&&m[2]==0){memcpy(output+pixel,source+pixel,4);continue;}
            for(int c=0;c<3;c++){
                double value=std::clamp(linear[source[pixel+c]]*m[3]+m[c],0.,1.);
                output[pixel+c]=display[(UINT)std::floor(value*4095+.5)];
            }
            output[pixel+3]=source[pixel+3];
        }
        return 1;
    }catch(const std::exception& e){error=e.what();return 0;}
}

EXPORT int cpu_landscape(const unsigned char* distant,UINT fw,UINT fh,const unsigned char* middle,UINT mw,UINT mh,
                         unsigned char* output,UINT width,UINT height,int fx,int fy,int mx,int my){
    if(!distant||!middle||!output||!width||!height||width>1024||height>1024||fx<0||fy<0||mx<0||my<0||
       size_t(fx)+width>fw||size_t(fy)+height>fh||size_t(mx)+width>mw||size_t(my)+height>mh){error="Invalid landscape bounds";return 0;}
    const auto zero=_mm_setzero_si128(),maximum=_mm_set1_epi16(255),one=_mm_set1_epi16(1),rounding=_mm_set1_epi16(128);
    const auto alpha=_mm_set1_epi32(int(0xff000000u));
    for(UINT y=0;y<height;y++){
        const auto* f=distant+(size_t(y+fy)*fw+fx)*4;const auto* m=middle+(size_t(y+my)*mw+mx)*4;
        auto* out=output+size_t(y)*width*4;UINT x=0;
        for(;x+4<=width;x+=4){
            auto src=_mm_loadu_si128((const __m128i*)(m+4*x)),dst=_mm_loadu_si128((const __m128i*)(f+4*x));
            auto slo=_mm_unpacklo_epi8(src,zero),shi=_mm_unpackhi_epi8(src,zero);
            auto alo=_mm_shufflehi_epi16(_mm_shufflelo_epi16(slo,_MM_SHUFFLE(3,3,3,3)),_MM_SHUFFLE(3,3,3,3));
            auto ahi=_mm_shufflehi_epi16(_mm_shufflelo_epi16(shi,_MM_SHUFFLE(3,3,3,3)),_MM_SHUFFLE(3,3,3,3));
            auto lo=_mm_add_epi16(_mm_mullo_epi16(slo,alo),_mm_mullo_epi16(_mm_unpacklo_epi8(dst,zero),_mm_sub_epi16(maximum,alo)));
            auto hi=_mm_add_epi16(_mm_mullo_epi16(shi,ahi),_mm_mullo_epi16(_mm_unpackhi_epi8(dst,zero),_mm_sub_epi16(maximum,ahi)));
            lo=_mm_add_epi16(lo,rounding);hi=_mm_add_epi16(hi,rounding);
            lo=_mm_srli_epi16(_mm_add_epi16(lo,_mm_srli_epi16(lo,8)),8);hi=_mm_srli_epi16(_mm_add_epi16(hi,_mm_srli_epi16(hi,8)),8);
            _mm_storeu_si128((__m128i*)(out+4*x),_mm_or_si128(_mm_packus_epi16(lo,hi),alpha));
        }
        for(;x<width;x++){
            unsigned a=m[4*x+3];for(int c=0;c<3;c++)out[4*x+c]=(m[4*x+c]*a+f[4*x+c]*(255-a)+127)/255;
            out[4*x+3]=255;
        }
    }
    return 1;
}

EXPORT int cpu_present_nearest(const unsigned char* source,unsigned char* output,UINT sw,UINT sh,UINT ow,UINT oh,int sx,int sy,int w,int h,int dx,int dy,int dw,int dh,UINT flatten){
    if(!source||!output||!sw||!sh||sw>4096||sh>4096||!ow||!oh||ow>16384||oh>16384||w<=0||h<=0||dw<=0||dh<=0||dw>32768||dh>32768||sx<0||sy<0||sx+w>int(sw)||sy+h>int(sh)||dx>int(ow)||dy>int(oh)||dx+dw<0||dy+dh<0)return 0;
    int x0=std::max(0,dx),x1=std::min(int(ow),dx+dw),y0=std::max(0,dy),y1=std::min(int(oh),dy+dh),last=-1;
    std::vector<int> xs(x1-x0);
    for(int x=x0;x<x1;x++)xs[x-x0]=sx+int(((2ll*(x-dx)+1)*w-1)/(2ll*dw));
    for(int y=y0;y<y1;y++){
        int iy=sy+int(((2ll*(y-dy)+1)*h-1)/(2ll*dh));auto* row=output+(size_t(y)*ow+x0)*4;
        if(iy==last){memcpy(row,row-ow*4,size_t(x1-x0)*4);continue;}last=iy;
        for(int x=x0;x<x1;x++){
            const auto* p=source+(size_t(iy)*sw+xs[x-x0])*4;auto* q=row+(x-x0)*4;
            if(flatten&&p[3]!=255){for(int c=0;c<3;c++)q[c]=(p[c]*p[3]+(c==0?99:c==1?108:112)*(255-p[3])+127)/255;q[3]=255;}
            else memcpy(q,p,4);
        }
    }return 1;
}
EXPORT int cpu_sensor_boxes(const float* a,const float* b,UINT n,double u,double ox,double oy,const UINT* offsets,const UINT* indices,UINT groups,double* out){
    if(!a||!b||!offsets||!indices||!out||!n||n>250000||groups>256||!std::isfinite(u)||u<0||u>1||!std::isfinite(ox)||!std::isfinite(oy)||offsets[0])return 0;
    for(UINT g=0;g<groups;g++){
        if(offsets[g]>=offsets[g+1]||offsets[g+1]>n*4)return 0;
        double x0=INFINITY,y0=INFINITY,x1=-INFINITY,y1=-INFINITY;
        for(UINT k=offsets[g];k<offsets[g+1];k++){
            UINT i=indices[k];if(i>=n)return 0;
            double x=double(a[2*i])+(double(b[2*i])-a[2*i])*u-ox,y=double(a[2*i+1])+(double(b[2*i+1])-a[2*i+1])*u-oy;
            if(!std::isfinite(x)||!std::isfinite(y))return 0;
            x0=std::min(x0,x);y0=std::min(y0,y);x1=std::max(x1,x);y1=std::max(y1,y);
        }
        out[g*4]=x0-.5;out[g*4+1]=y0-.5;out[g*4+2]=x1+.5;out[g*4+3]=y1+.5;
    }return 1;
}

// Flatten over the renderer clear color, convert and copy directly into the locked BGRA rows.
EXPORT int cpu_frame_upload(const unsigned char* source,unsigned char* output,UINT width,UINT height,UINT pitch,UINT clear){
    if(!source||!output||!width||!height||width>4096||height>4096||pitch<width*4){error="Invalid upload buffer";return 0;}
    const auto alpha=_mm_set1_epi32(int(0xff000000u)),keep=_mm_set1_epi32(int(0xff00ff00u));
    const auto byte=_mm_set1_epi32(255),zero=_mm_setzero_si128(),maximum=_mm_set1_epi16(255),rounding=_mm_set1_epi16(128);
    const auto background=_mm_set1_epi32(int(clear|0xff000000u)),bg=_mm_unpacklo_epi8(background,zero);
    for(UINT y=0;y<height;y++){
        const auto* row=source+size_t(y)*width*4;auto* target=output+size_t(y)*pitch;UINT x=0;
        for(;x+4<=width;x+=4){
            auto pixels=_mm_loadu_si128((const __m128i*)(row+x*4));auto coverage=_mm_and_si128(pixels,alpha);
            if(_mm_movemask_epi8(_mm_cmpeq_epi32(coverage,alpha))!=65535){
                if(_mm_movemask_epi8(_mm_cmpeq_epi32(coverage,zero))==65535)pixels=background;
                else{
                    auto slo=_mm_unpacklo_epi8(pixels,zero),shi=_mm_unpackhi_epi8(pixels,zero);
                    auto alo=_mm_shufflehi_epi16(_mm_shufflelo_epi16(slo,_MM_SHUFFLE(3,3,3,3)),_MM_SHUFFLE(3,3,3,3));
                    auto ahi=_mm_shufflehi_epi16(_mm_shufflelo_epi16(shi,_MM_SHUFFLE(3,3,3,3)),_MM_SHUFFLE(3,3,3,3));
                    auto lo=_mm_add_epi16(_mm_mullo_epi16(slo,alo),_mm_mullo_epi16(bg,_mm_sub_epi16(maximum,alo)));
                    auto hi=_mm_add_epi16(_mm_mullo_epi16(shi,ahi),_mm_mullo_epi16(bg,_mm_sub_epi16(maximum,ahi)));
                    lo=_mm_add_epi16(lo,rounding);hi=_mm_add_epi16(hi,rounding);
                    lo=_mm_srli_epi16(_mm_add_epi16(lo,_mm_srli_epi16(lo,8)),8);hi=_mm_srli_epi16(_mm_add_epi16(hi,_mm_srli_epi16(hi,8)),8);
                    pixels=_mm_or_si128(_mm_packus_epi16(lo,hi),alpha);
                }
            }
            auto swapped=_mm_or_si128(_mm_and_si128(pixels,keep),_mm_or_si128(_mm_slli_epi32(_mm_and_si128(pixels,byte),16),_mm_and_si128(_mm_srli_epi32(pixels,16),byte)));
            _mm_storeu_si128((__m128i*)(target+x*4),swapped);
        }
        for(;x<width;x++){
            unsigned a=row[x*4+3];
            for(int c=0;c<3;c++)target[x*4+2-c]=(row[x*4+c]*a+((clear>>(c*8))&255)*(255-a)+127)/255;
            target[x*4+3]=255;
        }
    }
    return 1;
}

#include "rig_native.h"
#include "vfx_native.h"
#include "vfx_linear_native.h"
#include "vfx_random.h"
#include "physics_native.h"
#include "single_device_native.h"
#include "canvas_native.h"

#include "water_native.h"
#include "presentation_native.h"
#include "core_hurt_native.h"
#include "combat_native.h"
