#pragma once
#include <cstdint>
#include <cstring>
#include <cmath>
#include <stdexcept>

namespace vfx_random_detail {
constexpr UINT words=624,stateBytes=(words+1)*4;
inline uint32_t load32(const unsigned char* p){
    return uint32_t(p[0])|(uint32_t(p[1])<<8)|(uint32_t(p[2])<<16)|(uint32_t(p[3])<<24);
}
inline void store32(unsigned char* p,uint32_t v){
    for(UINT i=0;i<4;i++)p[i]=static_cast<unsigned char>(v>>(i*8));
}
inline uint32_t next32(uint32_t* state,uint32_t& index){
    constexpr UINT middle=397;
    constexpr uint32_t upper=0x80000000u,lower=0x7fffffffu,matrix=0x9908b0dfu;
    if(index==words){
        UINT i=0;
        for(;i<words-middle;i++){
            uint32_t y=(state[i]&upper)|(state[i+1]&lower);
            state[i]=state[i+middle]^(y>>1)^((y&1u)?matrix:0u);
        }
        for(;i<words-1;i++){
            uint32_t y=(state[i]&upper)|(state[i+1]&lower);
            state[i]=state[i-(words-middle)]^(y>>1)^((y&1u)?matrix:0u);
        }
        uint32_t y=(state[words-1]&upper)|(state[0]&lower);
        state[words-1]=state[middle-1]^(y>>1)^((y&1u)?matrix:0u);
        index=0;
    }
    uint32_t y=state[index++];
    y^=y>>11;y^=(y<<7)&0x9d2c5680u;y^=(y<<15)&0xefc60000u;y^=y>>18;
    return y;
}
}

// The wrapper owns non-overlapping buffers. Publish neither output until all validation succeeds.
EXPORT int cpu_vfx_random(const unsigned char* input,UINT inputBytes,unsigned char* next,UINT nextBytes,
                          UINT count,double* output,UINT outputCount){
    try{
        using namespace vfx_random_detail;
        if(!input||!next||!output||inputBytes!=stateBytes||nextBytes!=stateBytes||!count||count>5||outputCount!=count)
            throw std::runtime_error("Invalid VFX random buffers/count");
        uint32_t index=load32(input+words*4);
        if(index>words)throw std::runtime_error("Invalid VFX random index");
        uint32_t state[words];double samples[5];unsigned char packed[stateBytes];
        for(UINT i=0;i<words;i++)state[i]=load32(input+i*4);
        for(UINT i=0;i<count;i++){
            uint32_t a=next32(state,index)>>5;
            uint32_t b=next32(state,index)>>6;
            samples[i]=(a*67108864.0+b)*(1.0/9007199254740992.0);
            if(!std::isfinite(samples[i])||samples[i]<0.||samples[i]>=1.)
                throw std::runtime_error("Nonfinite VFX random sample");
        }
        for(UINT i=0;i<words;i++)store32(packed+i*4,state[i]);
        store32(packed+words*4,index);
        std::memcpy(next,packed,stateBytes);std::memcpy(output,samples,size_t(count)*sizeof(double));return 1;
    }catch(const std::exception& e){error=e.what();return 0;}
}
