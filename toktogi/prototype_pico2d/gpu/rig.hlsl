// Orthographic projected 2D meshes. No 3D camera or game physics runs here.
Texture2D<float4> RigMaterial : register(t0);
Texture2D<float4> RigGlow : register(t1);
Texture2D<float4> RigBackground : register(t2);
Texture2D<float4> RigOcclusion : register(t3);
struct DepthPlane {float2 x;float2 y;float2 offset;};
StructuredBuffer<DepthPlane> DepthPlanes:register(t4);
Texture2D<uint> RigWinner:register(t5);
Texture2D<float4> RigMrtSprite : register(t6);
Texture2D<float4> RigMrtBase : register(t7);
Texture2D<float4> RigMrtNormal : register(t8);
Texture2D<float4> RigMrtRm : register(t9);
Texture2D<float4> RigMrtEmissive : register(t10);
Texture2D<float4> RigMrtOriginal : register(t11);
RWTexture2D<float4> RigOutput : register(u0);
RWTexture2D<float4> RigSeed : register(u1);
cbuffer RigParameters : register(b0) { float4 c[8]; };
struct VertexIn {
    float2 uv:TEXCOORD0;
    float3 normal:NORMAL;
    float rough:ROUGHNESS;
    float eye:EYE;
    float3 position:POSITION;
    float3 poseNormal:NORMAL1;
};
struct VertexOut {
    float4 position:SV_Position;
    float2 uv:TEXCOORD0;
    float3 normal:NORMAL;
    float rough:ROUGHNESS;
    float eye:EYE;
};
VertexOut MeshVS(VertexIn v) {
    VertexOut r;
    precise float2 placed=float2(dot(c[4].xyz,float3(v.position.xy,1)),dot(c[5].xyz,float3(v.position.xy,1)));
    // Establish one pixel grid before the driver performs its viewport transform.
    placed=round(placed*256)/256;
    r.position=float4(placed.x/c[0].x*2-1,1-placed.y/c[0].y*2,
                      .00001+(v.position.z-c[0].z)*c[0].w*.99998,1);
    r.uv=v.uv;
    float3 normal=float3(dot(c[1].xyz,v.normal),dot(c[2].xyz,v.normal),dot(c[3].xyz,v.normal));
    if(c[3].w>.5)normal=v.poseNormal;
    r.normal=float3(c[4].x*normal.x-c[4].y*normal.y,-c[5].x*normal.x+c[5].y*normal.y,normal.z);
    r.rough=v.rough;r.eye=v.eye;return r;
}
float3 decodeSRGB(float3 q){return float3(q.x<=.04045?q.x/12.92:pow((q.x+.055)/1.055,2.4),
    q.y<=.04045?q.y/12.92:pow((q.y+.055)/1.055,2.4),q.z<=.04045?q.z/12.92:pow((q.z+.055)/1.055,2.4));}
float3 encodeSRGB(float3 q){q=saturate(q);return float3(q.x<=.0031308?q.x*12.92:1.055*pow(q.x,1/2.4)-.055,
    q.y<=.0031308?q.y*12.92:1.055*pow(q.y,1/2.4)-.055,q.z<=.0031308?q.z*12.92:1.055*pow(q.z,1/2.4)-.055);}
float3 sourceBase(int2 p){return decodeSRGB(RigMaterial.Load(int3(p,0)).rgb);}
float3 baseColor(float2 uv){
    uint w,h;RigMaterial.GetDimensions(w,h);
    precise float2 p=c[1].w>0.5&&c[1].w<2.5?clamp(uv*float2(w,h)-.5,0,float2(w-1,h-1)):saturate(uv)*float2(w-1,h-1);
    int2 low=int2(p),high=min(low+1,int2(w-1,h-1));float2 f=p-low;
    precise float3 a=sourceBase(low);
    precise float3 b=sourceBase(int2(high.x,low.y));
    precise float3 d=sourceBase(int2(low.x,high.y));
    precise float3 e=sourceBase(high);
    return (a*(1-f.x)+b*f.x)*(1-f.y)+(d*(1-f.x)+e*f.x)*f.y;
}
struct PixelOut {float4 sprite:SV_Target0;float4 base:SV_Target1;float4 normal:SV_Target2;
                 float4 rm:SV_Target3;float4 emissive:SV_Target4;float4 original:SV_Target5;};
