// 2D projected mesh renderer sharing the existing offscreen D3D11 device.
#include <cmath>
#include <cstdint>
#include <limits>

// Canonical depth planes avoid precision loss in hardware interpolation of thin triangles.
struct RigDepthPlane {float xh,xl,yh,yl,ch,cl;};
static float rig_depth_normal(float z,float low,float inverse){return .00001f+(z-low)*inverse*.99998f;}
static RigDepthPlane rig_depth_plane(const float* a,const float* b,const float* c){
    double d=(double(b[1])-c[1])*(double(a[0])-c[0])+(double(c[0])-b[0])*(double(a[1])-c[1]);
    if(!d)return {};
    double x=((double(b[1])-c[1])*(double(a[2])-c[2])+(double(c[1])-a[1])*(double(b[2])-c[2]))/d;
    double y=((double(c[0])-b[0])*(double(a[2])-c[2])+(double(a[0])-c[0])*(double(b[2])-c[2]))/d;
    double z=double(c[2])-x*c[0]-y*c[1];RigDepthPlane p{};
    p.xh=float(x);p.xl=float(x-double(p.xh));p.yh=float(y);p.yl=float(y-double(p.yh));p.ch=float(z);p.cl=float(z-double(p.ch));return p;
}
static float rig_depth_code(const RigDepthPlane& p,float x,float y){
    double z=(double(p.xh)+p.xl)*x+(double(p.yh)+p.yl)*y+(double(p.ch)+p.cl);
    float code=float(z*4095.+double(.0001f)),halfway=std::floor(code)+.5f;
    if(std::abs(code-halfway)<.01f)code=halfway;return std::max(1.f,std::nearbyint(code));
}
struct RigTarget {std::unique_ptr<Texture> texture;ComPtr<ID3D11RenderTargetView> rtv;};
struct RigRect {int left=0,top=0,right=0,bottom=0;bool empty()const{return left>=right||top>=bottom;}};
static RigRect rig_union(RigRect a,RigRect b){if(a.empty())return b;if(b.empty())return a;return {std::min(a.left,b.left),std::min(a.top,b.top),std::max(a.right,b.right),std::max(a.bottom,b.bottom)};}
static std::unique_ptr<Texture> rig_texture(Engine* e,UINT w,UINT h,bool floating=false){
    if(!w||!h||w>4096||h>8192)throw std::runtime_error("Invalid rig texture dimensions");
    auto p=std::make_unique<Texture>();p->width=w;p->height=h;p->bytes=floating?16:4;
    D3D11_TEXTURE2D_DESC d{};d.Width=w;d.Height=h;d.MipLevels=d.ArraySize=1;
    d.Format=floating?DXGI_FORMAT_R32G32B32A32_FLOAT:DXGI_FORMAT_R8G8B8A8_UNORM;d.SampleDesc.Count=1;
    d.BindFlags=D3D11_BIND_SHADER_RESOURCE|D3D11_BIND_UNORDERED_ACCESS|D3D11_BIND_RENDER_TARGET;
    check(e->device->CreateTexture2D(&d,nullptr,&p->image),"Create rig texture");
    check(e->device->CreateShaderResourceView(p->image.Get(),nullptr,&p->srv),"Create rig SRV");
    check(e->device->CreateUnorderedAccessView(p->image.Get(),nullptr,&p->uav),"Create rig UAV");register_texture(e,p.get());return p;
}
static std::unique_ptr<Texture> rig_mask(Engine* e,UINT w,UINT h){
    auto p=std::make_unique<Texture>();p->width=w;p->height=h;p->bytes=1;
    D3D11_TEXTURE2D_DESC d{};d.Width=w;d.Height=h;d.MipLevels=d.ArraySize=1;d.Format=DXGI_FORMAT_R8_UNORM;d.SampleDesc.Count=1;d.BindFlags=D3D11_BIND_SHADER_RESOURCE;
    check(e->device->CreateTexture2D(&d,nullptr,&p->image),"Create rig occlusion mask");
    check(e->device->CreateShaderResourceView(p->image.Get(),nullptr,&p->srv),"Create rig occlusion SRV");register_texture(e,p.get());return p;
}
struct Rig {
    Engine* engine;UINT width,height,vertices,indexCount,partCount;
    ComPtr<ID3D11ShaderResourceView> base;
    std::vector<ComPtr<ID3D11Buffer>> views;
    ComPtr<ID3D11Buffer> dynamic,index,constants,depthCoefficients;ComPtr<ID3D11ShaderResourceView> depthPlanes;
    ComPtr<ID3D11VertexShader> vs;ComPtr<ID3D11PixelShader> ps,winnerPS;
    ComPtr<ID3D11InputLayout> layout;ComPtr<ID3D11RasterizerState> raster;
    ComPtr<ID3D11DepthStencilState> depthState,colorDepthState;ComPtr<ID3D11Texture2D> depthImage,winnerImage;
    ComPtr<ID3D11DepthStencilView> depth;
    ComPtr<ID3D11RenderTargetView> winnerTarget;ComPtr<ID3D11ShaderResourceView> winnerView;
    ComPtr<ID3D11ComputeShader> compute[6];
    RigTarget maps[6];std::unique_ptr<Texture> raw,material,color,seed,horizontal,glow,scene,sceneOut,behind,occlusion;
    std::vector<UINT> parts,indicesCPU,vertexPart;std::vector<float> depthSource,depthPoints,depthPost;std::vector<RigDepthPlane> depthData;
    std::vector<std::vector<UINT>> glintVertices,fishGlintVertices;
    RigRect colorRect,glowRect;UINT bloomBoundSkips=0;float seedUpper=0;
    std::vector<float> poseCache,poseWork,partCache,partWork;
    float materialGlobals[8]{},frameLight[16]{};UINT materialView=0,maskVersion=0,frameMaskVersion=0;
    bool dynamicReady=false,materialReady=false,frameReady=false,rawReady=false;
    UINT fullReuse=0,materialReuse=0,dynamicUploads=0,prepareCalls=0;RigRect cachedBody,cachedGlints;
    UINT winnerDraws=0,colorDraws=0;
    UINT colorOnlyDispatches=0,lightSeedDispatches=0;
    uint64_t canvasRevision=0;
    bool depthReady=false,fullyOccluded=false;UINT depthUploads=0,depthHits=0;
    float params[32]{};UINT draws=0,dispatches=0,style=0;float highlightGain=1;bool bloom=false,occluded=false;

