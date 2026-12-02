#pragma once
#include <array>

struct GPUCanvas {
    SingleDeviceProbe* proof;Engine* engine;UINT width,height,pixels;
    bool generating=false,initialized=false,poisoned=false,frameWritten=false;
    uint64_t guardSerial=0,operations=0,uploaded=0,totalDispatches=0,qaReads=0,presents=0,codeBytes=0,extracts=0,textureCopies=0,transferBytes=0;
    std::vector<unsigned char> owned;
    ComPtr<ID3D11Buffer> frame,upload,coeff,constants,staging;
    ComPtr<ID3D11ShaderResourceView> frameSRV,uploadSRV,coeffSRV;
    ComPtr<ID3D11UnorderedAccessView> frameUAV;
    ComPtr<ID3D11Buffer> tables[4];ComPtr<ID3D11ShaderResourceView> tableSRV[4];
    ComPtr<ID3D11ComputeShader> compute[8];ComPtr<ID3D11VertexShader> vs;ComPtr<ID3D11PixelShader> ps;
    using Params=std::array<int,40>;
    double presentationTint=0.;UINT presentationColour=0,presentationOpacity=255;
    static constexpr uint64_t uploadCap=32ull*1024*1024;
    void alive(){proof->alive();if(poisoned||proof->engine.get()!=engine)throw std::runtime_error("Canvas parent is closed or Canvas is poisoned");}
    void guarded(){alive();proof->inFrame();engine->active_context();}
    void mutation(){guarded();if(!generating||guardSerial!=proof->begins)throw std::runtime_error("Canvas mutation requires its generation frame");}
    void requireImage(){if(!initialized)throw std::runtime_error("Initialize Canvas with clear or full upload before composition");}
    void reserve(UINT bytes=0){mutation();if(operations>=1024||uploaded+bytes>uploadCap)throw std::runtime_error("Canvas per-frame operation/upload cap exceeded");}
    static void origin(int x,int y,UINT scale){if(x < -1000000||x>1000000||y < -1000000||y>1000000||!scale||scale>3)throw std::runtime_error("Invalid Canvas integer origin/scale");}
    UINT area(UINT w,UINT h,UINT bytes)const{
        if(!w||!h||w>(bytes==32?64u:1024u)||h>(bytes==32?64u:1024u)||
           (bytes!=32&&uint64_t(w)*h>pixels)||uint64_t(w)*h*bytes>UINT_MAX)throw std::runtime_error("Canvas patch exceeds owned upload capacity");
        return w*h*bytes;
    }
    Params params(int x,int y,UINT w,UINT h,UINT scale=1){
        origin(x,y,scale);Params p{};p[0]=width;p[1]=height;p[4]=x;p[5]=y;p[6]=scale;p[7]=1000000;
        p[8]=std::max(0,x);p[9]=std::max(0,y);p[10]=std::max(0,std::min(int(width),x+int(w*scale))-p[8]);p[11]=std::max(0,std::min(int(height),y+int(h*scale))-p[9]);
        p[14]=w;p[15]=h;p[16]=255;memcpy(p.data()+32,&presentationTint,8);p[34]=presentationColour;p[35]=presentationOpacity;return p;
    }
    void buffer(UINT bytes,UINT stride,UINT flags,const void* initial,ComPtr<ID3D11Buffer>& out,ComPtr<ID3D11ShaderResourceView>* srv=nullptr){
        D3D11_BUFFER_DESC d{};d.ByteWidth=bytes;d.Usage=initial?D3D11_USAGE_IMMUTABLE:D3D11_USAGE_DEFAULT;d.BindFlags=flags;d.MiscFlags=D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;d.StructureByteStride=stride;
        D3D11_SUBRESOURCE_DATA data{};data.pSysMem=initial;
        check(engine->device->CreateBuffer(&d,initial?&data:nullptr,out.GetAddressOf()),"Create bounded Canvas buffer");
        if(srv){D3D11_SHADER_RESOURCE_VIEW_DESC v{};v.Format=DXGI_FORMAT_UNKNOWN;v.ViewDimension=D3D11_SRV_DIMENSION_BUFFER;v.Buffer.NumElements=bytes/stride;
            check(engine->device->CreateShaderResourceView(out.Get(),&v,srv->GetAddressOf()),"Create Canvas buffer SRV");}
    }
    ComPtr<ID3DBlob> compile(const char* source,UINT length,const char* entry,const char* target){
        ComPtr<ID3DBlob> code,diagnostic;HRESULT hr=D3DCompile(source,length,"canvas.hlsl",nullptr,nullptr,entry,target,
            D3DCOMPILE_ENABLE_STRICTNESS|D3DCOMPILE_IEEE_STRICTNESS|D3DCOMPILE_OPTIMIZATION_LEVEL3,0,&code,&diagnostic);
        if(FAILED(hr)&&diagnostic)throw std::runtime_error(std::string(static_cast<const char*>(diagnostic->GetBufferPointer()),diagnostic->GetBufferSize()));check(hr,entry);
        if(code->GetBufferSize()>262144)throw std::runtime_error("Canvas shader bytecode cap exceeded");codeBytes+=code->GetBufferSize();return code;
    }
    GPUCanvas(SingleDeviceProbe* p,const char* shader,UINT length,UINT w,UINT h):proof(p),engine(p->engine.get()),width(w),height(h),pixels(w*h){
        proof->alive();if(proof->active||!engine->injected||engine->canvasAttached)throw std::runtime_error("Create one Canvas outside the owning Proof guard");
        if(!w||!h||w>1024||h>1024)throw std::runtime_error("Canvas viewport must be 1..1024 per axis");
        D3D11_FEATURE_DATA_DOUBLES doubles{};D3D11_FEATURE_DATA_D3D11_OPTIONS options{};
        check(engine->device->CheckFeatureSupport(D3D11_FEATURE_DOUBLES,&doubles,sizeof(doubles)),"Query Canvas FP64 support");
        check(engine->device->CheckFeatureSupport(D3D11_FEATURE_D3D11_OPTIONS,&options,sizeof(options)),"Query Canvas extended double instructions");
        if(!doubles.DoublePrecisionFloatShaderOps||!options.ExtendedDoublesShaderInstructions)throw std::runtime_error("Canvas requires FP64 and D3D11.1 extended double instructions");
        owned.resize(std::max(size_t(pixels)*4,size_t(128*1024)));
        buffer((pixels+1)*4,4,D3D11_BIND_SHADER_RESOURCE|D3D11_BIND_UNORDERED_ACCESS,nullptr,frame,&frameSRV);
        D3D11_UNORDERED_ACCESS_VIEW_DESC u{};u.Format=DXGI_FORMAT_UNKNOWN;u.ViewDimension=D3D11_UAV_DIMENSION_BUFFER;u.Buffer.NumElements=pixels+1;
        check(engine->device->CreateUnorderedAccessView(frame.Get(),&u,&frameUAV),"Create Canvas packed UAV");
        buffer(pixels*4,4,D3D11_BIND_SHADER_RESOURCE,nullptr,upload,&uploadSRV);buffer(128*1024,32,D3D11_BIND_SHADER_RESOURCE,nullptr,coeff,&coeffSRV);
        const auto& bloom=rig_bloom_tables();std::array<UINT,4096> bd{},dd{};std::array<double,256> dl{};
        for(UINT i=0;i<256;i++){double c=i/255.;dl[i]=c<=.04045?c/12.92:std::pow((c+.055)/1.055,2.4);}
        for(UINT i=0;i<4096;i++){bd[i]=bloom.display[i];double c=i/4095.;double v=c<=.0031308?c*12.92:1.055*std::pow(c,1/2.4)-.055;dd[i]=UINT(std::floor(v*255+.5));}
        buffer(256*4,4,D3D11_BIND_SHADER_RESOURCE,bloom.linear,tables[0],&tableSRV[0]);buffer(4096*4,4,D3D11_BIND_SHADER_RESOURCE,bd.data(),tables[1],&tableSRV[1]);
        buffer(256*8,8,D3D11_BIND_SHADER_RESOURCE,dl.data(),tables[2],&tableSRV[2]);buffer(4096*4,4,D3D11_BIND_SHADER_RESOURCE,dd.data(),tables[3],&tableSRV[3]);
        D3D11_BUFFER_DESC cb{};cb.ByteWidth=sizeof(Params);cb.BindFlags=D3D11_BIND_CONSTANT_BUFFER;check(engine->device->CreateBuffer(&cb,nullptr,&constants),"Create Canvas constants");
        // Compile double first so the narrow feasibility probe fails before stage integration.
        const char* entries[]={"Clear","RGBA","LinearCPU","LinearGPU","Visibility","Bloom","RigPaint","Extract"};
        for(UINT i: {2u,3u,0u,1u,4u,5u,6u,7u}){auto code=compile(shader,length,entries[i],"cs_5_0");check(engine->device->CreateComputeShader(code->GetBufferPointer(),code->GetBufferSize(),nullptr,&compute[i]),entries[i]);}
        auto vertex=compile(shader,length,"CanvasVS","vs_5_0"),pixel=compile(shader,length,"CanvasPS","ps_5_0");
        check(engine->device->CreateVertexShader(vertex->GetBufferPointer(),vertex->GetBufferSize(),nullptr,&vs),"Create Canvas VS");
        check(engine->device->CreatePixelShader(pixel->GetBufferPointer(),pixel->GetBufferSize(),nullptr,&ps),"Create Canvas PS");engine->canvasAttached=true;
    }
    void begin(){guarded();if(generating)throw std::runtime_error("Nested Canvas generation");generating=true;frameWritten=false;guardSerial=proof->begins;operations=0;uploaded=4;engine->canvasMode=true;
        UINT zero=0;D3D11_BOX box{pixels*4,0,0,(pixels+1)*4,1,1};engine->active_context()->UpdateSubresource(frame.Get(),0,&box,&zero,0,0);}
    void end(){proof->owningThread();if(!generating||!proof->active||guardSerial!=proof->begins)throw std::runtime_error("Canvas generation frame is not active");generating=false;engine->canvasMode=false;}
    void reset(){alive();if(proof->active||generating)throw std::runtime_error("Reset Canvas after Proof frame ends");initialized=frameWritten=false;operations=uploaded=0;}
    void send(UINT entry,Params& p,Texture* color=nullptr,Texture* glow=nullptr){
        reserve();if(!p[10]||!p[11]){operations++;return;}
        auto* c=engine->active_context();ID3D11ShaderResourceView* inputs[9]={uploadSRV.Get(),color?color->srv.Get():nullptr,glow?glow->srv.Get():nullptr,
            tableSRV[0].Get(),tableSRV[1].Get(),tableSRV[2].Get(),tableSRV[3].Get(),coeffSRV.Get(),nullptr};
        c->UpdateSubresource(constants.Get(),0,nullptr,p.data(),0,0);c->CSSetConstantBuffers(0,1,constants.GetAddressOf());c->CSSetShader(compute[entry].Get(),nullptr,0);
        c->CSSetShaderResources(0,9,inputs);c->CSSetUnorderedAccessViews(0,1,frameUAV.GetAddressOf(),nullptr);c->Dispatch((p[10]+7)/8,(p[11]+7)/8,1);
        ID3D11ShaderResourceView* empty[9]={};ID3D11UnorderedAccessView* none=nullptr;c->CSSetUnorderedAccessViews(0,1,&none,nullptr);c->CSSetShaderResources(0,9,empty);
        frameWritten=true;operations++;totalDispatches++;HRESULT hr=engine->device->GetDeviceRemovedReason();if(FAILED(hr))poisoned=true;check(hr,"Canvas dispatch device status");
    }
    void uploadBytes(ID3D11Buffer* destination,const void* source,UINT bytes){
        reserve(bytes);if(!source||bytes>owned.size())throw std::runtime_error("Invalid owned Canvas upload");memcpy(owned.data(),source,bytes);
        D3D11_BOX box{0,0,0,bytes,1,1};engine->active_context()->UpdateSubresource(destination,0,&box,owned.data(),0,0);uploaded+=bytes;
    }
    Texture* texture(Texture* t,uint64_t revision,UINT sx,UINT sy,UINT w,UINT h,UINT bytes,bool finite=false){
        alive();if(std::find(engine->canvasTextures.begin(),engine->canvasTextures.end(),t)==engine->canvasTextures.end())throw std::runtime_error("Canvas texture is freed or belongs to another Engine");
        if(!t||t->owner!=engine||t->revision!=revision||t->bytes!=bytes||!w||!h||sx<t->validX||sy<t->validY||
           uint64_t(sx)+w>uint64_t(t->validX)+t->validW||uint64_t(sy)+h>uint64_t(t->validY)+t->validH||(finite&&!t->finiteKnown))
            throw std::runtime_error("Canvas texture revision/rectangle/finite contract mismatch");return t;
    }
    void clear(UINT rgba){reserve();auto p=params(0,0,width,height);p[21]=int(rgba);send(0,p);initialized=true;}
    void initializeTexture(Texture* t,uint64_t revision){
        reserve();if(frameWritten)throw std::runtime_error("Canvas texture initialization requires the first pixel write of its frame");
        texture(t,revision,0,0,width,height,4);
        if(t->width!=width||t->height!=height)throw std::runtime_error("Canvas initialization requires a full viewport texture");
        auto p=params(0,0,width,height);p[2]=5;
        send(1,p,t);initialized=true;textureCopies++;transferBytes+=uint64_t(width)*height*4;
    }
// Upload a bounded window from immutable stage art without a cropped CPU image.
    void stageWindow(Texture* texture,const unsigned char* data,UINT length,UINT sw,UINT sh,int x,int y){
        mutation();
        if(!engine->injected||std::find(engine->canvasTextures.begin(),engine->canvasTextures.end(),texture)==engine->canvasTextures.end())
            throw std::runtime_error("Window upload requires a live injected texture");
        if(!texture||texture->owner!=engine||texture->bytes!=4||!data||!sw||!sh||sw>8192||sh>8192||
           uint64_t(sw)*sh*4!=length||length>32u*1024*1024||x<0||y<0||uint64_t(x)+texture->width>sw||uint64_t(y)+texture->height>sh)
            throw std::runtime_error("Invalid immutable stage window");
        UINT bytes=texture->width*texture->height*4;reserve(bytes);
        auto* context=engine->active_context();
        context->UpdateSubresource(texture->image.Get(),0,nullptr,data+(size_t(y)*sw+x)*4,sw*4,0);
        texture->pending=false;texture_touch(texture);texture->validX=texture->validY=0;texture->validW=texture->width;texture->validH=texture->height;
        texture->finiteKnown=texture->unitField=texture->nonnegativeKnown=false;uploaded+=bytes;operations++;
}
    void rgba(const void* source,UINT n,UINT w,UINT h,int x,int y,UINT scale,UINT mode,UINT binary){
        UINT bytes=area(w,h,4);if(n!=bytes||mode>1||binary>1)throw std::runtime_error("Invalid Canvas RGBA patch");
        auto p=params(x,y,w,h,scale);reserve(bytes);bool full=mode==1&&x==0&&y==0&&w==width&&h==height&&scale==1&&!binary;
        if(!full)requireImage();uploadBytes(upload.Get(),source,bytes);p[2]=mode;p[17]=binary;send(1,p);if(full)initialized=true;
    }
    void rgbaTexture(Texture* t,uint64_t revision,UINT w,UINT h,int x,int y,UINT sx,UINT sy,UINT scale,UINT mode,UINT binary,UINT r,UINT g,UINT b){
        reserve();requireImage();if(mode>1||binary>1||r>255||g>255||b>255)throw std::runtime_error("Invalid Canvas texture mode/add");texture(t,revision,sx,sy,w,h,4);
        auto p=params(x,y,w,h,scale);p[2]=mode|4;p[12]=sx;p[13]=sy;p[17]=binary;p[18]=r;p[19]=g;p[20]=b;send(1,p,t);
        if(mode==1){textureCopies++;transferBytes+=uint64_t(w)*h*4;}
    }
    void extract(Texture* t,uint64_t revision,int x,int y,UINT w,UINT h){
        reserve();requireImage();
        if(std::find(engine->canvasTextures.begin(),engine->canvasTextures.end(),t)==engine->canvasTextures.end())throw std::runtime_error("Canvas extract target is freed or from another Engine");
        if(!t||t->owner!=engine||t->revision!=revision||t->bytes!=4||!t->uav||!w||!h||w>64||h>64||w>t->width||h>t->height||x<0||y<0||
           uint64_t(x)+w>width||uint64_t(y)+h>height)throw std::runtime_error("Invalid Canvas 64px GPU extract target/revision/rectangle");
        auto p=params(x,y,w,h);auto* c=engine->active_context();ID3D11ShaderResourceView* srvs[9]={};srvs[8]=frameSRV.Get();
        ID3D11UnorderedAccessView* outputs[2]={nullptr,t->uav.Get()};
        c->UpdateSubresource(constants.Get(),0,nullptr,p.data(),0,0);c->CSSetConstantBuffers(0,1,constants.GetAddressOf());c->CSSetShader(compute[7].Get(),nullptr,0);
        c->CSSetShaderResources(0,9,srvs);c->CSSetUnorderedAccessViews(0,2,outputs,nullptr);c->Dispatch((w+7)/8,(h+7)/8,1);
        ID3D11ShaderResourceView* empty[9]={};ID3D11UnorderedAccessView* none[2]={};c->CSSetUnorderedAccessViews(0,2,none,nullptr);c->CSSetShaderResources(0,9,empty);
        t->pending=false;texture_touch(t);t->validX=t->validY=0;t->validW=w;t->validH=h;t->finiteKnown=t->unitField=t->nonnegativeKnown=false;
        operations++;totalDispatches++;extracts++;transferBytes+=uint64_t(w)*h*4;
        HRESULT hr=engine->device->GetDeviceRemovedReason();if(FAILED(hr))poisoned=true;check(hr,"Canvas extraction device status");
    }
    void linear(const void* source,UINT n,UINT w,UINT h,int x,int y){
        UINT bytes=area(w,h,32);if(!source||n!=bytes)throw std::runtime_error("Invalid Canvas double coefficients");reserve(bytes);requireImage();
        auto p=params(x,y,w,h);memcpy(owned.data(),source,bytes);
        for(UINT i=0;i<n/8;i++){double q;memcpy(&q,owned.data()+i*8,8);if(!std::isfinite(q))throw std::runtime_error("Nonfinite Canvas double coefficient");}
        D3D11_BOX box{0,0,0,bytes,1,1};engine->active_context()->UpdateSubresource(coeff.Get(),0,&box,owned.data(),0,0);uploaded+=bytes;send(2,p);
    }
    void material(Texture* t,uint64_t revision,UINT w,UINT h,int x,int y,UINT sx,UINT sy){
        reserve();requireImage();texture(t,revision,sx,sy,w,h,16,true);auto p=params(x,y,w,h);p[12]=sx;p[13]=sy;send(3,p,t);
    }
    void visibility(const unsigned char* source,UINT n,UINT w,UINT h,int x,int y){
        UINT capacity=area(w,h,4);if(!source||n!=w*h)throw std::runtime_error("Invalid Canvas visibility bytes");UINT bytes=(n+3u)&~3u;reserve(bytes);requireImage();
        auto p=params(x,y,w,h);
        memcpy(owned.data(),source,n);if(bytes>n)memset(owned.data()+n,0,bytes-n);
        D3D11_BOX box{0,0,0,bytes,1,1};engine->active_context()->UpdateSubresource(upload.Get(),0,&box,owned.data(),0,0);uploaded+=bytes;send(4,p);
    }
    void bloom(Texture* t,uint64_t revision,UINT w,UINT h,int x,int y,UINT sx,UINT sy,UINT scale){
        reserve();requireImage();texture(t,revision,sx,sy,w,h,16,true);if(!t->nonnegativeKnown)throw std::runtime_error("Canvas Bloom requires nonnegative certified RGB");auto p=params(x,y,w,h,scale);p[12]=sx;p[13]=sy;send(5,p,nullptr,t);
    }
    void rig(Rig* r,uint64_t revision,int x,int y,UINT scale,int waterY,UINT opacity){
        reserve();requireImage();origin(x,y,scale);if(std::find(engine->rigs.begin(),engine->rigs.end(),r)==engine->rigs.end())throw std::runtime_error("Canvas Rig is freed or from another Engine");
        if(!r||r->engine!=engine||!r->frameReady||r->canvasRevision!=revision||opacity>255||waterY < -1000000||waterY>1000000)throw std::runtime_error("Canvas Rig revision/prepared/water contract mismatch");
        if(r->bloom&&(!r->glow->finiteKnown||!r->glow->nonnegativeKnown))throw std::runtime_error("Canvas Rig Bloom finite contract mismatch");
        auto p=params(x,y,r->width,r->height,scale);p[7]=waterY;p[16]=opacity;p[3]=r->bloom?1:0;
        p[8]=std::max(0,x-int(6*scale));p[9]=std::max(0,y-int(6*scale));
        p[10]=std::max(0,std::min(int(width),x+int((r->width+6)*scale))-p[8]);p[11]=std::max(0,std::min(int(height),y+int((r->height+6)*scale))-p[9]);
        p[24]=r->colorRect.left;p[25]=r->colorRect.top;p[26]=r->colorRect.right;p[27]=r->colorRect.bottom;
        p[28]=r->glowRect.left;p[29]=r->glowRect.top;p[30]=r->glowRect.right;p[31]=r->glowRect.bottom;
        // ROI includes the same conservative color/glow union; pixels outside are exact identity.
        send(6,p,r->color.get(),r->bloom?r->glow.get():nullptr);
    }
    void present(int x,int y,UINT scale,UINT destW=0,UINT destH=0){
        guarded();requireImage();origin(x,y,scale);if(generating)throw std::runtime_error("End Canvas generation before presentation");if(operations>=1024)throw std::runtime_error("Canvas operation cap exceeded");
        auto p=params(x,y,width,height,scale);
        if(destW||destH){
            if(scale!=1||!destW||!destH||destW>16384||destH>16384)throw std::runtime_error("Invalid Canvas presentation rectangle");
            p[2]=1;p[14]=destW;p[15]=destH;
        }else{destW=width*scale;destH=height*scale;}
        D3D11_RECT clip{std::max(0,x),std::max(0,y),std::min(int(proof->width),x+int(destW)),std::min(int(proof->height),y+int(destH))};
        if(clip.left>=clip.right||clip.top>=clip.bottom){operations++;return;}auto* c=engine->active_context();
        c->UpdateSubresource(constants.Get(),0,nullptr,p.data(),0,0);c->OMSetRenderTargets(1,proof->target.GetAddressOf(),nullptr);c->OMSetBlendState(nullptr,nullptr,0xffffffff);c->OMSetDepthStencilState(proof->depthOff.Get(),0);
        D3D11_VIEWPORT vp{0,0,float(proof->width),float(proof->height),0,1};c->RSSetViewports(1,&vp);c->RSSetScissorRects(1,&clip);c->RSSetState(proof->raster.Get());
        c->IASetInputLayout(nullptr);c->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);c->VSSetShader(vs.Get(),nullptr,0);c->PSSetShader(ps.Get(),nullptr,0);
        c->PSSetConstantBuffers(0,1,constants.GetAddressOf());c->PSSetShaderResources(8,1,frameSRV.GetAddressOf());c->Draw(3,0);
        ID3D11ShaderResourceView* empty=nullptr;c->PSSetShaderResources(8,1,&empty);operations++;presents++;
    }
    void read(void* output,UINT n){
        guarded();requireImage();if(!output||n!=pixels*4)throw std::runtime_error("Invalid explicit Canvas QA readback");
        if(!staging){D3D11_BUFFER_DESC d{};d.ByteWidth=(pixels+1)*4;d.Usage=D3D11_USAGE_STAGING;d.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
            check(engine->device->CreateBuffer(&d,nullptr,&staging),"Create explicit Canvas QA staging");}
        auto* c=engine->active_context();c->CopyResource(staging.Get(),frame.Get());D3D11_MAPPED_SUBRESOURCE m{};check(c->Map(staging.Get(),0,D3D11_MAP_READ,0,&m),"Map explicit Canvas QA readback");
        UINT fault=0;memcpy(&fault,static_cast<unsigned char*>(m.pData)+pixels*4,4);
        if(!fault)memcpy(output,m.pData,n);c->Unmap(staging.Get(),0);qaReads++;
        if(fault){poisoned=true;throw std::runtime_error("Canvas GPU material finite invariant failed");}
    }
    ~GPUCanvas(){if(engine){engine->canvasMode=false;engine->canvasAttached=false;}}
};

