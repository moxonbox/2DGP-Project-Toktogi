// Typed immediate Canvas. Integer composition/Bloom follows reference/rig_scene.hlsl.
StructuredBuffer<uint> Upload:register(t0);
Texture2D<float4> Color:register(t1);
Texture2D<float4> Glow:register(t2);
StructuredBuffer<float> BloomLinear:register(t3);
StructuredBuffer<uint> BloomDisplay:register(t4);
StructuredBuffer<double> LinearDouble:register(t5);
StructuredBuffer<uint> DisplayDouble:register(t6);
StructuredBuffer<double4> Coeff:register(t7);
StructuredBuffer<uint> ReadyCanvas:register(t8);
RWStructuredBuffer<uint> Canvas:register(u0);
RWTexture2D<float4> TransferOutput:register(u1);
cbuffer CanvasParams:register(b0){
    uint canvasW,canvasH,mode,hasGlow;
    int originX,originY,scale,waterY;
    int left,top,regionW,regionH;
    int sourceX,sourceY,sourceW,sourceH;
    uint opacity,binaryAlpha,addR,addG;
    uint addB,clearPixel,reserved0,reserved1;
    int4 colorRect;
    int4 glowRect;
    uint2 tintBits;uint tintColour,fxOpacity;
    uint4 fxReserved;
};
uint div255(uint v){return ((v>>8)+v)>>8;}
uint4 unpackRGBA(uint p){return uint4(p&255,(p>>8)&255,(p>>16)&255,p>>24);}
uint packRGBA(uint4 p){return p.r|(p.g<<8)|(p.b<<16)|(p.a<<24);}
uint4 over(uint4 old,uint4 source){
    uint sa=source.a;if(sa==255)return source;if(sa==0)return old;
    uint blend=old.a*(255-sa),alpha=sa*255+blend;
    uint coefficient=sa*255*255*128/alpha,other=255*128-coefficient;
    uint4 result;
    [unroll]for(uint c=0;c<3;c++)result[c]=div255(source[c]*coefficient+old[c]*other+(128<<7))>>7;
    result.a=div255(alpha+128);return result;
}
bool atPixel(uint2 id,out int2 p){p=int2(id)+int2(left,top);return id.x<uint(regionW)&&id.y<uint(regionH)&&all(p>=0)&&p.x<int(canvasW)&&p.y<int(canvasH);}
uint glowChannel(uint old,float e){
    if(!isfinite(e)||e<0){InterlockedOr(Canvas[canvasW*canvasH],1u);return old;}
    if(e==0)return old;
    precise float product=.65f*e;
    precise float value=BloomLinear[old]+product;
    precise float clipped=min(1.f,max(0.f,value));
    precise float quantized=clipped*4095.f;
    uint index=uint(floor(quantized+.5f));return max(old,BloomDisplay[index]);
}
uint linearChannel(uint old,double T,double add){
    precise double product=LinearDouble[old]*T;
    precise double value=product+add;
    if(value<0.0)value=0.0;if(value>1.0)value=1.0;
    precise double quantized=value*4095.0;
    precise double rounded=quantized+0.5;
    return DisplayDouble[(uint)rounded];
}
uint4 presentation(uint4 source){
    double k=asdouble(tintBits.x,tintBits.y);
    if(k>0.0){uint3 colour=uint3(tintColour&255,(tintColour>>8)&255,(tintColour>>16)&255);
        source.rgb=uint3(linearChannel(source.r,1.0-k,LinearDouble[colour.r]*k),linearChannel(source.g,1.0-k,LinearDouble[colour.g]*k),linearChannel(source.b,1.0-k,LinearDouble[colour.b]*k));}
    source.a=(source.a*fxOpacity+127)/255;return source;
}
[numthreads(8,8,1)]void Clear(uint3 id:SV_DispatchThreadID){
    if(id.x<canvasW&&id.y<canvasH)Canvas[id.y*canvasW+id.x]=clearPixel;
    if(id.x==0&&id.y==0)Canvas[canvasW*canvasH]=0;
}
[numthreads(8,8,1)]void RGBA(uint3 id:SV_DispatchThreadID){
    int2 p;if(!atPixel(id.xy,p))return;
    int2 local=(p-int2(originX,originY))/scale;
    if(any(p<int2(originX,originY))||local.x>=sourceW||local.y>=sourceH)return;
    uint4 source;
    if(mode&4)source=uint4(floor(Color.Load(int3(local+int2(sourceX,sourceY),0))*255.+.5));
    else source=unpackRGBA(Upload[local.y*sourceW+local.x]);
    source.rgb=min(source.rgb+uint3(addR,addG,addB),255);
    source=presentation(source);
    if((mode&1)&&binaryAlpha&&source.a==0)return;
    uint index=p.y*canvasW+p.x;
    Canvas[index]=packRGBA((mode&1)?source:over(unpackRGBA(Canvas[index]),source));
}
[numthreads(8,8,1)]void LinearCPU(uint3 id:SV_DispatchThreadID){
    int2 p;if(!atPixel(id.xy,p))return;
    int2 local=p-int2(originX,originY);double4 v=Coeff[local.y*sourceW+local.x];
    uint index=p.y*canvasW+p.x;uint4 old=unpackRGBA(Canvas[index]);
    old.rgb=uint3(linearChannel(old.r,v.x,v.y),linearChannel(old.g,v.x,v.z),linearChannel(old.b,v.x,v.w));
    Canvas[index]=packRGBA(old);
}
[numthreads(8,8,1)]void LinearGPU(uint3 id:SV_DispatchThreadID){
    int2 p;if(!atPixel(id.xy,p))return;
    int2 local=p-int2(originX,originY)+int2(sourceX,sourceY);float4 v=Color.Load(int3(local,0));
    if(any(!isfinite(v))){InterlockedOr(Canvas[canvasW*canvasH],2u);return;}
    uint index=p.y*canvasW+p.x;uint4 old=unpackRGBA(Canvas[index]);
    old.rgb=uint3(linearChannel(old.r,(double)v.a,(double)v.r),linearChannel(old.g,(double)v.a,(double)v.g),linearChannel(old.b,(double)v.a,(double)v.b));
    Canvas[index]=packRGBA(old);
}
[numthreads(8,8,1)]void Visibility(uint3 id:SV_DispatchThreadID){
    int2 p;if(!atPixel(id.xy,p))return;
    int2 local=p-int2(originX,originY);uint maskIndex=local.y*sourceW+local.x;uint mask=(Upload[maskIndex>>2]>>((maskIndex&3)*8))&255u;
    uint index=p.y*canvasW+p.x;uint4 old=unpackRGBA(Canvas[index]);old.rgb=old.rgb*mask/255;Canvas[index]=packRGBA(old);
}
[numthreads(8,8,1)]void Bloom(uint3 id:SV_DispatchThreadID){
    int2 p;if(!atPixel(id.xy,p))return;
    int2 local=(p-int2(originX,originY))/scale+int2(sourceX,sourceY);
    uint index=p.y*canvasW+p.x;uint4 old=unpackRGBA(Canvas[index]);float3 e=Glow.Load(int3(local,0)).rgb;
    old.rgb=uint3(glowChannel(old.r,e.r),glowChannel(old.g,e.g),glowChannel(old.b,e.b));Canvas[index]=packRGBA(old);
}
[numthreads(8,8,1)]void RigPaint(uint3 id:SV_DispatchThreadID){
    int2 p;if(!atPixel(id.xy,p))return;
    uint index=p.y*canvasW+p.x;uint4 old=unpackRGBA(Canvas[index]),result=old;
    int2 local=p-int2(originX,originY);
    if(all(local>=colorRect.xy*scale)&&all(local<colorRect.zw*scale))
        result=over(old,presentation(uint4(floor(Color.Load(int3(local/scale,0))*255.+.5))));
    int2 glowLocal=local+6*scale;
    if(hasGlow&&all(glowLocal>=glowRect.xy*scale)&&all(glowLocal<glowRect.zw*scale)){
        float3 e=Glow.Load(int3(glowLocal/scale,0)).rgb;
        result.rgb=uint3(glowChannel(result.r,e.r),glowChannel(result.g,e.g),glowChannel(result.b,e.b));
    }
    uint mask=p.y>=waterY?opacity:255;
    if(mask!=255){[unroll]for(uint c=0;c<4;c++)result[c]=div255(old[c]*(255-mask)+result[c]*mask+128);}
    Canvas[index]=packRGBA(result);
}
[numthreads(8,8,1)]void Extract(uint3 id:SV_DispatchThreadID){
    if(id.x>=uint(sourceW)||id.y>=uint(sourceH))return;
    uint index=(id.y+uint(originY))*canvasW+id.x+uint(originX);
    TransferOutput[id.xy]=float4(unpackRGBA(ReadyCanvas[index]))/255.;
}
float4 CanvasVS(uint id:SV_VertexID):SV_Position{
    return float4(id==0?float2(-1,-1):id==1?float2(-1,3):float2(3,-1),0,1);
}
float4 CanvasPS(float4 at:SV_Position):SV_Target{
    int2 p=int2(at.xy)-int2(originX,originY);
    int2 size=mode==1?int2(sourceW,sourceH):int2(canvasW,canvasH)*scale;
    if(any(p<0)||any(p>=size))discard;
    int2 local=mode==1?((2*p+1)*int2(canvasW,canvasH)-1)/(2*size):p/scale;
    uint4 value=over(uint4(99,108,112,255),unpackRGBA(ReadyCanvas[local.y*canvasW+local.x]));
    return float4(float3(value.rgb)/255.,1);
}