    void alive(){if(!engine)throw std::runtime_error("GPU rig parent device is closed");}
    void invalidate(){depthReady=dynamicReady=materialReady=frameReady=rawReady=false;}
    ComPtr<ID3DBlob> compile(const char* source,const char* entry,const char* target){
        constexpr UINT flags=D3DCOMPILE_ENABLE_STRICTNESS|D3DCOMPILE_IEEE_STRICTNESS|D3DCOMPILE_OPTIMIZATION_LEVEL3;
        std::string key=std::string(entry)+"/"+target+"/"+std::to_string(flags)+"\n"+source;
        for(auto& cached:engine->rig_code)if(cached.first==key)return cached.second;
        ComPtr<ID3DBlob> code,diagnostic;
        HRESULT result=D3DCompile(source,strlen(source),"rig.hlsl",nullptr,nullptr,entry,target,
            flags,0,&code,&diagnostic);
        if(FAILED(result)&&diagnostic)throw std::runtime_error(std::string((char*)diagnostic->GetBufferPointer(),diagnostic->GetBufferSize()));
        check(result,entry);
        if(engine->rig_code.size()>=21)engine->rig_code.erase(engine->rig_code.begin());
        engine->rig_code.emplace_back(std::move(key),code);return code;
    }
    void upload_view(const float* data,UINT count){
        alive();if(!data||count!=vertices*7||views.size()>=32)throw std::runtime_error("Invalid rig static vertex buffer");
        for(UINT i=0;i<count;i++)if(!std::isfinite(data[i]))throw std::runtime_error("Nonfinite rig static vertex");
        for(UINT i=0;i<vertices;i++){
            const float* p=data+i*7;
            if(p[0]<0||p[0]>1||p[1]<0||p[1]>1||p[5]<0||p[5]>1||p[6]<-1||p[6]>1||p[2]*p[2]+p[3]*p[3]+p[4]*p[4]<1e-12f)
                throw std::runtime_error("Invalid rig UV/normal/material");
        }
        D3D11_BUFFER_DESC d{};d.ByteWidth=count*sizeof(float);d.Usage=D3D11_USAGE_IMMUTABLE;d.BindFlags=D3D11_BIND_VERTEX_BUFFER;
        D3D11_SUBRESOURCE_DATA init{};init.pSysMem=data;ComPtr<ID3D11Buffer> buffer;
        check(engine->device->CreateBuffer(&d,&init,&buffer),"Create rig immutable vertices");views.push_back(buffer);
        std::vector<UINT> glints,fish;
        for(UINT t=0;t<indexCount;t+=3){
            float low=1e30f,high=-low,u0=low,v0=low,u1=high,v1=high;
            for(UINT j=0;j<3;j++){const float* p=data+indicesCPU[t+j]*7;low=std::min(low,p[6]);high=std::max(high,p[6]);u0=std::min(u0,p[0]);u1=std::max(u1,p[0]);v0=std::min(v0,p[1]);v1=std::max(v1,p[1]);}
            if(low>.600002f||high<.399998f)continue;
            glints.insert(glints.end(),indicesCPU.begin()+t,indicesCPU.begin()+t+3);
            if(v1>=.457998f&&v0<=.502002f&&((u1>=.797998f&&u0<=.832002f)||(u1>=.907998f&&u0<=.942002f)))fish.insert(fish.end(),indicesCPU.begin()+t,indicesCPU.begin()+t+3);
        }
        glintVertices.push_back(std::move(glints));fishGlintVertices.push_back(std::move(fish));
    }
    RigRect bounds(const std::vector<UINT>* selected=nullptr)const{
        double left=1e300,top=left,right=-left,bottom=-left;
        auto point=[&](UINT v){double x=depthPoints[v*3],y=depthPoints[v*3+1];left=std::min(left,x);right=std::max(right,x);top=std::min(top,y);bottom=std::max(bottom,y);};
        if(selected){for(UINT v:*selected)point(v);}else for(UINT v=0;v<vertices;v++)if(vertexPart[v]!=UINT(-1))point(v);
        if(left>right||top>bottom)return {};
        // Pixel indices use integer coordinates; projected coverage uses pixel centres.
        auto x=[&](double value){return int(std::clamp(value,0.,double(width)));};auto y=[&](double value){return int(std::clamp(value,0.,double(height)));};
        return {x(std::floor(left)-1),y(std::floor(top)-1),x(std::ceil(right)+1),y(std::ceil(bottom)+1)};
    }
    float seed_upper(const float* light,float glint,RigRect rect)const{
        if(rect.empty())return 0;
        double x=light[0],y=-double(light[1]);double dx=std::max({0.,double(rect.left)-x,x-double(rect.right-1)}),dy=std::max({0.,double(rect.top)-y,y-double(rect.bottom-1)});
        // D3D11 float normalisation/rsqrt errors are far below this conservative 0.1% inflation.
        float attenuation=float(std::min(1.,std::max(0.,double(light[2]))*1.3200001/(1+(dx*dx+dy*dy+116.*116.)/32000.)*1.001));
        attenuation=std::nextafter(attenuation,std::numeric_limits<float>::infinity());
        const float weights[]={.2126f,.7152f,.0722f};float maximum=0;
        for(UINT i=0;i<3;i++){
            float energy=std::nextafter(std::max(0.f,light[12+i]+glint),std::numeric_limits<float>::infinity());
            energy=float(std::ceil(double(std::min(1.f,energy))*255.)/255.);
            for(float factor:{attenuation,light[4],std::max(0.f,light[5])})energy=std::nextafter(energy*factor,std::numeric_limits<float>::infinity());
            maximum=std::nextafter(maximum+std::nextafter(energy*weights[i],std::numeric_limits<float>::infinity()),std::numeric_limits<float>::infinity());
        }
        return maximum;
    }
    Rig(Engine* owner,const char* source,UINT w,UINT h,Texture* texture,const float* static7,UINT vertexCount,
        const UINT* indices,UINT totalIndices,const UINT* ranges,UINT totalParts):engine(owner),width(w),height(h),vertices(vertexCount),indexCount(totalIndices),partCount(totalParts){
        if(!owner||!source||!texture||w<16||h<16||w>1024||h>1024||!vertices||vertices>250000||!indices||
           !indexCount||indexCount>1500000||indexCount%3||!ranges||!partCount||partCount>256)
            throw std::runtime_error("Invalid rig creation arguments");
        base=texture->srv;parts.assign(ranges,ranges+partCount*4);
        UINT end=0;
        for(UINT p=0;p<partCount;p++){
            UINT first=parts[p*4+2],count=parts[p*4+3];
            if(first!=end||count%3||first>indexCount||count>indexCount-first)throw std::runtime_error("Invalid rig index ranges");
            end=first+count;
        }
        if(end!=indexCount)throw std::runtime_error("Rig indices are not completely assigned");
        for(UINT i=0;i<indexCount;i++)if(indices[i]>=vertices)throw std::runtime_error("Rig triangle index out of bounds");
        indicesCPU.assign(indices,indices+indexCount);vertexPart.assign(vertices,UINT(-1));depthSource.resize(vertices*3);depthPoints.resize(vertices*3);depthData.resize(indexCount/3);
        poseCache.resize(vertices*6);poseWork.resize(vertices*6);partCache.resize(partCount*15);partWork.resize(partCount*15);
        for(UINT p=0;p<partCount;p++)for(UINT j=parts[p*4+2];j<parts[p*4+2]+parts[p*4+3];j++){
            UINT v=indices[j];if(vertexPart[v]!=UINT(-1)&&vertexPart[v]!=p)throw std::runtime_error("Rig vertex belongs to multiple parts");vertexPart[v]=p;
        }
        auto code=compile(source,"MeshVS","vs_5_0");
        check(engine->device->CreateVertexShader(code->GetBufferPointer(),code->GetBufferSize(),nullptr,&vs),"Create rig vertex shader");
        D3D11_INPUT_ELEMENT_DESC elements[]={
            {"TEXCOORD",0,DXGI_FORMAT_R32G32_FLOAT,0,0,D3D11_INPUT_PER_VERTEX_DATA,0},
            {"NORMAL",0,DXGI_FORMAT_R32G32B32_FLOAT,0,8,D3D11_INPUT_PER_VERTEX_DATA,0},
            {"ROUGHNESS",0,DXGI_FORMAT_R32_FLOAT,0,20,D3D11_INPUT_PER_VERTEX_DATA,0},
            {"EYE",0,DXGI_FORMAT_R32_FLOAT,0,24,D3D11_INPUT_PER_VERTEX_DATA,0},
            {"POSITION",0,DXGI_FORMAT_R32G32B32_FLOAT,1,0,D3D11_INPUT_PER_VERTEX_DATA,0},
            {"NORMAL",1,DXGI_FORMAT_R32G32B32_FLOAT,1,12,D3D11_INPUT_PER_VERTEX_DATA,0}};
        check(engine->device->CreateInputLayout(elements,6,code->GetBufferPointer(),code->GetBufferSize(),&layout),"Create rig input layout");
        code=compile(source,"MeshPS","ps_5_0");
        check(engine->device->CreatePixelShader(code->GetBufferPointer(),code->GetBufferSize(),nullptr,&ps),"Create rig pixel shader");
        code=compile(source,"WinnerPS","ps_5_0");
        check(engine->device->CreatePixelShader(code->GetBufferPointer(),code->GetBufferSize(),nullptr,&winnerPS),"Create rig winner shader");
        const char* entries[]={"OutlineMRT","Light","BlurH","BlurV","Composite","ColorOnly"};
        for(int i=0;i<6;i++){code=compile(source,entries[i],"cs_5_0");check(engine->device->CreateComputeShader(code->GetBufferPointer(),code->GetBufferSize(),nullptr,&compute[i]),entries[i]);}
        D3D11_BUFFER_DESC d{};d.ByteWidth=128;d.BindFlags=D3D11_BIND_CONSTANT_BUFFER;
        check(engine->device->CreateBuffer(&d,nullptr,&constants),"Create rig constants");
        d={};d.ByteWidth=vertices*6*sizeof(float);d.BindFlags=D3D11_BIND_VERTEX_BUFFER;d.Usage=D3D11_USAGE_DYNAMIC;d.CPUAccessFlags=D3D11_CPU_ACCESS_WRITE;
        check(engine->device->CreateBuffer(&d,nullptr,&dynamic),"Create rig dynamic vertices");
        d={};d.ByteWidth=indexCount*sizeof(UINT);d.BindFlags=D3D11_BIND_INDEX_BUFFER;d.Usage=D3D11_USAGE_IMMUTABLE;
        D3D11_SUBRESOURCE_DATA init{};init.pSysMem=indices;check(engine->device->CreateBuffer(&d,&init,&index),"Create rig indices");
        d={};d.ByteWidth=UINT(depthData.size()*sizeof(RigDepthPlane));d.Usage=D3D11_USAGE_DYNAMIC;d.BindFlags=D3D11_BIND_SHADER_RESOURCE;d.CPUAccessFlags=D3D11_CPU_ACCESS_WRITE;d.MiscFlags=D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;d.StructureByteStride=sizeof(RigDepthPlane);
        check(engine->device->CreateBuffer(&d,nullptr,&depthCoefficients),"Create canonical depth planes");D3D11_SHADER_RESOURCE_VIEW_DESC sd{};sd.Format=DXGI_FORMAT_UNKNOWN;sd.ViewDimension=D3D11_SRV_DIMENSION_BUFFER;sd.Buffer.NumElements=UINT(depthData.size());
        check(engine->device->CreateShaderResourceView(depthCoefficients.Get(),&sd,&depthPlanes),"Create depth plane SRV");
        upload_view(static7,vertices*7);
        D3D11_RASTERIZER_DESC rd{};rd.FillMode=D3D11_FILL_SOLID;rd.CullMode=D3D11_CULL_NONE;rd.DepthClipEnable=TRUE;
        check(engine->device->CreateRasterizerState(&rd,&raster),"Create rig rasterizer");
        D3D11_DEPTH_STENCIL_DESC ds{};ds.DepthEnable=TRUE;ds.DepthWriteMask=D3D11_DEPTH_WRITE_MASK_ALL;ds.DepthFunc=D3D11_COMPARISON_GREATER;
        check(engine->device->CreateDepthStencilState(&ds,&depthState),"Create rig depth state");
        ds.DepthEnable=FALSE;ds.DepthWriteMask=D3D11_DEPTH_WRITE_MASK_ZERO;ds.DepthFunc=D3D11_COMPARISON_ALWAYS;
        check(engine->device->CreateDepthStencilState(&ds,&colorDepthState),"Create rig color depth state");
        D3D11_TEXTURE2D_DESC td{};td.Width=w;td.Height=h;td.MipLevels=td.ArraySize=1;td.Format=DXGI_FORMAT_D32_FLOAT;td.SampleDesc.Count=1;td.BindFlags=D3D11_BIND_DEPTH_STENCIL;
        check(engine->device->CreateTexture2D(&td,nullptr,&depthImage),"Create rig depth buffer");
        check(engine->device->CreateDepthStencilView(depthImage.Get(),nullptr,&depth),"Create rig depth view");
        UINT support=0;check(engine->device->CheckFormatSupport(DXGI_FORMAT_R32_UINT,&support),"Check rig winner format");
        constexpr UINT required=D3D11_FORMAT_SUPPORT_TEXTURE2D|D3D11_FORMAT_SUPPORT_RENDER_TARGET|D3D11_FORMAT_SUPPORT_SHADER_LOAD;
        if((support&required)!=required)throw std::runtime_error("R32_UINT winner target unsupported");
        td.Format=DXGI_FORMAT_R32_UINT;td.BindFlags=D3D11_BIND_RENDER_TARGET|D3D11_BIND_SHADER_RESOURCE;
        check(engine->device->CreateTexture2D(&td,nullptr,&winnerImage),"Create rig winner image");
        check(engine->device->CreateRenderTargetView(winnerImage.Get(),nullptr,&winnerTarget),"Create rig winner RTV");
        check(engine->device->CreateShaderResourceView(winnerImage.Get(),nullptr,&winnerView),"Create rig winner SRV");
        for(int i=0;i<6;i++){maps[i].texture=rig_texture(engine,w,h);check(engine->device->CreateRenderTargetView(maps[i].texture->image.Get(),nullptr,&maps[i].rtv),"Create rig MRT");}
        raw=rig_texture(engine,w,h*6);material=rig_texture(engine,w,h*6);color=rig_texture(engine,w,h);
        seed=rig_texture(engine,w+12,h+12,true);horizontal=rig_texture(engine,w+12,h+12,true);glow=rig_texture(engine,w+12,h+12,true);
        params[0]=(float)w;params[1]=(float)h;
    }
    void prepare_raw(){
        if(rawReady)return;
        auto* context=engine->active_context();
        for(UINT i=0;i<6;i++)context->CopySubresourceRegion(raw->image.Get(),0,0,i*height,0,maps[i].texture->image.Get(),0,nullptr);
        raw->pending=false;rawReady=true;
    }
    void run(UINT pass,Texture* a,Texture* b,Texture* background,Texture* out,Texture* extra,UINT w,UINT h){
        auto* context=engine->active_context();
        ID3D11ShaderResourceView* srvs[]={a?a->srv.Get():nullptr,b?b->srv.Get():nullptr,background?background->srv.Get():nullptr,pass==1&&occluded?occlusion->srv.Get():nullptr};
        ID3D11UnorderedAccessView* uavs[]={out->uav.Get(),extra?extra->uav.Get():nullptr};
        context->UpdateSubresource(constants.Get(),0,nullptr,params,0,0);context->CSSetConstantBuffers(0,1,constants.GetAddressOf());
        context->CSSetShader(compute[pass].Get(),nullptr,0);context->CSSetShaderResources(0,4,srvs);context->CSSetUnorderedAccessViews(0,2,uavs,nullptr);
        if(pass==0){ID3D11ShaderResourceView* sources[6];for(UINT i=0;i<6;i++)sources[i]=maps[i].texture->srv.Get();context->CSSetShaderResources(6,6,sources);}
        context->Dispatch((w+7)/8,(h+7)/8,1);dispatches++;
        if(pass==5)colorOnlyDispatches++;else if(pass==1)lightSeedDispatches++;
        if(engine->injected)for(Texture* t:{out,extra})if(t){t->pending=false;texture_touch(t);t->validX=t->validY=0;t->validW=t->width;t->validH=t->height;
            t->finiteKnown=t->bytes==16;for(UINT i=16;i<32;i++)if(!std::isfinite(params[i])||std::abs(params[i])>1e6f)t->finiteKnown=false;t->nonnegativeKnown=t->finiteKnown;}
        ID3D11ShaderResourceView* empty[4]={};ID3D11UnorderedAccessView* none[2]={};
        context->CSSetShaderResources(0,4,empty);context->CSSetUnorderedAccessViews(0,2,none,nullptr);
        if(pass==0){ID3D11ShaderResourceView* clear[6]={};context->CSSetShaderResources(6,6,clear);}
        out->pending=false;if(extra)extra->pending=false;
    }
    int render(UINT view,const float* a,UINT na,const float* b,UINT nb,float u,const float* coeffA,UINT ca,const float* coeffB,UINT cb,const float* post,UINT postN,const float* light){
        alive();
        prepareCalls++;
        UINT coefficientStride=ca/partCount;
        UINT poseStride=na/vertices;
        if(view>=views.size()||!a||!b||(poseStride!=3&&poseStride!=6)||na!=vertices*poseStride||nb!=na||!coeffA||!coeffB||(coefficientStride!=19&&coefficientStride!=21)||ca!=partCount*coefficientStride||cb!=ca||!light||!std::isfinite(u)||u<0||u>1)
            throw std::runtime_error("Invalid rig pose arguments");
        if(postN&&(!post||postN!=partCount*6))throw std::runtime_error("Invalid rig post transform size");
        for(UINT i=0;i<postN;i++)if(!std::isfinite(post[i]))throw std::runtime_error("Nonfinite rig post transform");
        for(UINT i=0;i<ca;i++)if(!std::isfinite(coeffA[i])||!std::isfinite(coeffB[i]))throw std::runtime_error("Nonfinite rig coefficients");
        for(UINT i=0;i<16;i++)if(!std::isfinite(light[i]))throw std::runtime_error("Nonfinite rig lighting");
        if(light[6]<0||light[6]>4||light[4]<0)throw std::runtime_error("Invalid rig outline/emission");
        D3D11_MAPPED_SUBRESOURCE mapped{};auto* context=engine->active_context();
        float low=std::numeric_limits<float>::infinity(),high=-low;
        bool valid=true,depthChanged=!depthReady;
        for(UINT v=0;v<vertices;v++)for(UINT c=0;c<6;c++){
            float value=c<poseStride?a[v*poseStride+c]+(b[v*poseStride+c]-a[v*poseStride+c])*u:0;
            if(!std::isfinite(value)){valid=false;value=0;}
            poseWork[v*6+c]=value;if(c<3){if(depthSource[v*3+c]!=value)depthChanged=true;depthSource[v*3+c]=value;}if(c==2&&vertexPart[v]!=UINT(-1)){low=std::min(low,value);high=std::max(high,value);}
        }
        if(!valid)throw std::runtime_error("Nonfinite rig position");
        const float identity[]={1,0,0,0,1,0};
        for(UINT p=0;p<partCount;p++){
            for(UINT j=0;j<9;j++){UINT k=p*coefficientStride+(coefficientStride==21?8:6)+j;partWork[p*15+j]=coeffA[k]+(coeffB[k]-coeffA[k])*u;if(!std::isfinite(partWork[p*15+j]))throw std::runtime_error("Nonfinite rig normal transform");}
            memcpy(partWork.data()+p*15+9,postN?post+p*6:identity,6*sizeof(float));
        }
        float globals[]={float(style),highlightGain,float(poseStride),light[6],light[12],light[13],light[14],light[15]>.5f?1.f:0.f};
        bool poseChanged=!dynamicReady||memcmp(poseCache.data(),poseWork.data(),poseWork.size()*sizeof(float))!=0;
        bool materialChanged=!materialReady||poseChanged||materialView!=view||memcmp(materialGlobals,globals,sizeof(globals))!=0||memcmp(partCache.data(),partWork.data(),partWork.size()*sizeof(float))!=0;
        if(!materialChanged){
            materialReuse++;
            if(frameReady&&frameMaskVersion==maskVersion&&memcmp(frameLight,light,sizeof(frameLight))==0){check(engine->device->GetDeviceRemovedReason(),"Rig cached device status");fullReuse++;return 2;}
        }
        if(poseChanged){
            check(context->Map(dynamic.Get(),0,D3D11_MAP_WRITE_DISCARD,0,&mapped),"Map rig vertices");memcpy(mapped.pData,poseWork.data(),poseWork.size()*sizeof(float));context->Unmap(dynamic.Get(),0);
            poseCache=poseWork;dynamicReady=true;dynamicUploads++;
        }
        if(depthPost.size()!=postN||postN&&!std::equal(depthPost.begin(),depthPost.end(),post))depthChanged=true;
        if(depthChanged){
            if(postN)depthPost.assign(post,post+postN);else depthPost.clear();float inverse=1.f/std::max(1e-6f,high-low);
            const float identity[]={1,0,0,0,1,0};
            for(UINT v=0;v<vertices;v++){
                const float* q=depthSource.data()+v*3;const float* fix=postN&&vertexPart[v]!=UINT(-1)?post+vertexPart[v]*6:identity;
                depthPoints[v*3]=std::nearbyint((fix[0]*q[0]+fix[1]*q[1]+fix[2])*256.f)/256.f;
                depthPoints[v*3+1]=std::nearbyint((fix[3]*q[0]+fix[4]*q[1]+fix[5])*256.f)/256.f;depthPoints[v*3+2]=rig_depth_normal(q[2],low,inverse);
            }
            for(UINT t=0;t<indexCount/3;t++)depthData[t]=rig_depth_plane(depthPoints.data()+indicesCPU[t*3]*3,depthPoints.data()+indicesCPU[t*3+1]*3,depthPoints.data()+indicesCPU[t*3+2]*3);
            check(context->Map(depthCoefficients.Get(),0,D3D11_MAP_WRITE_DISCARD,0,&mapped),"Map depth planes");memcpy(mapped.pData,depthData.data(),depthData.size()*sizeof(RigDepthPlane));context->Unmap(depthCoefficients.Get(),0);depthReady=true;depthUploads++;
        }else depthHits++;
        params[0]=(float)width;params[1]=(float)height;params[2]=low;params[3]=1/std::max(1e-6f,high-low);
        memcpy(params+16,light,16*sizeof(float));
        if(materialChanged){
        rawReady=false;
        const float transparent[]={0,0,0,0},normal[]={128/255.f,128/255.f,1,1},opaque[]={0,0,0,1};
        for(int i=0;i<6;i++)context->ClearRenderTargetView(maps[i].rtv.Get(),i==2?normal:(i==3||i==4?opaque:transparent));
        ID3D11ShaderResourceView* noWinner=nullptr;context->PSSetShaderResources(5,1,&noWinner);
        context->ClearRenderTargetView(winnerTarget.Get(),transparent);
        context->ClearDepthStencilView(depth.Get(),D3D11_CLEAR_DEPTH,0,0);
        ID3D11RenderTargetView* rt[6];for(int i=0;i<6;i++)rt[i]=maps[i].rtv.Get();
        context->OMSetRenderTargets(0,nullptr,nullptr);
        context->OMSetBlendState(nullptr,nullptr,0xffffffff);context->RSSetState(raster.Get());
        D3D11_VIEWPORT viewport{0,0,(float)width,(float)height,0,1};context->RSSetViewports(1,&viewport);
        ID3D11Buffer* buffers[]={views[view].Get(),dynamic.Get()};UINT strides[]={28,24},offsets[]={0,0};
        context->IASetVertexBuffers(0,2,buffers,strides,offsets);context->IASetIndexBuffer(index.Get(),DXGI_FORMAT_R32_UINT,0);
        context->IASetInputLayout(layout.Get());context->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        context->VSSetShader(vs.Get(),nullptr,0);
        context->VSSetConstantBuffers(0,1,constants.GetAddressOf());context->PSSetConstantBuffers(0,1,constants.GetAddressOf());
        context->PSSetShaderResources(0,1,base.GetAddressOf());context->PSSetShaderResources(4,1,depthPlanes.GetAddressOf());
        if(style==3&&!behind)behind=rig_texture(engine,width,height);
        auto drawPhase=[&](UINT phase,bool picking){
        float batchParams[32];UINT batchFirst=0,batchCount=0;
        auto flushBatch=[&](){
            if(!batchCount)return;
            // PrimitiveID restarts at each draw; retain the first global depth-plane index.
            batchParams[23]=float(batchFirst/3);
            context->UpdateSubresource(constants.Get(),0,nullptr,batchParams,0,0);
            context->DrawIndexed(batchCount,batchFirst,0);draws++;if(picking)winnerDraws++;else colorDraws++;batchCount=0;
        };
        for(UINT p=0;p<partCount;p++){
            if(!parts[p*4+3])continue;
            params[16]=1;params[17]=params[18]=params[20]=params[22]=0;params[21]=1;
            memcpy(params+16,partWork.data()+p*15+9,3*sizeof(float));memcpy(params+20,partWork.data()+p*15+12,3*sizeof(float));
            for(UINT row=0;row<3;row++)for(UINT col=0;col<3;col++){
                params[4+row*4+col]=partWork[p*15+row*3+col];
            }
            params[7]=(float)style;params[11]=(float)phase;params[15]=poseStride==6?1.f:0.f;params[19]=highlightGain;params[23]=float(parts[p*4+2]/3);
            UINT first=parts[p*4+2],count=parts[p*4+3];
            // Only the primitive base differs between compatible neighbouring parts.
            bool same=batchCount&&first==batchFirst+batchCount&&memcmp(params+4,batchParams+4,19*sizeof(float))==0;
            if(!same){flushBatch();batchFirst=first;memcpy(batchParams,params,sizeof(params));}
            batchCount+=count;
        }
        flushBatch();
        };
        for(UINT phase=0;phase<(style==3?2u:1u);phase++){
            if(phase){
                // Preserve the fully shaded body beneath front-facing translucent fins.
                context->CopyResource(behind->image.Get(),maps[1].texture->image.Get());
                context->PSSetShaderResources(1,1,behind->srv.GetAddressOf());
            }
            context->PSSetShaderResources(5,1,&noWinner);
            context->OMSetRenderTargets(1,winnerTarget.GetAddressOf(),depth.Get());context->OMSetDepthStencilState(depthState.Get(),0);
            context->PSSetShader(winnerPS.Get(),nullptr,0);drawPhase(phase,true);
            context->OMSetRenderTargets(0,nullptr,nullptr);
            context->PSSetShaderResources(5,1,winnerView.GetAddressOf());
            context->OMSetRenderTargets(6,rt,nullptr);context->OMSetDepthStencilState(colorDepthState.Get(),0);
            context->PSSetShader(ps.Get(),nullptr,0);drawPhase(phase,false);
            context->OMSetRenderTargets(0,nullptr,nullptr);context->PSSetShaderResources(5,1,&noWinner);
        }
        ID3D11ShaderResourceView* empty[2]={};context->PSSetShaderResources(0,2,empty);context->PSSetShaderResources(4,1,empty);context->OMSetRenderTargets(0,nullptr,nullptr);
        context->VSSetShader(nullptr,nullptr,0);context->PSSetShader(nullptr,nullptr,0);
        memcpy(params+16,light,16*sizeof(float));
        // Keep the six MRT outputs; pack their raw atlas only for an explicit public read.
        run(0,nullptr,nullptr,nullptr,material.get(),nullptr,width,height*6);
        }
        memcpy(params+16,light,16*sizeof(float));
        RigRect body=materialChanged?bounds():cachedBody;colorRect=body;
        if(!body.empty()){int radius=int(std::ceil(light[6]));colorRect={std::max(0,body.left-radius),std::max(0,body.top-radius),std::min(int(width),body.right+radius),std::min(int(height),body.bottom+radius)};}
        float maxGlint=style==1||style==2?31/255.f:style==3?float(std::ceil(255.*.12*highlightGain))/255.f:0;
        RigRect glints=materialChanged?(style?bounds(style==3?&fishGlintVertices[view]:&glintVertices[view]):RigRect{}):cachedGlints;
        float uniformUpper=seed_upper(light,0,body),glintUpper=maxGlint>0?seed_upper(light,maxGlint,glints):0;seedUpper=std::max(uniformUpper,glintUpper);
        bloom=light[11]>.5f&&light[5]>.5f&&light[15]>.5f&&!fullyOccluded&&seedUpper>.12f;
        glowRect={};
        if(bloom){RigRect seedBounds;if(uniformUpper>.12f)seedBounds=body;if(glintUpper>.12f)seedBounds=rig_union(seedBounds,glints);glowRect={seedBounds.left,seedBounds.top,std::min(int(width+12),seedBounds.right+12),std::min(int(height+12),seedBounds.bottom+12)};}else bloomBoundSkips++;
        // Light uses c1.x only as a seed-enable flag; color lighting never reads it.
        params[4]=bloom?1.f:0.f;
        if(bloom)run(1,material.get(),nullptr,nullptr,color.get(),seed.get(),width+12,height+12);
        else run(5,material.get(),nullptr,nullptr,color.get(),nullptr,width,height);
        if(bloom){run(2,nullptr,seed.get(),nullptr,horizontal.get(),nullptr,width+12,height+12);run(3,nullptr,horizontal.get(),nullptr,glow.get(),nullptr,width+12,height+12);stage(engine,glow.get());}
        stage(engine,color.get());if(!engine->canvasMode){context->Flush();engine->suppressibleFlushes++;}else engine->skippedFlushes++;if(engine->injected)canvasRevision=++engine->resourceSerial;
        check(engine->device->GetDeviceRemovedReason(),"Rig device status");
        if(materialChanged){partCache=partWork;memcpy(materialGlobals,globals,sizeof(globals));materialView=view;cachedBody=body;cachedGlints=glints;materialReady=true;}
        memcpy(frameLight,light,sizeof(frameLight));frameMaskVersion=maskVersion;frameReady=true;return 1;
    }
};
static void detach_rigs(Engine* e){for(void* p:e->rigs)((Rig*)p)->engine=nullptr;e->rigs.clear();}
EXPORT void* gpu_rig_create(Engine* e,const char* shader,UINT w,UINT h,Texture* base,const float* static7,UINT vertices,const UINT* indices,UINT indexCount,const UINT* parts,UINT partCount){
    try{auto rig=std::make_unique<Rig>(e,shader,w,h,base,static7,vertices,indices,indexCount,parts,partCount);e->rigs.push_back(rig.get());return rig.release();}
    catch(const std::exception& ex){error=ex.what();return nullptr;}
}
EXPORT int gpu_rig_add_view(Rig* r,const float* static7,UINT count){try{if(!r)throw std::runtime_error("Missing rig");r->upload_view(static7,count);return (int)r->views.size()-1;}catch(const std::exception& ex){error=ex.what();return -1;}}
EXPORT int gpu_rig_style(Rig* r,UINT style){try{if(!r||style>3)throw std::runtime_error("Invalid rig style");r->alive();r->style=style;return 1;}catch(const std::exception& ex){error=ex.what();return 0;}}
EXPORT int gpu_rig_gain(Rig* r,float gain){try{if(!r||!std::isfinite(gain)||gain<0||gain>1)throw std::runtime_error("Invalid rig eye gain");r->alive();r->highlightGain=gain;return 1;}catch(const std::exception& ex){error=ex.what();return 0;}}
EXPORT int gpu_rig_occlusion(Rig* r,const unsigned char* mask,UINT length){
    try{if(!r)throw std::runtime_error("Missing rig");r->alive();if(!mask&&!length){r->occluded=false;r->fullyOccluded=false;r->maskVersion++;return 1;}
        if(!mask||size_t(length)!=size_t(r->width)*r->height)throw std::runtime_error("Invalid rig occlusion mask size");
        if(!r->occlusion)r->occlusion=rig_mask(r->engine,r->width,r->height);
        if(!gpu_write(r->engine,r->occlusion.get(),mask,length))return 0;r->occluded=true;r->fullyOccluded=std::all_of(mask,mask+length,[](unsigned char value){return value==255;});r->maskVersion++;return 1;
    }catch(const std::exception& ex){error=ex.what();return 0;}
}
EXPORT void gpu_rig_free(Rig* r){if(!r)return;if(r->engine){auto& v=r->engine->rigs;v.erase(std::remove(v.begin(),v.end(),r),v.end());}delete r;}
EXPORT int gpu_rig_render(Rig* r,UINT view,const float* a,UINT na,const float* b,UINT nb,float u,const float* ca,UINT nca,const float* cb,UINT ncb,const float* post,UINT postN,const float* light){
    try{if(!r)throw std::runtime_error("Missing rig");return r->render(view,a,na,b,nb,u,ca,nca,cb,ncb,post,postN,light);}catch(const std::exception& ex){if(r)r->invalidate();error=ex.what();return 0;}
}
EXPORT int gpu_rig_read(Rig* r,UINT target,void* output,UINT length){
    try{if(!r||target>3||(target==3&&!r->bloom))throw std::runtime_error("Invalid rig read target");r->alive();Texture* p=target==0?r->color.get():target==1?r->material.get():target==2?r->raw.get():r->glow.get();if(target==2){if(!output||length!=p->width*p->height*p->bytes)throw std::runtime_error("Readback byte count mismatch");r->prepare_raw();}int result=gpu_read(r->engine,p,output,length);if(!result)r->invalidate();return result;}
    catch(const std::exception& ex){if(r)r->invalidate();error=ex.what();return 0;}
}
EXPORT int gpu_rig_bounds(Rig* r,UINT target,int* rectangle,UINT count){
    try{if(!r||!rectangle||count!=4||(target!=0&&target!=3))throw std::runtime_error("Invalid rig bounds target");r->alive();RigRect q=target==0?r->colorRect:r->glowRect;rectangle[0]=q.left;rectangle[1]=q.top;rectangle[2]=std::max(0,q.right-q.left);rectangle[3]=std::max(0,q.bottom-q.top);return 1;}
    catch(const std::exception& ex){error=ex.what();return 0;}
}
EXPORT int gpu_rig_read_region(Rig* r,UINT target,UINT x,UINT y,UINT width,UINT height,void* output,UINT length){
    try{
        if(!r||(target!=0&&target!=3)||(target==3&&!r->bloom)||!output||!width||!height)throw std::runtime_error("Invalid rig region target");r->alive();Texture* t=target==0?r->color.get():r->glow.get();
        if(x>t->width||y>t->height||width>t->width-x||height>t->height-y||size_t(length)!=size_t(width)*height*t->bytes)throw std::runtime_error("Invalid rig read region");
        if(!t->pending)stage(r->engine,t,true);D3D11_MAPPED_SUBRESOURCE mapped{};auto* context=r->engine->active_context();HRESULT status=context->Map(t->staging.Get(),0,D3D11_MAP_READ,D3D11_MAP_FLAG_DO_NOT_WAIT,&mapped);
        if(status==DXGI_ERROR_WAS_STILL_DRAWING){context->Flush();ULONGLONG deadline=GetTickCount64()+2000;do{if(GetTickCount64()>=deadline)throw std::runtime_error("GPU rig region timed out");YieldProcessor();status=context->Map(t->staging.Get(),0,D3D11_MAP_READ,D3D11_MAP_FLAG_DO_NOT_WAIT,&mapped);}while(status==DXGI_ERROR_WAS_STILL_DRAWING);}
        check(status,"Map rig region");size_t pitch=size_t(width)*t->bytes;for(UINT row=0;row<height;row++)memcpy((char*)output+row*pitch,(char*)mapped.pData+size_t(row+y)*mapped.RowPitch+size_t(x)*t->bytes,pitch);
        context->Unmap(t->staging.Get(),0);t->pending=false;return 1;
    }catch(const std::exception& ex){if(r)r->invalidate();error=ex.what();return 0;}
}
EXPORT int gpu_rig_composite(Rig* r,const void* background,UINT w,UINT h,int glowX,int glowY,void* output,UINT length){
    try{
        if(!r||!background||!output||!w||!h||w>r->width+12||h>r->height+12||length!=w*h*4||glowX<0||glowY<0)
            throw std::runtime_error("Invalid rig composite patch");
        r->alive();
        if(!r->scene||r->scene->width!=w||r->scene->height!=h){r->scene=rig_texture(r->engine,w,h);r->sceneOut=rig_texture(r->engine,w,h);}
        if(!gpu_write(r->engine,r->scene.get(),background,length))return 0;
        r->params[4]=(float)w;r->params[5]=(float)h;r->params[6]=(float)glowX;r->params[7]=(float)glowY;
        r->run(4,r->color.get(),r->glow.get(),r->scene.get(),r->sceneOut.get(),nullptr,w,h);
        return gpu_read(r->engine,r->sceneOut.get(),output,length);
    }catch(const std::exception& ex){error=ex.what();return 0;}
}
EXPORT UINT gpu_rig_stats(Rig* r,UINT field){
    if(!r)return 0;if(field==0)return r->draws;if(field==1)return r->dispatches;if(field==2)return (UINT)r->views.size();
    if(field==3)return r->bloom?1:0;
    if(field==4)return (UINT)(r->views.size()*r->vertices*28+r->vertices*24+r->indexCount*4+(r->indexCount/3)*sizeof(RigDepthPlane)+size_t(r->width)*r->height*(6*4+6*4*2+4+4+4+(r->behind?4:0)+(r->occlusion?1:0))+size_t(r->width+12)*(r->height+12)*16*3);
    if(field==5){size_t bytes=0;for(auto* t:{r->raw.get(),r->material.get(),r->color.get(),r->seed.get(),r->horizontal.get(),r->glow.get(),r->scene.get(),r->sceneOut.get()})if(t&&t->staging)bytes+=size_t(t->width)*t->height*t->bytes;return (UINT)bytes;}
    if(field==6)return r->engine?(UINT)r->engine->rig_code.size():0;
    if(field==7){size_t bytes=0;if(r->engine)for(auto& c:r->engine->rig_code)bytes+=c.first.size()+c.second->GetBufferSize();return (UINT)bytes;}
    if(field==8)return r->depthUploads;if(field==9)return r->depthHits;
    if(field==10)return r->bloomBoundSkips;if(field==11)return UINT(std::max(0.f,r->seedUpper)*1000000.f);
    if(field==12)return r->fullReuse;if(field==13)return r->materialReuse;if(field==14)return r->dynamicUploads;if(field==15)return r->prepareCalls;
    if(field==16)return UINT((r->poseCache.size()+r->poseWork.size()+r->partCache.size()+r->partWork.size())*sizeof(float)+sizeof(r->materialGlobals)+sizeof(r->frameLight));
    if(field==17)return r->seedUpper>.12f?1u:0u;
    if(field==18)return r->width*r->height*4;if(field==19)return r->winnerDraws;if(field==20)return r->colorDraws;
    if(field==21)return r->colorOnlyDispatches;if(field==22)return r->lightSeedDispatches;
    return 0;
}
EXPORT int cpu_rig_reconstruct(const float* bind,UINT sourceN,const UINT* parts,UINT partN,const float* coeff,UINT coeffN,
                              const int* offsets,const int16_t* residual,UINT residualN,const UINT* mapping,UINT vertexN,float* out,UINT outN){
    try{
        UINT stride=partN?coeffN/partN:0;
        if(!bind||!sourceN||sourceN>250000||!parts||!partN||partN>256||!coeff||(stride!=19&&stride!=21)||coeffN!=partN*stride||(stride==19&&!offsets)||!mapping||!out||outN!=vertexN*3||
           !vertexN||vertexN>250000||(residualN&&!residual))throw std::runtime_error("Invalid rig reconstruction buffers");
        for(UINT i=0;i<coeffN;i++)if(!std::isfinite(coeff[i]))throw std::runtime_error("Nonfinite rig coefficient");
        std::vector<float> projected(sourceN*3);std::vector<unsigned char> assigned(sourceN,0);
        for(UINT p=0;p<partN;p++){
            UINT start=parts[p*4],count=parts[p*4+1];int offset=stride==19?offsets[p]:-1;const float* c=coeff+p*stride;
            if(start>sourceN||count>sourceN-start||offset < -1||(offset>=0&&(UINT(offset)>residualN||size_t(count)*2>residualN-UINT(offset))))
                throw std::runtime_error("Invalid rig source/residual range");
            for(UINT i=0;i<count;i++){
                UINT n=start+i;if(assigned[n]++)throw std::runtime_error("Overlapping rig source parts");
                const float* b=bind+n*3;for(UINT j=0;j<3;j++)if(!std::isfinite(b[j]))throw std::runtime_error("Nonfinite rig bind vertex");
                if(stride==21){
                    projected[n*3]=c[0]*b[0]+c[1]*b[1]+c[2]*b[2]+c[3];
                    projected[n*3+1]=c[4]*b[0]+c[5]*b[1]+c[6]*b[2]+c[7];
                    projected[n*3+2]=c[17]*b[0]+c[18]*b[1]+c[19]*b[2]+c[20];
                }else{
                    projected[n*3]=c[0]*b[0]+c[1]*b[1]+c[2]+(offset<0?0:residual[offset+i*2]/64.f);
                    projected[n*3+1]=c[3]*b[0]+c[4]*b[1]+c[5]+(offset<0?0:residual[offset+i*2+1]/64.f);
                    projected[n*3+2]=c[15]*b[0]+c[16]*b[1]+c[17]*b[2]+c[18];
                }
                if(!std::isfinite(projected[n*3])||!std::isfinite(projected[n*3+1])||!std::isfinite(projected[n*3+2]))
                    throw std::runtime_error("Nonfinite reconstructed rig vertex");
            }
        }
        for(UINT i=0;i<sourceN;i++)if(!assigned[i])throw std::runtime_error("Unassigned rig source vertex");
        for(UINT i=0;i<vertexN;i++){
            UINT n=mapping[i];if(n>=sourceN)throw std::runtime_error("Rig source vertex index out of bounds");
            memcpy(out+i*3,projected.data()+n*3,3*sizeof(float));
        }
        return 1;
    }catch(const std::exception& ex){error=ex.what();return 0;}
}