struct WinnerOut {uint winner:SV_Target0;float depth:SV_Depth;};
static const float3 hydroPalette[12]={float3(34,30,36),float3(52,44,48),float3(73,58,56),float3(85,69,63),float3(101,83,71),float3(117,100,80),float3(137,119,93),float3(159,137,104),float3(179,156,121),float3(200,177,141),float3(221,200,162),float3(239,226,190)};
static const float3 frogPalette[13]={float3(40,40,41),float3(59,50,45),float3(79,64,52),float3(89,82,57),float3(105,97,67),float3(121,115,77),float3(143,129,87),float3(164,151,102),float3(185,170,120),float3(199,180,137),float3(217,200,161),float3(229,217,183),float3(242,233,207)};
static const float3 fishPalette[13]={float3(36,48,45),float3(57,68,61),float3(80,89,74),float3(104,113,95),float3(128,138,122),float3(154,164,149),float3(174,183,172),float3(193,201,191),float3(210,215,203),float3(224,227,213),float3(234,234,219),float3(243,241,227),float3(251,247,233)};
static const float3 bands[4]={float3(.36,.42,.51),float3(.53,.60,.66),float3(.73,.77,.80),float3(.95,.95,.92)};
float3 authoredStyleBytes(float3 baseByte,float3 normalByte,float flag,float2 uv,out float glow){
    precise float3 base=decodeSRGB(baseByte/255);
    precise float3 n=normalByte/255*2-1;
    if(abs(n.x)<.004)n.x=0;if(abs(n.y)<.004)n.y=0;if(abs(n.z)<.004)n.z=0;
    int style=(int)c[1].w;float3 light=normalize(style==3?float3(.10,-.35,.93):float3(-.36,.57,.73));
    float dotLight=saturate(dot(n,light));if(style==3){float wrap=flag>.1&&flag<.4?2.:.25;dotLight=saturate((dot(n,light)+wrap)/(1+wrap));}
    if(abs(dotLight-.14)<1e-6)dotLight=.14;if(abs(dotLight-.42)<1e-6)dotLight=.42;if(abs(dotLight-.72)<1e-6)dotLight=.72;
    int band=(dotLight>=.14)+(dotLight>=.42)+(dotLight>=.72);float3 color=encodeSRGB(base*bands[band])*255;
    if(flag<.1){int count=style==1?12:13;
        float best=1e30;float3 selected=color;[loop]for(int j=0;j<count;j++){float3 p=style==1?hydroPalette[j]:style==2?frogPalette[j]:fishPalette[j];float3 d=color-p;float v=5*d.x*d.x+12*d.y*d.y+3*d.z*d.z;if(v<best){best=v;selected=p;}}color=selected;
    }
    bool glint=style==3?(flag>.4&&flag<.6&&(dot((uv-float2(.815,.48))/float2(.017,.022),(uv-float2(.815,.48))/float2(.017,.022))<1||dot((uv-float2(.925,.48))/float2(.017,.022),(uv-float2(.925,.48))/float2(.017,.022))<1)):(flag>.4&&flag<.6);
    if(glint)color=style==3?round(float3(243,241,230)*c[4].w):float3(244,240,219);
    if(style==2&&flag>.6){static const float3 tongue[4]={float3(82,46,47),float3(122,67,67),float3(170,96,91),float3(208,136,126)};color=tongue[band];}
    glow=glint?(style==3?round(255*.12*c[4].w):31)/255.:0;return color/255;
}
float3 authoredStyle(float3 base,float3 n,float flag,float2 uv,out float glow){
    return authoredStyleBytes(round(encodeSRGB(base)*255),round((n*.5+.5)*255),flag,uv,glow);
}
// Compensated float pairs retain the canonical CPU plane without requiring shader doubles.
float2 depthAdd(float2 a,float2 b){precise float s=a.x+b.x,v=s-a.x,e=((a.x-(s-v))+(b.x-v))+a.y+b.y;precise float h=s+e;return float2(h,e-(h-s));}
float2 depthProduct(float a,float b){precise float p=a*b,sa=a*4097,sb=b*4097,ah=sa-(sa-a),bh=sb-(sb-b),al=a-ah,bl=b-bh;precise float e=((ah*bh-p)+ah*bl+al*bh)+al*bl;return float2(p,e);}
float2 depthScale(float2 a,float b){return depthAdd(depthProduct(a.x,b),float2(a.y*b,0));}
float canonicalDepth(uint primitive,float2 pixel){DepthPlane p=DepthPlanes[primitive+(uint)c[5].w];float2 value=depthAdd(depthAdd(depthScale(p.x,pixel.x),depthScale(p.y,pixel.y)),p.offset);float2 code=depthAdd(depthScale(value,4095),float2(.0001,0));precise float q=code.x+code.y,halfway=floor(q)+.5;if(abs(q-halfway)<.01)q=halfway;return max(1,round(q))/4095;}
float snapMaterial(float eye){
    // Material classes must not change at a floating-point tie.
    if(abs(eye-.1)<1e-6)eye=.1;if(abs(eye-.4)<1e-6)eye=.4;
    if(abs(eye-.5)<1e-6)eye=.5;if(abs(eye-.6)<1e-6)eye=.6;return eye;
}
bool isFin(float eye){return c[1].w>2.5&&eye>.1&&eye<.4;}
bool excludedPhase(bool fin){return c[1].w>2.5&&((c[2].w<.5&&fin)||(c[2].w>.5&&!fin));}
uint globalPrimitive(uint primitive){return primitive+(uint)c[5].w;}
WinnerOut WinnerPS(VertexOut v,uint primitive:SV_PrimitiveID){
    WinnerOut r;r.depth=canonicalDepth(primitive,v.position.xy);
    v.eye=snapMaterial(v.eye);if(excludedPhase(isFin(v.eye)))discard;
    r.winner=globalPrimitive(primitive)+1;return r;
}
PixelOut MeshPS(VertexOut v,uint primitive:SV_PrimitiveID){
    PixelOut r;v.eye=snapMaterial(v.eye);bool fin=isFin(v.eye);
    if(excludedPhase(fin))discard;
    if(RigWinner.Load(int3(int2(v.position.xy),0))!=globalPrimitive(primitive)+1)discard;
    precise float3 n=normalize(v.normal);if(n.z<0&&c[1].w<2.5)n=-n;
    precise float3 base=baseColor(v.uv),light=normalize(float3(-.4,-.6,.7));
    float alpha=1;if(fin){float4 under=RigGlow.Load(int3(int2(v.position.xy),0));if(under.a>.5)base=base*.84+decodeSRGB(under.rgb)*.16;else alpha=214/255.;}
    precise float dotLight=saturate(dot(n,light));
    precise float spec=pow(max(0,dot(n,normalize(light+float3(0,0,1)))),24)*(v.eye>.5?.5:0);
    precise float band=round((.34+.82*dotLight)*4)/4;
    r.sprite=float4(round(encodeSRGB(base*band+spec)*255)/255,1);
    // Use the exact stored material bytes for NPR as well as the material MRTs.
    precise float3 baseByte=round(encodeSRGB(base)*255),normalByte=round((n*.5+.5)*255);
    float glow=0;if(c[1].w>.5)r.sprite.rgb=authoredStyleBytes(baseByte,normalByte,v.eye,v.uv,glow);
    if(v.eye<-.5)r.sprite.rgb=round(encodeSRGB(base)*255)/255;
    r.base=float4(baseByte/255,1);
    r.normal=float4(c[1].w>.5?normalByte/255:(n*.5+.5),1);
    r.rm=float4(v.rough,0,0,1);
    r.emissive=float4(c[7].rgb*(c[7].a>.5?1:0)+glow,1);
    r.original=r.base;r.sprite.a=r.base.a=r.original.a=alpha;return r;
}
float4 channel(int2 p,int layer){return RigMaterial.Load(int3(p+int2(0,(int)c[0].y*layer),0));}
[numthreads(8,8,1)]
void Outline(uint3 id:SV_DispatchThreadID){
    int w=(int)c[0].x,h=(int)c[0].y;if(id.x>=w||id.y>=h*6)return;
    int2 p=int2(id.x,id.y%h);int layer=id.y/h;float4 value=channel(p,layer);
    if(layer==0&&value.a==0){
        int radius=(int)c[5].z;bool covered=false;
        [loop]for(int dy=-radius;dy<=radius;dy++)[loop]for(int dx=-radius;dx<=radius;dx++){
            int2 q=p+int2(dx,dy);
            if(dx*dx+dy*dy<=radius*radius+1&&all(q>=0)&&q.x<w&&q.y<h&&channel(q,1).a>.5)covered=true;
        }
        if(covered)value=float4(34/255.,49/255.,59/255.,1);
    }
    RigOutput[id.xy]=value;
}
float4 mrtChannel(int2 p,int layer){
    if(layer==0)return RigMrtSprite.Load(int3(p,0));
    if(layer==1)return RigMrtBase.Load(int3(p,0));
    if(layer==2)return RigMrtNormal.Load(int3(p,0));
    if(layer==3)return RigMrtRm.Load(int3(p,0));
    if(layer==4)return RigMrtEmissive.Load(int3(p,0));
    return RigMrtOriginal.Load(int3(p,0));
}
[numthreads(8,8,1)]
void OutlineMRT(uint3 id:SV_DispatchThreadID){
    int w=(int)c[0].x,h=(int)c[0].y;if(id.x>=w||id.y>=h*6)return;
    int2 p=int2(id.x,id.y%h);int layer=id.y/h;float4 value=mrtChannel(p,layer);
    if(layer==0&&value.a==0){
        int radius=(int)c[5].z;bool covered=false;
        [loop]for(int dy=-radius;dy<=radius;dy++)[loop]for(int dx=-radius;dx<=radius;dx++){
            int2 q=p+int2(dx,dy);
            if(dx*dx+dy*dy<=radius*radius+1&&all(q>=0)&&q.x<w&&q.y<h&&mrtChannel(q,1).a>.5)covered=true;
        }
        if(covered)value=float4(34/255.,49/255.,59/255.,1);
    }
    RigOutput[id.xy]=value;
}
float3 displayBytes(float3 rgb){
    rgb=floor(saturate(rgb)*4095+.5)/4095;
    return floor(encodeSRGB(rgb)*255+.5);
}
float gray(float3 b){return floor(dot(b,float3(19595,38470,7471))/65536+.5);}
void lighting(int2 p,out float ndl,out float attenuation,out float ndh,out float z){
    precise float3 n=normalize(channel(p,2).rgb*2-1),delta=float3(c[4].x-p.x,c[4].y+p.y,116);
    if(c[7].w>1.5)n=float3(0,0,1);
    precise float d2=dot(delta,delta);precise float3 direction=delta*rsqrt(d2);
    ndl=max(dot(n,direction),0);attenuation=c[4].z*1.32/(1+d2/32000);
    z=direction.z;ndh=saturate(dot(n,float3(direction.xy,z+1))*rsqrt(2+2*z));
}
float4 lit(int2 p){
    float4 sprite=channel(p,0),base=channel(p,1);if(channel(p,5).a==0||c[5].w<.5)return sprite;
    float ndl,att,ndh,z;lighting(p,ndl,att,ndh,z);
    precise float rough=c[6].x>=0?c[6].x:max(.10,channel(p,3).r),metal=c[6].y>=0?c[6].y:channel(p,3).g;
    precise float g=2/(rough*rough)-2,spec=att*ndl*(g+2)/8*(g==0?1:pow(ndh,g));
    precise float fresnel=pow(max(0,1-(1+z)*rsqrt(2+2*z)),5);
    precise float3 albedo=decodeSRGB(base.rgb);
    precise float3 radiance=albedo*(c[4].w+att*ndl*(1-metal)*.88)+spec*(fresnel+(.04*(1-metal)+albedo*metal)*(1-fresnel))
        +channel(p,4).rgb*(c[5].y>.5?c[5].x:0);
    float3 material=displayBytes(radiance),authored=round(sprite.rgb*255),color=material;
    if(c[6].z>.5){
        float neutral=floor(.72*gray(round(channel(p,5).rgb*255))+.5);
        float shift=128+floor(clamp(.68*(clamp(gray(material)-neutral+128,0,255)-128),-32,32)+.5);
        shift=min(shift,128+floor((255-max(authored.r,max(authored.g,authored.b)))*2/3));
        shift=max(shift,128-floor(min(authored.r,min(authored.g,authored.b))*2/3));
        color=clamp(authored+shift-128,0,255);
        if(c[4].w<.115){float v=floor(min((c[4].w+att*ndl)/.115,1)*255);color=floor((color*v+material*(255-v)+127)/255);}
    }
    return float4(color/255,sprite.a);
}
[numthreads(8,8,1)]
void ColorOnly(uint3 id:SV_DispatchThreadID){
    int w=(int)c[0].x,h=(int)c[0].y;
    if(id.x<w&&id.y<h)RigOutput[id.xy]=lit(id.xy);
}
[numthreads(8,8,1)]
void Light(uint3 id:SV_DispatchThreadID){
    int w=(int)c[0].x,h=(int)c[0].y;
    if(id.x<w&&id.y<h)RigOutput[id.xy]=lit(id.xy);
    if(id.x>=w+12||id.y>=h+12)return;
    int2 p=int2(id.xy)-6;float3 energy=0;
    if(c[1].x>.5&&all(p>=0)&&p.x<w&&p.y<h){float ndl,att,ndh,z;lighting(p,ndl,att,ndh,z);
        energy=channel(p,4).rgb*min(ndl*att,1)*channel(p,5).a*c[5].x*c[5].y;
        energy*=1-saturate(RigOcclusion.Load(int3(p,0)).r);
        float luminance=dot(energy,float3(.2126,.7152,.0722));energy*=saturate((luminance-.12)/.10);
    }
    RigSeed[id.xy]=float4(energy,0);
}
static const float weights[13]={.0022181959,.0087731348,.0270231576,.0648251851,.1211093901,.1762131228,.1996756275,
                                .1762131228,.1211093901,.0648251851,.0270231576,.0087731348,.0022181959};
