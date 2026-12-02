// GPU-generated 64px proof pattern. No CPU texture upload or staging/readback.
RWTexture2D<float4> PatternOutput:register(u0);
Texture2D<float4> PatternImage:register(t0);
cbuffer PatternParams:register(b0){int4 destination;uint4 dimensions;uint4 clearColor;};
[numthreads(8,8,1)]void PatternCS(uint3 at:SV_DispatchThreadID){
    uint x=at.x,y=at.y;uint alpha[8]={0,1,63,127,128,214,254,255};
    uint4 rgba=uint4((13*x+7*y)%256,(31*x+19*y)%256,(47*x+3*y)%256,alpha[(x+y)%8]);
    PatternOutput[at.xy]=float4(rgba)/255.;
}
float4 PatternVS(uint id:SV_VertexID):SV_Position{
    float2 p=id==0?float2(-1,-1):id==1?float2(-1,3):float2(3,-1);return float4(p,0,1);
}
uint div255(uint v){return ((v>>8)+v)>>8;}
float4 PatternPS(float4 at:SV_Position):SV_Target{
    int2 local=int2(at.xy)-destination.xy;int scale=destination.z;
    if(any(local<0)||local.x>=int(dimensions.x)*scale||local.y>=int(dimensions.y)*scale)discard;
    uint4 source=uint4(floor(PatternImage.Load(int3(local/scale,0))*255.+.5));
    uint3 result=clearColor.rgb;uint sa=source.a;
    if(sa==255)result=source.rgb;
    else if(sa){
        uint blend=255*(255-sa),alpha=sa*255+blend;
        uint coefficient=sa*255*255*128/alpha,other=255*128-coefficient;
        [unroll]for(uint c=0;c<3;c++)result[c]=div255(source[c]*coefficient+clearColor[c]*other+(128<<7))>>7;
    }
    return float4(float3(result)/255.,1);
}