struct RigBloomTables {
            float linear[256];unsigned char display[4096];
            RigBloomTables(){
                for(int i=0;i<256;i++){float x=i/255.f;linear[i]=x<=.04045f?x/12.92f:powf((x+.055f)/1.055f,2.4f);}
                for(int i=0;i<4096;i++){float x=i/4095.f;float s=x<=.0031308f?x*12.92f:1.055f*powf(x,1/2.4f)-.055f;
                    display[i]=(unsigned char)std::min(255.f,std::max(0.f,floorf(s*255+.5f)));}
            }
};
static const RigBloomTables& rig_bloom_tables(){static const RigBloomTables tables;return tables;}
// Same quantized linear Bloom merge as Composite; GPU light and blur remain authoritative.
EXPORT int cpu_bloom(const unsigned char* background,unsigned char* output,UINT width,UINT height,
                     const float* glow,UINT glowWidth,UINT glowHeight,int offsetX,int offsetY,UINT scale){
    try{
        if(!background||!output||!glow||!width||!height||width>4096||height>4096||!glowWidth||!glowHeight||
           glowWidth>4096||glowHeight>4096||!scale||scale>32||offsetX < -1000000||offsetX>1000000||offsetY < -1000000||offsetY>1000000)
            throw std::runtime_error("Invalid Bloom merge buffers");
        const auto& tables=rig_bloom_tables();
        for(UINT y=0;y<height;y++){
            int gy=(int(y)+offsetY)/int(scale);
            for(UINT x=0;x<width;x++){
                UINT i=(y*width+x)*4;int gx=(int(x)+offsetX)/int(scale);
                if(gx<0||gy<0||gx>=int(glowWidth)||gy>=int(glowHeight)){memcpy(output+i,background+i,4);continue;}
                const float* energy=glow+(size_t(gy)*glowWidth+gx)*4;
                for(UINT c=0;c<3;c++){
                    float e=energy[c];if(!std::isfinite(e)||e<0)throw std::runtime_error("Invalid Bloom energy");
                    if(e==0){output[i+c]=background[i+c];continue;}
                    float value=tables.linear[background[i+c]]+.65f*e;
                    int index=(int)floorf(std::min(1.f,std::max(0.f,value))*4095+.5f);
                    output[i+c]=std::max(background[i+c],tables.display[index]);
                }
                output[i+3]=background[i+3];
            }
        }
        return 1;
    }catch(const std::exception& ex){error=ex.what();return 0;}
}
// One pass preserves Pillow source-over rounding, Bloom and the optional waterline L-mask.
EXPORT int cpu_rig_paint(const unsigned char* background,unsigned char* output,UINT width,UINT height,
                        const unsigned char* sprite,UINT spriteWidth,UINT spriteHeight,int spriteX,int spriteY,
                        const float* glow,UINT glowWidth,UINT glowHeight,int glowX,int glowY,UINT scale,int waterY,UINT waterOpacity){
    try{
        if(!background||!output||!width||!height||width>4096||height>4096||!sprite||!spriteWidth||!spriteHeight||spriteWidth>1024||spriteHeight>1024||
           !scale||scale>3||waterOpacity>255||(glow&&(!glowWidth||!glowHeight||glowWidth>1036||glowHeight>1036))||
           spriteX < -1000000||spriteX>1000000||spriteY < -1000000||spriteY>1000000||glowX < -1000000||glowX>1000000||glowY < -1000000||glowY>1000000)
            throw std::runtime_error("Invalid rig paint buffers");
        const auto& tables=rig_bloom_tables();
        auto div255=[](unsigned value){return ((value>>8)+value)>>8;};
        for(UINT y=0;y<height;y++)for(UINT x=0;x<width;x++){
            size_t k=(size_t(y)*width+x)*4;const unsigned char* old=background+k;unsigned char result[4];memcpy(result,old,4);
            int sx=int(x)-spriteX,sy=int(y)-spriteY;
            if(sx>=0&&sy>=0&&sx<int(spriteWidth*scale)&&sy<int(spriteHeight*scale)){
                const unsigned char* source=sprite+(size_t(sy/scale)*spriteWidth+sx/scale)*4;unsigned sa=source[3];
                if(sa==255)memcpy(result,source,4);
                else if(sa){
                    unsigned blend=old[3]*(255-sa),alpha=sa*255+blend;
                    unsigned coefficient=sa*255*255*128/alpha,other=255*128-coefficient;
                    for(UINT c=0;c<3;c++)result[c]=(unsigned char)(div255(source[c]*coefficient+old[c]*other+(128<<7))>>7);
                    result[3]=(unsigned char)div255(alpha+128);
                }
            }
            int gx=int(x)-glowX,gy=int(y)-glowY;
            if(glow&&gx>=0&&gy>=0&&gx<int(glowWidth*scale)&&gy<int(glowHeight*scale)){
                const float* energy=glow+(size_t(gy/scale)*glowWidth+gx/scale)*4;
                for(UINT c=0;c<3;c++){
                    float e=energy[c];if(!std::isfinite(e)||e<0)throw std::runtime_error("Invalid rig paint energy");if(e==0)continue;
                    float value=tables.linear[result[c]]+.65f*e;int index=int(floorf(std::clamp(value,0.f,1.f)*4095+.5f));result[c]=std::max(result[c],tables.display[index]);
                }
            }
            unsigned mask=int(y)>=waterY?waterOpacity:255;
            if(mask==255)memcpy(output+k,result,4);
            else for(UINT c=0;c<4;c++)output[k+c]=(unsigned char)div255(old[c]*(255-mask)+result[c]*mask+128);
        }
        return 1;
    }catch(const std::exception& ex){error=ex.what();return 0;}
}