#define CANVAS_CALL(body) try{if(!c)throw std::runtime_error("Missing Canvas");body;return 1;}catch(const std::exception& ex){error=ex.what();return 0;}
EXPORT void* gpu_canvas_create(SingleDeviceProbe* p,const char* shader,UINT n,UINT w,UINT h){try{if(!p||!shader||!n||n>65536||memchr(shader,0,n))throw std::runtime_error("Invalid Canvas source");return new GPUCanvas(p,shader,n,w,h);}catch(const std::exception& ex){error=ex.what();return nullptr;}}
EXPORT int gpu_canvas_begin(GPUCanvas* c){CANVAS_CALL(c->begin())}
EXPORT int gpu_canvas_end(GPUCanvas* c){CANVAS_CALL(c->end())}
EXPORT int gpu_canvas_reset(GPUCanvas* c){CANVAS_CALL(c->reset())}
EXPORT int gpu_canvas_clear(GPUCanvas* c,UINT rgba){CANVAS_CALL(c->clear(rgba))}
EXPORT int gpu_canvas_presentation(GPUCanvas* c,UINT colour,double k,UINT opacity){CANVAS_CALL(c->mutation();if(colour>0xffffff||!std::isfinite(k)||k<0||k>.2||opacity>255)throw std::runtime_error("Invalid presentation tint");c->presentationColour=colour;c->presentationTint=k;c->presentationOpacity=opacity;)}
EXPORT int gpu_canvas_initialize_texture(GPUCanvas* c,Texture* t,uint64_t revision){CANVAS_CALL(c->initializeTexture(t,revision))}
EXPORT int gpu_canvas_window(GPUCanvas* c,Texture* texture,const unsigned char* data,UINT length,UINT sw,UINT sh,int x,int y){CANVAS_CALL(c->stageWindow(texture,data,length,sw,sh,x,y))}
EXPORT int gpu_canvas_rgba(GPUCanvas* c,const void* data,UINT n,UINT w,UINT h,int x,int y,UINT scale,UINT copy,UINT binary){CANVAS_CALL(c->rgba(data,n,w,h,x,y,scale,copy,binary))}
EXPORT int gpu_canvas_rgba_texture(GPUCanvas* c,Texture* t,uint64_t revision,UINT w,UINT h,int x,int y,UINT sx,UINT sy,UINT scale,UINT copy,UINT binary,UINT r,UINT g,UINT b){CANVAS_CALL(c->rgbaTexture(t,revision,w,h,x,y,sx,sy,scale,copy,binary,r,g,b))}
EXPORT int gpu_canvas_extract(GPUCanvas* c,Texture* t,uint64_t revision,int x,int y,UINT w,UINT h){CANVAS_CALL(c->extract(t,revision,x,y,w,h))}
EXPORT int gpu_canvas_linear(GPUCanvas* c,const void* data,UINT n,UINT w,UINT h,int x,int y){CANVAS_CALL(c->linear(data,n,w,h,x,y))}
EXPORT int gpu_canvas_material(GPUCanvas* c,Texture* t,uint64_t revision,UINT w,UINT h,int x,int y,UINT sx,UINT sy){CANVAS_CALL(c->material(t,revision,w,h,x,y,sx,sy))}
EXPORT int gpu_canvas_visibility(GPUCanvas* c,const unsigned char* data,UINT n,UINT w,UINT h,int x,int y){CANVAS_CALL(c->visibility(data,n,w,h,x,y))}
EXPORT int gpu_canvas_bloom(GPUCanvas* c,Texture* t,uint64_t revision,UINT w,UINT h,int x,int y,UINT sx,UINT sy,UINT scale){CANVAS_CALL(c->bloom(t,revision,w,h,x,y,sx,sy,scale))}
EXPORT int gpu_canvas_rig(GPUCanvas* c,Rig* r,uint64_t revision,int x,int y,UINT scale,int waterY,UINT opacity){CANVAS_CALL(c->rig(r,revision,x,y,scale,waterY,opacity))}
EXPORT int gpu_canvas_present(GPUCanvas* c,int x,int y,UINT scale){CANVAS_CALL(c->present(x,y,scale))}
EXPORT int gpu_canvas_present_rect(GPUCanvas* c,int x,int y,UINT w,UINT h){CANVAS_CALL(if(!w||!h)throw std::runtime_error("Empty Canvas presentation rectangle");c->present(x,y,1,w,h))}
EXPORT int gpu_canvas_read_qa(GPUCanvas* c,void* data,UINT n){CANVAS_CALL(c->read(data,n))}
EXPORT int gpu_canvas_free(GPUCanvas* c){try{if(c){c->proof->owningThread();if(c->proof->active||c->generating)throw std::runtime_error("Close Canvas after Proof guard ends");}delete c;return 1;}catch(const std::exception& ex){error=ex.what();return 0;}}
EXPORT uint64_t gpu_canvas_texture_revision(GPUCanvas* c,Texture* t){try{if(!c)throw std::runtime_error("Missing Canvas");c->alive();if(std::find(c->engine->canvasTextures.begin(),c->engine->canvasTextures.end(),t)==c->engine->canvasTextures.end())throw std::runtime_error("Canvas texture is freed or from another Engine");return t->revision;}catch(const std::exception& ex){error=ex.what();return UINT64_MAX;}}
EXPORT uint64_t gpu_canvas_rig_revision(GPUCanvas* c,Rig* r){try{if(!c)throw std::runtime_error("Missing Canvas");c->alive();if(std::find(c->engine->rigs.begin(),c->engine->rigs.end(),r)==c->engine->rigs.end()||!r->frameReady)throw std::runtime_error("Canvas Rig is freed/unprepared/from another Engine");return r->canvasRevision;}catch(const std::exception& ex){error=ex.what();return UINT64_MAX;}}
EXPORT uint64_t gpu_canvas_stats(GPUCanvas* c,UINT field){try{if(!c)throw std::runtime_error("Missing Canvas");c->alive();switch(field){
    case 0:return (c->pixels+1ull)*4;case 1:return c->pixels*4ull+128*1024;case 2:return 35840+sizeof(GPUCanvas::Params);case 3:return c->owned.capacity();case 4:return c->staging?(c->pixels+1ull)*4:0;
    case 5:return c->operations;case 6:return c->uploaded;case 7:return c->totalDispatches;case 8:return c->qaReads;case 9:return c->presents;case 10:return c->codeBytes;case 11:return c->generating;case 12:return c->initialized;case 13:return c->poisoned;
    case 14:return c->extracts;case 15:return c->textureCopies;case 16:return c->transferBytes;
    case 17:return c->engine->suppressibleFlushes;case 18:return c->engine->skippedFlushes;default:return 0;}
}catch(const std::exception& ex){error=ex.what();return UINT64_MAX;}}
#undef CANVAS_CALL
