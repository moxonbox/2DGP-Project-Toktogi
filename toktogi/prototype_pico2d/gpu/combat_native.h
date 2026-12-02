#pragma once
// Two-coordinate CPython 3.13 vector_norm adaptation (PSF-2.0):
// https://github.com/python/cpython/blob/v3.13.15/Modules/mathmodule.c
// See PYTHON_math_LICENSE.txt. Scalar round points match Python's binary64 operations.
#ifdef _MSC_VER
#pragma float_control(precise, on, push)
#pragma fp_contract(off)
#endif
namespace combat_detail {
using core_hurt_detail::add;using core_hurt_detail::sub;using core_hurt_detail::mul;using core_hurt_detail::div;
inline double norm(double x,double y){
    x=std::fabs(x);y=std::fabs(y);
    if(std::isinf(x)||std::isinf(y))return std::numeric_limits<double>::infinity();
    if(std::isnan(x)||std::isnan(y))return std::numeric_limits<double>::quiet_NaN();
    double maximum=std::max(x,y);
    if(!std::isfinite(maximum)||maximum==0.)return maximum;
    int exponent;std::frexp(maximum,&exponent);
    if(exponent < -1023)return mul(std::numeric_limits<double>::min(),norm(div(x,std::numeric_limits<double>::min()),div(y,std::numeric_limits<double>::min())));
    double scale=std::ldexp(1.,-exponent),total=1.,fraction=0.,lost=0.;
    auto accumulate=[&](double a,double b){
        double product=mul(a,b),error=std::fma(a,b,-product),next=add(total,product);
        lost=add(lost,add(sub(total,next),product));fraction=add(fraction,error);total=next;
    };
    double sx=mul(x,scale),sy=mul(y,scale);accumulate(sx,sx);accumulate(sy,sy);
    double h=std::sqrt(add(sub(total,1.),add(fraction,lost)));accumulate(-h,h);
    double correction=add(sub(total,1.),add(fraction,lost));h=add(h,div(correction,mul(2.,h)));
    return div(h,scale);
}
inline double mix(double a,double b,double u){return add(a,mul(sub(b,a),u));}
}
EXPORT double cpu_combat_hypot(double x,double y){return combat_detail::norm(x,y);}
EXPORT int cpu_combat_capsule(const double* v,UINT count,double* result){
    try{
        using namespace combat_detail;
        if(!v||count!=16||!result||reinterpret_cast<uintptr_t>(v)%alignof(double)||reinterpret_cast<uintptr_t>(result)%alignof(double))throw std::runtime_error("Invalid continuous combat input");
        for(UINT i=0;i<count;i++)if(!std::isfinite(v[i]))throw std::runtime_error("Nonfinite continuous combat input");
        if(v[12]<0||v[13]<0||v[14]<0||v[15]<0)throw std::runtime_error("Invalid continuous combat radius/speed");
        double u=0.;
        for(UINT iteration=0;iteration<512;iteration++){
            double ax=mix(v[4],v[8],u),ay=mix(v[5],v[9],u),bx=mix(v[6],v[10],u),by=mix(v[7],v[11],u);
            double px=mix(v[0],v[2],u),py=mix(v[1],v[3],u),dx=sub(bx,ax),dy=sub(by,ay);
            double denominator=add(mul(dx,dx),mul(dy,dy));
            double t=denominator?std::max(0.,std::min(1.,div(add(mul(sub(px,ax),dx),mul(sub(py,ay),dy)),denominator))):0.;
            double distance=norm(sub(sub(px,ax),mul(t,dx)),sub(sub(py,ay),mul(t,dy)));
            double gap=sub(sub(distance,add(v[12],mul(sub(v[13],v[12]),u))),v[14]);
            if(gap<=1e-4){*result=u;return 1;}
            if(v[15]==0.)return 2;
            double next=add(u,div(gap,v[15]));if(next>1.)return 2;u=next;
        }
        return -1;
    }catch(const std::exception& e){error=e.what();return 0;}
}
#ifdef _MSC_VER
#pragma float_control(pop)
#endif