// Device-free fallback sharing the NPC shader's 24.8 grid and integer top-left coverage.
EXPORT int cpu_rig_materials_ex(UINT width,UINT height,const unsigned char* base,UINT baseW,UINT baseH,
    const float* attributes,UINT vertexN,const UINT* indices,UINT indexN,const UINT* parts,UINT partN,
    const float* poseA,const float* poseB,float fraction,const float* coeffA,const float* coeffB,UINT coeffN,
    const float* post,UINT postN,UINT outline,UINT poseStride,UINT style,float highlightGain,unsigned char* out,UINT outN){
    try{
        UINT stride=partN?coeffN/partN:0;
        if(!width||!height||width>1024||height>1024||!base||!baseW||!baseH||baseW>4096||baseH>4096||
           !attributes||!vertexN||vertexN>250000||!indices||!indexN||indexN>1500000||indexN%3||!parts||!partN||partN>256||
           !poseA||!poseB||!std::isfinite(fraction)||fraction<0||fraction>1||!coeffA||!coeffB||
           (stride!=19&&stride!=21)||coeffN!=partN*stride||(postN&&(!post||postN!=partN*6))||outline>4||!out||
           size_t(outN)!=size_t(width)*height*24||(poseStride!=3&&poseStride!=6)||style>3||!std::isfinite(highlightGain)||highlightGain<0||highlightGain>1)throw std::runtime_error("Invalid CPU rig material buffers");
        for(UINT i=0;i<coeffN;i++)if(!std::isfinite(coeffA[i])||!std::isfinite(coeffB[i]))throw std::runtime_error("Nonfinite CPU rig coefficient");
        for(UINT i=0;i<postN;i++)if(!std::isfinite(post[i]))throw std::runtime_error("Nonfinite CPU rig correction");
        std::vector<float> points(vertexN*3),normals(vertexN*3);std::vector<int> owners(vertexN,-1);
        UINT end=0;
        for(UINT p=0;p<partN;p++){
            UINT first=parts[p*4+2],count=parts[p*4+3];
            if(first!=end||count%3||first>indexN||count>indexN-first)throw std::runtime_error("Invalid CPU rig part range");
            end=first+count;
            const float identity[]={1,0,0,0,1,0};const float* fix=postN?post+p*6:identity;
            float matrix[9];for(UINT j=0;j<9;j++){UINT k=p*stride+(stride==21?8:6)+j;matrix[j]=coeffA[k]+(coeffB[k]-coeffA[k])*fraction;}
            for(UINT i=first;i<end;i++){
                UINT v=indices[i];if(v>=vertexN)throw std::runtime_error("CPU rig vertex index out of bounds");
                if(owners[v]==int(p))continue;if(owners[v]>=0)throw std::runtime_error("CPU rig vertex belongs to multiple parts");owners[v]=int(p);
                const float* a=attributes+v*7;float xyz[3];
                for(UINT j=0;j<7;j++)if(!std::isfinite(a[j]))throw std::runtime_error("Nonfinite CPU rig attribute");
                if(a[0]<0||a[0]>1||a[1]<0||a[1]>1||a[5]<0||a[5]>1||a[6]<-1||a[6]>1)throw std::runtime_error("Invalid CPU rig attribute");
                for(UINT j=0;j<3;j++){xyz[j]=poseA[v*poseStride+j]+(poseB[v*poseStride+j]-poseA[v*poseStride+j])*fraction;if(!std::isfinite(xyz[j]))throw std::runtime_error("Nonfinite CPU rig pose");}
                points[v*3]=fix[0]*xyz[0]+fix[1]*xyz[1]+fix[2];points[v*3+1]=fix[3]*xyz[0]+fix[4]*xyz[1]+fix[5];points[v*3+2]=xyz[2];
                // Match MeshVS's explicit 24.8 pixel grid before the driver's viewport transform.
                points[v*3]=std::nearbyint(points[v*3]*256.f)/256.f;
                points[v*3+1]=std::nearbyint(points[v*3+1]*256.f)/256.f;
                float n[3];for(UINT j=0;j<3;j++)n[j]=matrix[j*3]*a[2]+matrix[j*3+1]*a[3]+matrix[j*3+2]*a[4];
                if(poseStride==6)for(UINT j=0;j<3;j++)n[j]=poseA[v*6+3+j]+(poseB[v*6+3+j]-poseA[v*6+3+j])*fraction;
                normals[v*3]=fix[0]*n[0]-fix[1]*n[1];normals[v*3+1]=-fix[3]*n[0]+fix[4]*n[1];normals[v*3+2]=n[2];
                for(UINT j=0;j<3;j++)if(!std::isfinite(points[v*3+j])||!std::isfinite(normals[v*3+j]))throw std::runtime_error("Invalid transformed CPU rig vertex");
            }
        }
        if(end!=indexN)throw std::runtime_error("Unassigned CPU rig triangles");
        float low=std::numeric_limits<float>::infinity(),high=-low;
        for(UINT v=0;v<vertexN;v++)if(owners[v]>=0){low=std::min(low,points[v*3+2]);high=std::max(high,points[v*3+2]);}
        float inverseDepth=1.f/std::max(1e-6f,high-low);
        for(UINT v=0;v<vertexN;v++)if(owners[v]>=0)points[v*3+2]=rig_depth_normal(points[v*3+2],low,inverseDepth);

        size_t pixels=size_t(width)*height;std::vector<float> depths(pixels,0.f),bary(pixels*3);std::vector<int> visible(pixels,-1);
        std::vector<float> underUV(style==3?pixels*2:0);std::vector<unsigned char> under(style==3?pixels:0,0);
        auto stableMaterial=[](float value){for(float boundary:{.1f,.4f,.5f,.6f})if(std::abs(value-boundary)<1e-6f)return boundary;return value;};
        for(UINT phase=0;phase<(style==3?2u:1u);phase++){
        if(phase)for(size_t k=0;k<pixels;k++)if(visible[k]>=0){
            under[k]=1;UINT t=UINT(visible[k]),v0=indices[t*3],v1=indices[t*3+1],v2=indices[t*3+2];
            for(UINT q=0;q<2;q++)underUV[k*2+q]=attributes[v0*7+q]+(attributes[v1*7+q]-attributes[v0*7+q])*bary[k*3+1]+(attributes[v2*7+q]-attributes[v0*7+q])*bary[k*3+2];
        }
        for(UINT t=0;t<indexN/3;t++){
            const float *a=points.data()+indices[t*3]*3,*b=points.data()+indices[t*3+1]*3,*c=points.data()+indices[t*3+2]*3;
            // Integer top-left tests keep shared edge ownership exact.
            int64_t ax=int64_t(a[0]*256),ay=int64_t(a[1]*256),bx=int64_t(b[0]*256),by=int64_t(b[1]*256),cx=int64_t(c[0]*256),cy=int64_t(c[1]*256);
            int64_t denominator=(by-cy)*(ax-cx)+(cx-bx)*(ay-cy);if(!denominator)continue;RigDepthPlane canonicalDepth=rig_depth_plane(a,b,c);
            auto topLeft=[&](int64_t dx,int64_t dy){if(denominator<0){dx=-dx;dy=-dy;}return dy<0||(dy==0&&dx>0);};
            float minX=std::min({a[0],b[0],c[0]}),maxX=std::max({a[0],b[0],c[0]}),minY=std::min({a[1],b[1],c[1]}),maxY=std::max({a[1],b[1],c[1]});
            int x0=(int)std::floor(std::clamp(minX,0.f,float(width))),x1=(int)std::ceil(std::clamp(maxX,0.f,float(width)));
            int y0=(int)std::floor(std::clamp(minY,0.f,float(height))),y1=(int)std::ceil(std::clamp(maxY,0.f,float(height)));
            for(int y=y0;y<y1;y++)for(int x=x0;x<x1;x++){
                int64_t px=x*256+128,py=y*256+128;
                int64_t eu=(by-cy)*(px-cx)+(cx-bx)*(py-cy),ev=(cy-ay)*(px-cx)+(ax-cx)*(py-cy),ew=denominator-eu-ev;
                if((denominator>0&&(eu<0||ev<0||ew<0))||(denominator<0&&(eu>0||ev>0||ew>0))||
                   (!eu&&!topLeft(cx-bx,cy-by))||(!ev&&!topLeft(ax-cx,ay-cy))||(!ew&&!topLeft(bx-ax,by-ay)))continue;
                float u=float(double(eu)/denominator),v=float(double(ev)/denominator),w=float(double(ew)/denominator);
                UINT v0=indices[t*3],v1=indices[t*3+1],v2=indices[t*3+2];
                float flag=stableMaterial(attributes[v0*7+6]+(attributes[v1*7+6]-attributes[v0*7+6])*v+(attributes[v2*7+6]-attributes[v0*7+6])*w);
                bool fin=style==3&&flag>.1f&&flag<.4f;if(style==3&&fin!=(phase==1))continue;
                size_t k=size_t(y)*width+x;float depth=rig_depth_code(canonicalDepth,x+.5f,y+.5f);if(depth<=depths[k])continue;
                depths[k]=depth;visible[k]=int(t);bary[k*3]=u;bary[k*3+1]=v;bary[k*3+2]=w;
            }
        }
        }
        struct LinearTable {double values[256];LinearTable(){for(int i=0;i<256;i++){float s=i/255.f;values[i]=s<=.04045f?s/12.92f:std::pow((s+.055f)/1.055f,2.4f);}}};
        static const LinearTable table;
        auto sourceColor=[&](unsigned char value){return table.values[value];};
        auto byte=[](double x){return (unsigned char)std::clamp(std::nearbyint(x),0.,255.);};
        auto display=[&](double x){x=std::clamp(x,0.,1.);return byte(255*(x<=.0031308?x*12.92:1.055*std::pow(x,1/2.4)-.055));};
        double light[]={-.4,-.6,.7},half[3],length=std::sqrt(1.01);for(int j=0;j<3;j++)light[j]/=length;
        for(int j=0;j<3;j++)half[j]=light[j]+(j==2?1:0);length=std::sqrt(half[0]*half[0]+half[1]*half[1]+half[2]*half[2]);for(int j=0;j<3;j++)half[j]/=length;
        memset(out,0,outN);
        for(size_t k=0;k<pixels;k++){
            unsigned char* normal=out+(2*pixels+k)*4;normal[0]=normal[1]=128;normal[2]=normal[3]=255;
            out[(3*pixels+k)*4+3]=out[(4*pixels+k)*4+3]=255;
            if(visible[k]<0)continue;
            UINT tri=UINT(visible[k]);const float* weights=bary.data()+k*3;float uv[2]{},n[3]{};
            UINT v0=indices[tri*3],v1=indices[tri*3+1],v2=indices[tri*3+2];
            for(UINT q=0;q<2;q++)uv[q]=attributes[v0*7+q]+(attributes[v1*7+q]-attributes[v0*7+q])*weights[1]+(attributes[v2*7+q]-attributes[v0*7+q])*weights[2];
            for(UINT q=0;q<3;q++)n[q]=normals[v0*3+q]+(normals[v1*3+q]-normals[v0*3+q])*weights[1]+(normals[v2*3+q]-normals[v0*3+q])*weights[2];
            float norm=std::max(1e-9f,std::sqrt(n[0]*n[0]+n[1]*n[1]+n[2]*n[2]));for(UINT j=0;j<3;j++)n[j]/=norm;
            if(n[2]<0&&style!=3)for(UINT j=0;j<3;j++)n[j]=-n[j];
            float tx=style==1||style==2?std::clamp(uv[0]*baseW-.5f,0.f,float(baseW-1)):std::clamp(uv[0],0.f,1.f)*(baseW-1);
            float ty=style==1||style==2?std::clamp(uv[1]*baseH-.5f,0.f,float(baseH-1)):std::clamp(uv[1],0.f,1.f)*(baseH-1);
            UINT x0=UINT(tx),y0=UINT(ty),x1=std::min(x0+1,baseW-1),y1=std::min(y0+1,baseH-1);double dx=tx-x0,dy=ty-y0;
            double dot=std::clamp(n[0]*light[0]+n[1]*light[1]+n[2]*light[2],0.,1.);
            float material[7]{};for(UINT q=5;q<7;q++)material[q]=attributes[v0*7+q]+(attributes[v1*7+q]-attributes[v0*7+q])*weights[1]+(attributes[v2*7+q]-attributes[v0*7+q])*weights[2];
            material[6]=stableMaterial(material[6]);
            double spec=material[6]>.5f?std::pow(std::max(0.,n[0]*half[0]+n[1]*half[1]+n[2]*half[2]),24)*.5:0;
            double band=std::nearbyint((.34+.82*dot)*4)/4;
            double baseColor[3];
            for(UINT c=0;c<3;c++){
                double color=(sourceColor(base[(size_t(y0)*baseW+x0)*4+c])*(1-dx)+sourceColor(base[(size_t(y0)*baseW+x1)*4+c])*dx)*(1-dy)
                    +(sourceColor(base[(size_t(y1)*baseW+x0)*4+c])*(1-dx)+sourceColor(base[(size_t(y1)*baseW+x1)*4+c])*dx)*dy;
                if(style==3&&material[6]>.1f&&material[6]<.4f&&under[k]){
                    float ux=std::clamp(underUV[k*2],0.f,1.f)*(baseW-1),uy=std::clamp(underUV[k*2+1],0.f,1.f)*(baseH-1);
                    UINT ax=UINT(ux),ay=UINT(uy),bx=std::min(ax+1,baseW-1),by=std::min(ay+1,baseH-1);double fx=ux-ax,fy=uy-ay;
                    double below=(sourceColor(base[(size_t(ay)*baseW+ax)*4+c])*(1-fx)+sourceColor(base[(size_t(ay)*baseW+bx)*4+c])*fx)*(1-fy)
                        +(sourceColor(base[(size_t(by)*baseW+ax)*4+c])*(1-fx)+sourceColor(base[(size_t(by)*baseW+bx)*4+c])*fx)*fy;
                    color=color*.84+sourceColor(display(below))*.16;
                }
                baseColor[c]=color;out[k*4+c]=material[6]<-.5f?display(color):display(color*band+spec);out[(pixels+k)*4+c]=out[(5*pixels+k)*4+c]=display(color);normal[c]=byte((n[c]*.5f+.5f)*255.f);
            }
            if(style&&material[6]>=-.5f){
                const unsigned char hydro[][3]={{34,30,36},{52,44,48},{73,58,56},{85,69,63},{101,83,71},{117,100,80},{137,119,93},{159,137,104},{179,156,121},{200,177,141},{221,200,162},{239,226,190}};
                const unsigned char frog[][3]={{40,40,41},{59,50,45},{79,64,52},{89,82,57},{105,97,67},{121,115,77},{143,129,87},{164,151,102},{185,170,120},{199,180,137},{217,200,161},{229,217,183},{242,233,207}};
                const unsigned char fish[][3]={{36,48,45},{57,68,61},{80,89,74},{104,113,95},{128,138,122},{154,164,149},{174,183,172},{193,201,191},{210,215,203},{224,227,213},{234,234,219},{243,241,227},{251,247,233}};
                float l[3]={style==3?.10f:-.36f,style==3?-.35f:.57f,style==3?.93f:.73f};float inverse=1.f/std::sqrt(l[0]*l[0]+l[1]*l[1]+l[2]*l[2]);
                for(UINT c=0;c<3;c++)l[c]*=inverse;
                float npr[3];for(UINT c=0;c<3;c++){npr[c]=normal[c]/255.f*2.f-1.f;if(std::abs(npr[c])<.004f)npr[c]=0;}
                float ndot=npr[0]*l[0]+npr[1]*l[1]+npr[2]*l[2];
                if(style==3){float wrap=material[6]>.1f&&material[6]<.4f?2.f:.25f;ndot=(ndot+wrap)/(1.f+wrap);}ndot=std::clamp(ndot,0.f,1.f);
                for(float boundary:{.14f,.42f,.72f})if(std::abs(ndot-boundary)<1e-6f){ndot=boundary;break;}
                UINT shade=(ndot>=.14f)+(ndot>=.42f)+(ndot>=.72f);const float levels[][3]={{.36f,.42f,.51f},{.53f,.60f,.66f},{.73f,.77f,.80f},{.95f,.95f,.92f}};
                float continuous[3];unsigned char color[3];for(UINT c=0;c<3;c++){float q=std::clamp(float(sourceColor(out[(pixels+k)*4+c]))*levels[shade][c],0.f,1.f);float encoded=q<=.0031308f?q*12.92f:1.055f*std::pow(q,1.f/2.4f)-.055f;continuous[c]=encoded*255.f;color[c]=byte(continuous[c]);}
                if(material[6]<.1f){
                    const auto* palette=style==1?hydro:style==2?frog:fish;UINT count=style==1?12:13;float best=1e30f;UINT chosen=0;
                    for(UINT i=0;i<count;i++){float d0=continuous[0]-palette[i][0],d1=continuous[1]-palette[i][1],d2=continuous[2]-palette[i][2];float d=5*d0*d0+12*d1*d1+3*d2*d2;if(d<best){best=d;chosen=i;}}
                    memcpy(color,palette[chosen],3);
                }
                auto ellipse=[&](double cx){double x=(uv[0]-cx)/.017,y=(uv[1]-.48)/.022;return x*x+y*y<1;};
                bool glint=material[6]>.4f&&material[6]<.6f&&(style!=3||ellipse(.815)||ellipse(.925));
                if(glint){color[0]=style==3?byte(243*highlightGain):244;color[1]=style==3?byte(241*highlightGain):240;color[2]=style==3?byte(230*highlightGain):219;for(UINT c=0;c<3;c++)out[(4*pixels+k)*4+c]=style==3?byte(255*.12*highlightGain):31;}
                if(style==2&&material[6]>.6f){const unsigned char tongue[][3]={{82,46,47},{122,67,67},{170,96,91},{208,136,126}};memcpy(color,tongue[shade],3);}
                memcpy(out+k*4,color,3);
            }
            unsigned char alpha=style==3&&material[6]>.1f&&material[6]<.4f&&!under[k]?214:255;
            out[k*4+3]=out[(pixels+k)*4+3]=out[(5*pixels+k)*4+3]=alpha;out[(3*pixels+k)*4]=byte(material[5]*255);
        }
        if(outline)for(UINT y=0;y<height;y++)for(UINT x=0;x<width;x++){
            size_t k=size_t(y)*width+x;if(visible[k]>=0)continue;bool hit=false;
            for(int dy=-int(outline);dy<=int(outline)&&!hit;dy++)for(int dx=-int(outline);dx<=int(outline);dx++){
                int qx=int(x)+dx,qy=int(y)+dy;
                if(dx*dx+dy*dy<=int(outline*outline+1)&&qx>=0&&qy>=0&&qx<int(width)&&qy<int(height)&&visible[size_t(qy)*width+qx]>=0){hit=true;break;}
            }
            if(hit){out[k*4]=34;out[k*4+1]=49;out[k*4+2]=59;out[k*4+3]=255;}
        }
        return 1;
    }catch(const std::exception& ex){error=ex.what();return 0;}
}
EXPORT int cpu_rig_materials(UINT width,UINT height,const unsigned char* base,UINT baseW,UINT baseH,
    const float* attributes,UINT vertexN,const UINT* indices,UINT indexN,const UINT* parts,UINT partN,
    const float* poseA,const float* poseB,float fraction,const float* coeffA,const float* coeffB,UINT coeffN,
    const float* post,UINT postN,UINT outline,unsigned char* out,UINT outN){
    return cpu_rig_materials_ex(width,height,base,baseW,baseH,attributes,vertexN,indices,indexN,parts,partN,
        poseA,poseB,fraction,coeffA,coeffB,coeffN,post,postN,outline,3,0,1.f,out,outN);
}

