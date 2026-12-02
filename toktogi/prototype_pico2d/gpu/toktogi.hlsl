// Integer texel loads preserve the authored 128px grid, alpha and outline.
Texture2D<float4> Material : register(t0);
Texture2D<float4> Glow : register(t1);
Texture2D<float4> Background : register(t2);
RWTexture2D<float4> Output : register(u0);
RWTexture2D<float4> Seed : register(u1);
cbuffer Params : register(b0) {
    float lx,ly,roughness,metallic;
    float power,ambient,emissionScale,emission;
    int flatNormal,scale,offsetX,offsetY;
    int width,height,palette,reserved;
};
float3 linearRGB(float3 c){return float3(c.x<=.04045?c.x/12.92:pow((c.x+.055)/1.055,2.4),
    c.y<=.04045?c.y/12.92:pow((c.y+.055)/1.055,2.4),c.z<=.04045?c.z/12.92:pow((c.z+.055)/1.055,2.4));}
float3 displayRGB(float3 c){
    c=floor(saturate(c)*4095+.5)/4095;
    float3 s=float3(c.x<=.0031308?c.x*12.92:1.055*pow(c.x,1/2.4)-.055,
                   c.y<=.0031308?c.y*12.92:1.055*pow(c.y,1/2.4)-.055,
                   c.z<=.0031308?c.z*12.92:1.055*pow(c.z,1/2.4)-.055);
    return floor(s*255+.5);
}
float gray(float3 bytes){return floor(dot(bytes,float3(19595,38470,7471))/65536+.5);}
float4 tex(int2 p,int channel,bool deform){
    int2 origin=int2(0,128*channel);
    if(deform){
        float displacement=Glow.Load(int3(p.x,0,0)).r;
        p.y=(int)floor(p.y+.5-18-displacement);
        if(p.y<0||p.y>=height-36)return float4(0,0,0,0);
        origin=int2((channel%3)*width,(channel/3)*(height-36));
    }
    return Material.Load(int3(p+origin,0));
}
void lighting(int2 p,out float ndl,out float attenuation,out float ndh,out float hnorm,out float z,bool deform,bool rotateNormal){
    precise float3 n=flatNormal?float3(0,0,1):normalize(tex(p,2,deform).rgb*2-1);
    if(rotateNormal)n=normalize(float3(n.x+Glow.Load(int3(p.x,0,0)).g*n.y,n.y,n.z));
    float2 position=p;
    if(deform&&!rotateNormal)position.y=floor(p.y+.5-18-Glow.Load(int3(p.x,0,0)).r)+18;
    precise float3 delta=float3(lx-position.x,ly+position.y,116);
    precise float d2=dot(delta,delta);
    precise float3 direction=delta*rsqrt(d2);
    ndl=max(dot(n,direction),0);attenuation=power*1.32/(1+d2/32000);
    z=direction.z;hnorm=rsqrt(2+2*z);
    ndh=saturate(dot(n,float3(direction.xy,z+1))*hnorm);
}
float3 radiance(int2 p,bool deform,bool rotateNormal,out float ndl,out float att){
    float ndh,hnorm,z;lighting(p,ndl,att,ndh,hnorm,z,deform,rotateNormal);
    precise float r=roughness>=0?roughness:max(.10,tex(p,3,deform).r),m=metallic>=0?metallic:tex(p,3,deform).g;
    precise float g=2/(r*r)-2;
    precise float spec=att*ndl*(g+2)/8*(g==0?1:pow(ndh,g));
    precise float fresnel=pow(max(0,1-(1+z)*hnorm),5);
    precise float3 albedo=linearRGB(tex(p,1,deform).rgb);
    return albedo*(ambient+att*ndl*(1-m)*.88)+spec*(fresnel+(.04*(1-m)+albedo*m)*(1-fresnel))
                           +tex(p,4,deform).rgb*(emission>0?emissionScale:0);
}
float4 lit(int2 p,bool deform,bool rotateNormal){
    float4 sprite=tex(p,0,deform);
    if(tex(p,5,deform).a==0)return sprite;
    float ndl,att;float3 value=radiance(p,deform,rotateNormal,ndl,att);
    float3 material=displayRGB(value),authored=round(sprite.rgb*255),color=material;
    if(palette){
        float neutral=floor(.72*gray(round(tex(p,5,deform).rgb*255))+.5);
        float delta=clamp(gray(material)-neutral+128,0,255);
        float shift=128+floor(clamp(.68*(delta-128),-32,32)+.5);
        shift=min(shift,128+floor((255-max(authored.r,max(authored.g,authored.b)))*2/3));
        shift=max(shift,128-floor(min(authored.r,min(authored.g,authored.b))*2/3));
        color=clamp(authored+shift-128,0,255);
        if(ambient<.115){float v=floor(min((ambient+att*ndl)/.115,1)*255);
            color=floor((color*v+material*(255-v)+127)/255);}
    }
    return float4(color/255,sprite.a);
}
[numthreads(8,8,1)]
void Light(uint3 id:SV_DispatchThreadID){
    if(id.x<128&&id.y<128)Output[id.xy]=lit(id.xy,false,false);
    if(id.x>=140||id.y>=140)return;
    int2 p=int2(id.xy)-6;float3 energy=0;
    if(all(p>=0)&&all(p<128)){
        float ndl,att,ndh,hnorm,z;lighting(p,ndl,att,ndh,hnorm,z,false,false);
        energy=tex(p,4,false).rgb*min(ndl*att,1)*tex(p,5,false).a*emissionScale;
        float luminance=dot(energy,float3(.2126,.7152,.0722));energy*=saturate((luminance-.12)/.10);
        if(reserved&2)energy*=1-Background.Load(int3(p,0)).r;
    }
    Seed[id.xy]=float4(energy,0);
}
static const float weights[13]={.0022181959,.0087731348,.0270231576,.0648251851,.1211093901,.1762131228,.1996756275,
                                .1762131228,.1211093901,.0648251851,.0270231576,.0087731348,.0022181959};
