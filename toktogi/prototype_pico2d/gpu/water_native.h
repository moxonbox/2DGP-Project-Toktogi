// Certified interior loop only. Geometry, boundary/penetration and contact construction stay Python-owned.
// The compensated two-norm follows CPython 3.13 mathmodule.c, PSF-2.0 (see water_math_LICENSE.txt).
#include <cmath>
#include <algorithm>
#include <limits>
#pragma float_control(precise,on,push)
#pragma fp_contract(off)
static double surface_norm_exact(double x,double y){
    x=std::abs(x);y=std::abs(y);double largest=std::max(x,y);
    if(!std::isfinite(largest)||largest==0.)return largest;
    int e;std::frexp(largest,&e);
    if(e < -1023){double d=std::numeric_limits<double>::min();return d*surface_norm_exact(x/d,y/d);}
    double scale=std::ldexp(1.,-e),sum=1.,products=0.,additions=0.;
    for(double input:{x,y}){
        double a=input*scale,hi=a*a,low=std::fma(a,a,-hi),next=sum+hi;
        additions+=(sum-next)+hi;products+=low;sum=next;
    }
    double root=std::sqrt((sum-1.)+(products+additions));
    double square=-root*root,tail=std::fma(-root,root,-square),next=sum+square;
    additions+=(sum-next)+square;products+=tail;sum=next;
    double error=(sum-1.)+(products+additions);
    root+=error/(2.*root);return root/scale;
}
static void surface_center_exact(const double* p,double x,double z,double t,double* out){
    double y=p[2]+p[3]*(x-(p[0]+p[1])/2.),s=p[3],w=(p[1]-p[0])/2.;
    for(int j=0;j<3;j++){
        double a=p[4+j]*(1.-t)+p[7+j]*t;
        if(a==0.)continue;
        double u=(x-(p[0]+2.*w*(.25+.25*j)))/w;
        if(std::abs(u)<1.){y+=a*std::pow(1.-u*u,2.);s-=a*4.*u*(1.-u*u)/w;}
    }
    double inv=std::pow(1.+s*s,-.5);
    out[0]=x+(s*inv)*z;out[1]=y+(-inv)*z;
}
EXPORT double cpu_surface_norm2(double x,double y){return surface_norm_exact(x,y);}
EXPORT int cpu_surface_loop(const double* p,unsigned count,double x,double z,double ds,double t0,double t,unsigned steps,double* out,unsigned n){
    if(!p||count!=10||!out||n!=2||steps<1||steps>256||!std::isfinite(x)||!std::isfinite(z)||!std::isfinite(ds)||!std::isfinite(t0)||!std::isfinite(t)||t0<0||t0>t||t>1)return 0;
    for(unsigned j=0;j<count;j++)if(!std::isfinite(p[j]))return 0;
    if(p[0]>=p[1]||x<p[0]||x>p[1])return 0;
    double at=t0;
    for(unsigned i=0;i<steps;i++){
        double u0=double(i)/steps,u1=double(i+1)/steps,tm=t0+(t-t0)*(u0+u1)/2.;
        double a[2],b[2];surface_center_exact(p,x,z,tm,a);
        double x2=x+.001<=p[1]?x+.001:x-.001;surface_center_exact(p,x2,z,tm,b);
        double metric=std::max(.1,surface_norm_exact(b[0]-a[0],b[1]-a[1])/std::abs(x2-x));
        double nx=std::max(p[0],std::min(p[1],x+ds/steps/metric));
        if(!std::isfinite(nx))return 0;
        if(nx==x&&ds!=0.)return 2; // Keep the authored bisection path for lack of representable progress.
        x=nx;at=t0+(t-t0)*u1;
    }
    out[0]=x;out[1]=at;return 1;
}
#pragma float_control(pop)