EXPORT int cpu_rig_skin(const float* bind,UINT sourceN,const uint16_t* bones,const uint16_t* weights,UINT boneN,
    const float* coeff,UINT coeffN,const UINT* faceOffsets,UINT faceN,const UINT* faceIndices,UINT faceIndexN,
    const UINT* mapping,UINT vertexN,const int16_t* residual,UINT residualN,float xyBU,float* out,UINT outN){
    try{
        if(!bind||!sourceN||sourceN>250000||!bones||!weights||!boneN||boneN>256||!coeff||coeffN!=boneN*12||
            !faceOffsets||!faceN||faceN>250000||!faceIndices||faceIndexN>1500000||!mapping||!vertexN||vertexN>250000||
            (residualN&&(!residual||residualN!=sourceN*3))||!std::isfinite(xyBU)||xyBU<=0||!out||outN!=vertexN*6)
            throw std::runtime_error("Invalid weighted 2D rig buffers");
        for(UINT i=0;i<coeffN;i++)if(!std::isfinite(coeff[i]))throw std::runtime_error("Nonfinite weighted 2D transform");
        std::vector<float> p(sourceN*3);std::vector<double> normals(sourceN*3,0.);
        for(UINT v=0;v<sourceN;v++){
            const float* a=bind+v*3;UINT total=0;
            for(UINT c=0;c<3;c++)if(!std::isfinite(a[c]))throw std::runtime_error("Nonfinite weighted 2D bind vertex");
            for(UINT j=0;j<4;j++){
                UINT weight=weights[v*4+j];if(!weight)continue;UINT bone=bones[v*4+j];if(bone>=boneN)throw std::runtime_error("Weighted 2D bone index out of bounds");total+=weight;
                for(UINT c=0;c<3;c++){const float* row=coeff+bone*12+c*4;p[v*3+c]+=(row[0]*a[0]+row[1]*a[1]+row[2]*a[2]+row[3])*(weight/65535.f);}
            }
            if(total!=65535)throw std::runtime_error("Weighted 2D skin weights must sum to 65535");
            if(residualN){p[v*3]+=residual[v*3]/4096.f;p[v*3+1]+=residual[v*3+1]/4096.f;p[v*3+2]+=residual[v*3+2]/1048576.f;}
            for(UINT c=0;c<3;c++)if(!std::isfinite(p[v*3+c]))throw std::runtime_error("Nonfinite weighted 2D result");
        }
        auto position=[&](UINT i,double* q){q[0]=p[i*3]*double(xyBU);q[1]=-p[i*3+1]*double(xyBU);q[2]=p[i*3+2];};
        if(faceOffsets[0]||faceOffsets[faceN]!=faceIndexN)throw std::runtime_error("Invalid weighted 2D face offsets");
        for(UINT face=0;face<faceN;face++){
            UINT start=faceOffsets[face],end=faceOffsets[face+1];if(end<start||end>faceIndexN||end-start<3||end-start>128)throw std::runtime_error("Invalid weighted 2D polygon");
            for(UINT i=start;i<end;i++)if(faceIndices[i]>=sourceN)throw std::runtime_error("Weighted 2D polygon vertex out of bounds");
            double origin[3],normal[3]{};position(faceIndices[start],origin);
            for(UINT i=start;i<end;i++){
                double a[3],b[3];position(faceIndices[i],a);position(faceIndices[i+1==end?start:i+1],b);for(int c=0;c<3;c++){a[c]-=origin[c];b[c]-=origin[c];}
                normal[0]+=a[1]*b[2]-a[2]*b[1];normal[1]+=a[2]*b[0]-a[0]*b[2];normal[2]+=a[0]*b[1]-a[1]*b[0];
            }
            double len=std::sqrt(normal[0]*normal[0]+normal[1]*normal[1]+normal[2]*normal[2]);if(len<1e-20)continue;for(int c=0;c<3;c++)normal[c]/=len;
            for(UINT i=start;i<end;i++){
                double q[3],a[3],b[3];UINT vertex=faceIndices[i];position(vertex,q);position(faceIndices[i==start?end-1:i-1],a);position(faceIndices[i+1==end?start:i+1],b);
                double aa=0,bb=0,dot=0;for(int c=0;c<3;c++){a[c]-=q[c];b[c]-=q[c];aa+=a[c]*a[c];bb+=b[c]*b[c];dot+=a[c]*b[c];}
                if(aa*bb<1e-30)continue;double angle=std::acos(std::clamp(dot/std::sqrt(aa*bb),-1.,1.));for(int c=0;c<3;c++)normals[vertex*3+c]+=normal[c]*angle;
            }
        }
        for(UINT v=0;v<vertexN;v++){
            UINT source=mapping[v];if(source>=sourceN)throw std::runtime_error("Weighted 2D seam vertex out of bounds");double* n=normals.data()+source*3;
            double length=std::sqrt(n[0]*n[0]+n[1]*n[1]+n[2]*n[2]);if(length<1e-20){n[2]=length=1.;}
            for(UINT c=0;c<3;c++){out[v*6+c]=p[source*3+c];out[v*6+3+c]=(float)(n[c]/length);}
        }
        return 1;
    }catch(const std::exception& ex){error=ex.what();return 0;}
}
// Optional owned face cache. The scalar cpu_rig_skin above remains the reference path.
struct SkinFaceState {
    std::vector<float> positions;
    std::vector<double> faceNormals,angles;
    std::vector<unsigned char> valid;
    bool ready=false;
    SkinFaceState(UINT sources,UINT faces,UINT corners):positions(size_t(sources)*3),faceNormals(size_t(faces)*3),angles(corners),valid(corners){}
};
struct SkinFaceCache {
    UINT sourceN,boneN,faceN,faceIndexN,vertexN;
    std::vector<unsigned char> staticBytes;
    float xyBU=0.;bool staticReady=false;
    SkinFaceState states[2],work;
    std::vector<double> normals;
    std::vector<float> output;
    SkinFaceCache(UINT sources,UINT bones,UINT faces,UINT corners,UINT vertices):
        sourceN(sources),boneN(bones),faceN(faces),faceIndexN(corners),vertexN(vertices),
        staticBytes(size_t(sources)*28+size_t(faces+1)*4+size_t(corners)*4+size_t(vertices)*4),
        states{SkinFaceState(sources,faces,corners),SkinFaceState(sources,faces,corners)},work(sources,faces,corners),
        normals(size_t(sources)*3),output(size_t(vertices)*6){}
};
EXPORT SkinFaceCache* cpu_rig_skin_cache_create(UINT sources,UINT bones,UINT faces,UINT corners,UINT vertices){
    try{
        if(!sources||sources>250000||!bones||bones>256||!faces||faces>250000||corners>1500000||!vertices||vertices>250000)
            throw std::runtime_error("Invalid weighted 2D face cache counts");
        size_t bytes=3*(size_t(sources)*12+size_t(faces)*24+size_t(corners)*9)+size_t(sources)*52+size_t(faces+1)*4+size_t(corners)*4+size_t(vertices)*28;
        if(bytes>32*1024*1024)throw std::runtime_error("Weighted 2D face cache exceeds budget");
        return new SkinFaceCache(sources,bones,faces,corners,vertices);
    }catch(const std::exception& ex){error=ex.what();return nullptr;}
}
EXPORT void cpu_rig_skin_cache_free(SkinFaceCache* cache){delete cache;}
EXPORT int cpu_rig_skin_cached(SkinFaceCache* cache,const float* bind,UINT sourceN,const uint16_t* bones,const uint16_t* weights,UINT boneN,
    const float* coeff,UINT coeffN,const UINT* faceOffsets,UINT faceN,const UINT* faceIndices,UINT faceIndexN,
    const UINT* mapping,UINT vertexN,const int16_t* residual,UINT residualN,float xyBU,float* out,UINT outN){
    try{
        if(!cache||sourceN!=cache->sourceN||boneN!=cache->boneN||faceN!=cache->faceN||faceIndexN!=cache->faceIndexN||vertexN!=cache->vertexN||
            !bind||!bones||!weights||!coeff||coeffN!=boneN*12||!faceOffsets||!faceIndices||!mapping||
            (residualN&&(!residual||residualN!=sourceN*3))||!std::isfinite(xyBU)||xyBU<=0||!out||outN!=vertexN*6)
            throw std::runtime_error("Invalid weighted 2D rig buffers");
        for(UINT i=0;i<coeffN;i++)if(!std::isfinite(coeff[i]))throw std::runtime_error("Nonfinite weighted 2D transform");
        auto& p=cache->work.positions;std::fill(p.begin(),p.end(),0.f);
        for(UINT v=0;v<sourceN;v++){
            const float* a=bind+v*3;UINT total=0;
            for(UINT c=0;c<3;c++)if(!std::isfinite(a[c]))throw std::runtime_error("Nonfinite weighted 2D bind vertex");
            for(UINT j=0;j<4;j++){
                UINT weight=weights[v*4+j];if(!weight)continue;UINT bone=bones[v*4+j];if(bone>=boneN)throw std::runtime_error("Weighted 2D bone index out of bounds");total+=weight;
                for(UINT c=0;c<3;c++){const float* row=coeff+bone*12+c*4;p[v*3+c]+=(row[0]*a[0]+row[1]*a[1]+row[2]*a[2]+row[3])*(weight/65535.f);}
            }
            if(total!=65535)throw std::runtime_error("Weighted 2D skin weights must sum to 65535");
            if(residualN){p[v*3]+=residual[v*3]/4096.f;p[v*3+1]+=residual[v*3+1]/4096.f;p[v*3+2]+=residual[v*3+2]/1048576.f;}
            for(UINT c=0;c<3;c++)if(!std::isfinite(p[v*3+c]))throw std::runtime_error("Nonfinite weighted 2D result");
        }
        if(faceOffsets[0]||faceOffsets[faceN]!=faceIndexN)throw std::runtime_error("Invalid weighted 2D face offsets");
        for(UINT face=0;face<faceN;face++){
            UINT start=faceOffsets[face],end=faceOffsets[face+1];if(end<start||end>faceIndexN||end-start<3||end-start>128)throw std::runtime_error("Invalid weighted 2D polygon");
            for(UINT i=start;i<end;i++)if(faceIndices[i]>=sourceN)throw std::runtime_error("Weighted 2D polygon vertex out of bounds");
        }
        for(UINT v=0;v<vertexN;v++)if(mapping[v]>=sourceN)throw std::runtime_error("Weighted 2D seam vertex out of bounds");
        // Caller owns immutable actual-input snapshots for the whole synchronous call.
        size_t offset=0;bool sameStatic=cache->staticReady&&memcmp(&xyBU,&cache->xyBU,sizeof(float))==0;
        auto compare=[&](const void* data,size_t bytes){if(memcmp(cache->staticBytes.data()+offset,data,bytes))sameStatic=false;offset+=bytes;};
        compare(bind,size_t(sourceN)*12);compare(bones,size_t(sourceN)*8);compare(weights,size_t(sourceN)*8);
        compare(faceOffsets,size_t(faceN+1)*4);compare(faceIndices,size_t(faceIndexN)*4);compare(mapping,size_t(vertexN)*4);
        const SkinFaceState* previous=nullptr;size_t best=size_t(sourceN)+1;
        if(sameStatic)for(const auto& state:cache->states)if(state.ready){
            size_t changed=0;for(UINT v=0;v<sourceN;v++)changed+=memcmp(p.data()+v*3,state.positions.data()+v*3,12)!=0;
            if(changed<best){best=changed;previous=&state;}
        }
        auto position=[&](UINT i,double* q){q[0]=p[i*3]*double(xyBU);q[1]=-p[i*3+1]*double(xyBU);q[2]=p[i*3+2];};
        auto& normals=cache->normals;std::fill(normals.begin(),normals.end(),0.);
        for(UINT face=0;face<faceN;face++){
            UINT start=faceOffsets[face],end=faceOffsets[face+1];bool reuse=previous!=nullptr;
            if(reuse)for(UINT i=start;i<end;i++){UINT v=faceIndices[i];if(memcmp(p.data()+v*3,previous->positions.data()+v*3,12)){reuse=false;break;}}
            double* normal=cache->work.faceNormals.data()+face*3;
            if(reuse){
                memcpy(normal,previous->faceNormals.data()+face*3,3*sizeof(double));
                memcpy(cache->work.angles.data()+start,previous->angles.data()+start,size_t(end-start)*sizeof(double));
                memcpy(cache->work.valid.data()+start,previous->valid.data()+start,end-start);
            }else{
                normal[0]=normal[1]=normal[2]=0.;std::fill(cache->work.valid.begin()+start,cache->work.valid.begin()+end,0);
                double origin[3];position(faceIndices[start],origin);
                for(UINT i=start;i<end;i++){
                    double a[3],b[3];position(faceIndices[i],a);position(faceIndices[i+1==end?start:i+1],b);for(int c=0;c<3;c++){a[c]-=origin[c];b[c]-=origin[c];}
                    normal[0]+=a[1]*b[2]-a[2]*b[1];normal[1]+=a[2]*b[0]-a[0]*b[2];normal[2]+=a[0]*b[1]-a[1]*b[0];
                }
                double len=std::sqrt(normal[0]*normal[0]+normal[1]*normal[1]+normal[2]*normal[2]);
                if(!(len<1e-20)){
                    for(int c=0;c<3;c++)normal[c]/=len;
                    for(UINT i=start;i<end;i++){
                        double q[3],a[3],b[3];UINT vertex=faceIndices[i];position(vertex,q);position(faceIndices[i==start?end-1:i-1],a);position(faceIndices[i+1==end?start:i+1],b);
                        double aa=0,bb=0,dot=0;for(int c=0;c<3;c++){a[c]-=q[c];b[c]-=q[c];aa+=a[c]*a[c];bb+=b[c]*b[c];dot+=a[c]*b[c];}
                        if(aa*bb<1e-30)continue;cache->work.angles[i]=std::acos(std::clamp(dot/std::sqrt(aa*bb),-1.,1.));cache->work.valid[i]=1;
                    }
                }
            }
            // Retain original face/corner accumulation order; never subtract old normals.
            for(UINT i=start;i<end;i++)if(cache->work.valid[i]){
                UINT vertex=faceIndices[i];double angle=cache->work.angles[i];for(int c=0;c<3;c++)normals[vertex*3+c]+=normal[c]*angle;
            }
        }
        float* output=cache->output.data();
        for(UINT v=0;v<vertexN;v++){
            UINT source=mapping[v];double* n=normals.data()+source*3;
            double length=std::sqrt(n[0]*n[0]+n[1]*n[1]+n[2]*n[2]);if(length<1e-20){n[2]=length=1.;}
            for(UINT c=0;c<3;c++){output[v*6+c]=p[source*3+c];output[v*6+3+c]=(float)(n[c]/length);}
        }
        // All potentially throwing work precedes cache/output commit. Buffers are pre-sized.
        offset=0;auto save=[&](const void* data,size_t bytes){memcpy(cache->staticBytes.data()+offset,data,bytes);offset+=bytes;};
        save(bind,size_t(sourceN)*12);save(bones,size_t(sourceN)*8);save(weights,size_t(sourceN)*8);
        save(faceOffsets,size_t(faceN+1)*4);save(faceIndices,size_t(faceIndexN)*4);save(mapping,size_t(vertexN)*4);
        if(!sameStatic)for(auto& state:cache->states)state.ready=false;
        cache->xyBU=xyBU;cache->staticReady=true;cache->work.ready=true;
        std::swap(cache->states[1],cache->work);std::swap(cache->states[0],cache->states[1]);
        memcpy(out,output,size_t(outN)*sizeof(float));return 1;
    }catch(const std::exception& ex){error=ex.what();return 0;}
}