float3 glowAt(int2 p){return all(p>=0)&&p.x<(int)c[0].x+12&&p.y<(int)c[0].y+12?RigGlow.Load(int3(p,0)).rgb:float3(0,0,0);}
[numthreads(8,8,1)]
void BlurH(uint3 id:SV_DispatchThreadID){if(id.x>=c[0].x+12||id.y>=c[0].y+12)return;precise float3 sum=0;
    [unroll]for(int i=-6;i<=6;i++)sum+=glowAt(int2(id.xy)+int2(-i,0))*weights[i+6];RigOutput[id.xy]=float4(sum,0);}
[numthreads(8,8,1)]
void BlurV(uint3 id:SV_DispatchThreadID){if(id.x>=c[0].x+12||id.y>=c[0].y+12)return;precise float3 sum=0;
    [unroll]for(int i=-6;i<=6;i++)sum+=glowAt(int2(id.xy)+int2(0,-i))*weights[i+6];RigOutput[id.xy]=float4(sum,0);}
[numthreads(8,8,1)]
void Composite(uint3 id:SV_DispatchThreadID){
    if(id.x>=c[1].x||id.y>=c[1].y)return;
    int2 p=int2(id.xy)+int2(c[1].zw),local=p-6;
    float4 background=RigBackground.Load(int3(id.xy,0)),sprite=0;
    if(all(local>=0)&&local.x<c[0].x&&local.y<c[0].y)sprite=RigMaterial.Load(int3(local,0));
    float alpha=sprite.a+background.a*(1-sprite.a);
    float3 bytes=round((alpha>0?(sprite.rgb*sprite.a+background.rgb*background.a*(1-sprite.a))/alpha:0)*255);
    float3 energy=glowAt(p),color=max(displayBytes(decodeSRGB(bytes/255)+.65*energy),bytes);
    color=float3(energy.r>0?color.r:bytes.r,energy.g>0?color.g:bytes.g,energy.b>0?color.b:bytes.b);
    RigOutput[id.xy]=float4(color/255,alpha);
}