float3 sampleGlow(int2 p){return all(p>=0)&&all(p<140)?Glow.Load(int3(p,0)).rgb:float3(0,0,0);}
[numthreads(8,8,1)]
void BlurH(uint3 id:SV_DispatchThreadID){if(id.x>=140||id.y>=140)return;precise float3 sum=0;
    [unroll]for(int i=-6;i<=6;i++)sum+=sampleGlow(int2(id.xy)+int2(-i,0))*weights[i+6];Output[id.xy]=float4(sum,0);}
[numthreads(8,8,1)]
void BlurV(uint3 id:SV_DispatchThreadID){if(id.x>=140||id.y>=140)return;precise float3 sum=0;
    [unroll]for(int i=-6;i<=6;i++)sum+=sampleGlow(int2(id.xy)+int2(0,-i))*weights[i+6];Output[id.xy]=float4(sum,0);}
[numthreads(8,8,1)]
void Composite(uint3 id:SV_DispatchThreadID){if(id.x>=width||id.y>=height)return;
    float4 old=Background.Load(int3(id.xy,0));float3 bytes=round(old.rgb*255);
    float3 e=sampleGlow((int2(id.xy)+int2(offsetX,offsetY))/scale);
    float3 result=max(displayRGB(linearRGB(old.rgb)+.65*e),bytes);
    result=float3(e.r>0?result.r:bytes.r,e.g>0?result.g:bytes.g,e.b>0?result.b:bytes.b);
    Output[id.xy]=float4(result/255,old.a);
}
// E01 variable-size normal/coverage patches. Transmission is composed exactly once.
void waterLighting(int2 p,float4 field,out float3 D,out float spec,out float F){
    precise float3 n=field.rgb;
    precise float3 delta=float3(lx-p.x,ly+p.y,116);
    precise float d2=dot(delta,delta);precise float3 L=delta*rsqrt(d2);
    precise float ndl=max(dot(n,L),0),att=power*1.32/(1+d2/32000);
    precise float hn=rsqrt(2+2*L.z);precise float ndh=max(dot(n,float3(L.xy,L.z+1))*hn,0);
    precise float gloss=2/(.16*.16)-2;
    spec=att*ndl*(gloss+2)/8*pow(ndh,gloss);
    F=.02+.98*pow(1-n.z,5);
    precise float3 base=linearRGB(float3(157,190,198)/255);
    if(n.y<-.5)base=linearRGB(float3(34,49,59)/255);
    D=base*(ambient+att*ndl*.88);
}
[numthreads(8,8,1)]
void Water(uint3 id:SV_DispatchThreadID){
    if(id.x>=width||id.y>=height)return;
    float4 old=Background.Load(int3(id.xy,0));float4 field=Material.Load(int3(id.xy,0));
    if(field.a==0){Output[id.xy]=old;return;}
    float3 D;float spec,F;waterLighting(id.xy,field,D,spec,F);
    precise float3 b=linearRGB(old.rgb);
    precise float3 result=(1-field.a)*b+field.a*((1-F)*(.75*b+.25*D)+F*spec);
    Output[id.xy]=float4(displayRGB(result)/255,old.a);
}
[numthreads(8,8,1)]
void WaterMaterial(uint3 id:SV_DispatchThreadID){
    if(id.x>=width||id.y>=height)return;
    int2 at=id.xy+int2(offsetX,offsetY);float4 field=Material.Load(int3(at,0));
    if(field.a==0){Output[at]=float4(0,0,0,1);return;}
    float3 D;float spec,F;waterLighting(id.xy,field,D,spec,F);
    precise float3 add=field.a*((1-F)*.25*D+F*spec);
    precise float transmission=1-field.a+field.a*(1-F)*.75;
    Output[at]=float4(add,transmission);
}
[numthreads(8,8,1)]
void Leaf(uint3 id:SV_DispatchThreadID){
    if(id.x>=width||id.y>=height)return;
    float4 color;
    if(reserved==2){
        int2 source=id.xy;source.y=(int)floor(id.y+.5-18-Glow.Load(int3(id.x,0,0)).r);
        float4 baseline=source.y>=0&&source.y<height-36?Background.Load(int3(source,0)):float4(0,0,0,0);
        color=baseline;
        if(tex(id.xy,5,true).a>0){
            float ndl,att;
            float3 difference=radiance(id.xy,true,true,ndl,att)-radiance(id.xy,true,false,ndl,att);
            color=float4(displayRGB(linearRGB(baseline.rgb)+difference)/255,baseline.a);
        }
    }else color=lit(id.xy,true,true);
    Output[id.xy+uint2(offsetX,offsetY)]=color;
}