// Pure CPU pre-skin interval proof; packed boxes are immutable loader-owned float64 data.
EXPORT int cpu_rig_projected_bounds(const double* boxes,UINT boxN,const float* a,UINT na,const float* b,UINT nb,UINT boneN,float u,
                                   const int16_t* residualA,UINT residualAN,const int16_t* residualB,UINT residualBN,UINT sourceN,
                                   double outline,double padding,double* output,UINT outputN){
    if(!boxes||!boxN||!boneN||boneN>256||boxN>boneN||!a||!b||na!=boneN*12||nb!=na||!sourceN||sourceN>250000||
       !output||outputN!=4||!std::isfinite(u)||u<0||u>1||!std::isfinite(outline)||outline<0||outline>4||!std::isfinite(padding)||padding<0||
       (residualAN&&(residualAN!=sourceN*3||!residualA))||(residualBN&&(residualBN!=sourceN*3||!residualB)))return 0;
    for(UINT i=0;i<na;i++)if(!std::isfinite(a[i])||!std::isfinite(b[i]))return 0;
    for(UINT i=0;i<boxN;i++){
        const double* q=boxes+i*7;if(!std::isfinite(q[0])||q[0]<0||q[0]>=boneN||q[0]!=std::floor(q[0]))return 0;
        for(UINT j=1;j<7;j++)if(!std::isfinite(q[j]))return 0;
        for(UINT j=0;j<3;j++)if(q[j+1]>q[j+4])return 0;
    }
    double intervals[2][4],magnitudes[2]={1.,1.};
    for(UINT pose=0;pose<2;pose++){
        const float* coeff=pose?b:a;double* result=intervals[pose];result[0]=result[1]=std::numeric_limits<double>::infinity();result[2]=result[3]=-result[0];
        for(UINT i=0;i<boxN;i++){
            const double* q=boxes+i*7;UINT bone=UINT(q[0]);
            for(UINT axis=0;axis<2;axis++){
                UINT offset=bone*12+axis*4;double low=coeff[offset+3],high=low,magnitude=std::abs(low);
                for(UINT j=0;j<3;j++){
                    double coefficient=coeff[offset+j],left=coefficient*q[j+1],right=coefficient*q[j+4];
                    low+=std::min(left,right);high+=std::max(left,right);magnitude+=std::abs(coefficient)*std::max(std::abs(q[j+1]),std::abs(q[j+4]));
                }
                if(!std::isfinite(magnitude)||magnitude>3.4028234663852886e38/4)return 0;
                result[axis]=std::min(result[axis],low);result[axis+2]=std::max(result[axis+2],high);magnitudes[pose]=std::max(magnitudes[pose],magnitude);
            }
        }
    }
    constexpr double unit=1./16777216.,gamma=128*unit/(1-128*unit);double ra=residualAN?8.:0.,rb=residualBN?8.:0.,blend=u;
    double rounding=gamma*std::max({magnitudes[0]+ra,magnitudes[1]+rb,1.}),margin=padding+std::max(6.,outline)+1.+rounding;
    for(UINT axis=0;axis<2;axis++){
        output[axis]=(1-blend)*(intervals[0][axis]-ra)+blend*(intervals[1][axis]-rb)-margin;
        output[axis+2]=(1-blend)*(intervals[0][axis+2]+ra)+blend*(intervals[1][axis+2]+rb)+margin;
    }
    for(UINT i=0;i<4;i++)if(!std::isfinite(output[i]))return 0;
    return output[0]<=output[2]&&output[1]<=output[3]?1:0;
}
