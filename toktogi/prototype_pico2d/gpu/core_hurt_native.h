#pragma once
#include <cstdint>
#include <limits>
#include <vector>
#include <cmath>
#include <cstring>
#include <stdexcept>
static_assert(sizeof(UINT)==4 && sizeof(float)==4 && sizeof(double)==8,"Core Hurt ABI width mismatch");
// Included after EXPORT/error declarations in native.cpp. No graphics device is used.
// CPython 3.13 float sum uses Neumaier correction; scalar operation order is intentional.
#ifdef _MSC_VER
#pragma float_control(precise, on, push)
#pragma fp_contract(off)
#endif
namespace core_hurt_detail {
inline double add(double a,double b){volatile double v=a+b;return v;}
inline double sub(double a,double b){volatile double v=a-b;return v;}
inline double mul(double a,double b){volatile double v=a*b;return v;}
inline double div(double a,double b){volatile double v=a/b;return v;}
inline double square(double a){volatile double exponent=2.;return std::pow(a,exponent);}
struct Sum {
 double total=0.,correction=0.;
 void push(double x){
  double next=add(total,x);
  double lost=std::fabs(total)>=std::fabs(x)?add(sub(total,next),x):add(sub(x,next),total);
  correction=add(correction,lost);total=next;
 }
 double value()const{return correction!=0.&&std::isfinite(correction)?add(total,correction):total;}
};
inline bool aligned(const void* p,size_t alignment){return p&&reinterpret_cast<uintptr_t>(p)%alignment==0;}
}
// A sufficient domain only: false must use the original eager skin/error path.
// |bind|,|coefficient|<=1e4 bounds each four-influence float result below 1.3e9,
// including every signed-int16 residual. No endpoint calculation or output mutation.
EXPORT int cpu_core_hurt_can_defer(const float* bind,UINT bindN,const uint16_t* bones,UINT bonesN,
 const uint16_t* weights,UINT weightsN,UINT boneN,const float* a,UINT aN,const float* b,UINT bN,
 const UINT* mapping,UINT mappingN,const int16_t* residualA,UINT residualAN,const int16_t* residualB,UINT residualBN,
 const UINT* members,UINT memberN,const UINT* offsets,UINT offsetN){
 using core_hurt_detail::aligned;
 if(!aligned(bind,alignof(float))||!bindN||bindN%3||bindN>750000||!boneN||boneN>256||
    !aligned(bones,alignof(uint16_t))||!aligned(weights,alignof(uint16_t))||bonesN!=bindN/3*4||weightsN!=bonesN||
    !aligned(a,alignof(float))||!aligned(b,alignof(float))||aN!=boneN*12||bN!=aN||
    !aligned(mapping,alignof(UINT))||!mappingN||mappingN>100000||
    (residualAN&&(residualAN!=bindN||!aligned(residualA,alignof(int16_t))))||
    (residualBN&&(residualBN!=bindN||!aligned(residualB,alignof(int16_t))))||
    !aligned(members,alignof(UINT))||!memberN||memberN>2000000||
    !aligned(offsets,alignof(UINT))||offsetN<2||offsetN>49)return 0;
 const UINT sourceN=bindN/3;
 for(UINT i=0;i<bindN;i++)if(!std::isfinite(bind[i])||std::fabs(bind[i])>10000.f)return 0;
 for(UINT i=0;i<aN;i++)if(!std::isfinite(a[i])||!std::isfinite(b[i])||std::fabs(a[i])>10000.f||std::fabs(b[i])>10000.f)return 0;
 for(UINT v=0;v<sourceN;v++){
  UINT total=0;
  for(UINT j=0;j<4;j++){
   UINT weight=weights[v*4+j];total+=weight;
   if(weight&&bones[v*4+j]>=boneN)return 0;
  }
  if(total!=65535)return 0;
 }
 for(UINT i=0;i<mappingN;i++)if(mapping[i]>=sourceN)return 0;
 if(offsets[0]||offsets[offsetN-1]!=memberN)return 0;
 for(UINT i=1;i<offsetN;i++)if(offsets[i]<=offsets[i-1]||offsets[i]>memberN)return 0;
 for(UINT i=0;i<memberN;i++)if(members[i]>=mappingN)return 0;
 return 1;
}
EXPORT int cpu_core_hurt_fit(const float* first,UINT firstN,const float* second,UINT secondN,double u,
 const UINT* members,UINT memberN,const UINT* offsets,UINT offsetN,double* output,UINT outputN){
 try{
  using namespace core_hurt_detail;
  if(!aligned(first,alignof(float))||!aligned(second,alignof(float))||!aligned(members,alignof(UINT))||
     !aligned(offsets,alignof(UINT))||!aligned(output,alignof(double))||firstN<2||firstN>200000||firstN%2||secondN!=firstN||
     !std::isfinite(u)||u<0||u>1||!memberN||memberN>2000000||offsetN<2||offsetN>49||outputN!=(offsetN-1)*5)
   throw std::runtime_error("Invalid core Hurt buffers");
  if(offsets[0]!=0||offsets[offsetN-1]!=memberN)throw std::runtime_error("Invalid core Hurt groups");
  for(UINT g=1;g<offsetN;g++)if(offsets[g]<=offsets[g-1]||offsets[g]>memberN)throw std::runtime_error("Empty/invalid core Hurt group");
  for(UINT i=0;i<memberN;i++)if(members[i]>=firstN/2)throw std::runtime_error("Core Hurt member out of range");
  std::vector<double> xy(firstN);
  for(UINT i=0;i<firstN;i++){
   if(!std::isfinite(first[i])||!std::isfinite(second[i]))throw std::runtime_error("Nonfinite core Hurt input");
   xy[i]=add(double(first[i]),mul(sub(double(second[i]),double(first[i])),u));
   if(!std::isfinite(xy[i]))throw std::runtime_error("Core Hurt interpolation overflow");
  }
  std::vector<double> result(outputN);
  for(UINT g=0;g+1<offsetN;g++){
   UINT begin=offsets[g],end=offsets[g+1],n=end-begin;Sum sumX,sumY;
   for(UINT k=begin;k<end;k++){UINT v=members[k];sumX.push(xy[v*2]);sumY.push(xy[v*2+1]);}
   double cx=div(sumX.value(),double(n)),cy=div(sumY.value(),double(n));Sum sumXX,sumYY,sumXY;
   for(UINT k=begin;k<end;k++){
    UINT v=members[k];double x=sub(xy[v*2],cx),y=sub(xy[v*2+1],cy);
    sumXX.push(square(x));sumYY.push(square(y));sumXY.push(mul(x,y));
   }
   double angle=mul(.5,std::atan2(mul(2.,sumXY.value()),sub(sumXX.value(),sumYY.value())));
   double dx=std::cos(angle),dy=std::sin(angle),radius=0.;std::vector<double> along(n),across(n);
   for(UINT k=0;k<n;k++){
    UINT v=members[begin+k];double x=sub(xy[v*2],cx),y=sub(xy[v*2+1],cy);
    along[k]=add(mul(x,dx),mul(y,dy));across[k]=add(mul(-x,dy),mul(y,dx));
    double width=std::fabs(across[k]);if(width>radius)radius=width;
   }
   double lo=0.,hi=0.;
   for(UINT k=0;k<n;k++){
    double radicand=sub(mul(radius,radius),mul(across[k],across[k]));
    double reach=std::sqrt(radicand>0.?radicand:0.);
    double low=add(along[k],reach),high=sub(along[k],reach);
    if(k==0||low<lo)lo=low;if(k==0||high>hi)hi=high;
   }
   if(hi<lo){double middle=div(add(lo,hi),2.);lo=middle;hi=middle;}
   double ax=add(cx,mul(dx,lo)),ay=add(cy,mul(dy,lo));
   double bx=add(cx,mul(dx,hi)),by=add(cy,mul(dy,hi));
   if(ax==bx&&ay==by)bx=add(bx,.0001);
   size_t j=size_t(g)*5;result[j]=ax;result[j+1]=ay;result[j+2]=bx;result[j+3]=by;result[j+4]=add(radius,1.);
   for(size_t k=j;k<j+5;k++)if(!std::isfinite(result[k]))throw std::runtime_error("Core Hurt output overflow");
  }
  // Failure leaves the caller's output unchanged, including malformed later groups.
  std::memcpy(output,result.data(),size_t(outputN)*sizeof(double));return 1;
 }catch(const std::exception& e){error=e.what();return 0;}
}
#ifdef _MSC_VER
#pragma float_control(pop)
#endif
