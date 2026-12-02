#pragma once
#include <tuple>
// Exact scalar reference arithmetic moved across the Python/C boundary in bounded batches.
EXPORT int cpu_vfx_particle(const unsigned char* background,unsigned char* output,UINT width,UINT height,
 int left,int top,const double* p,UINT np,const unsigned char* medium,UINT mw,UINT mh,double mx,double my,
 const unsigned char* protect,UINT pw,UINT ph){
 try{
  if(!background||!output||!p||np!=15||!medium||!mw||!mh||width>64||height>64||!width||!height||p[2]<=0||p[3]<=0)throw std::runtime_error("Invalid VFX particle buffers");
  for(UINT i=0;i<np;i++)if(!std::isfinite(p[i]))throw std::runtime_error("Nonfinite VFX material");
  if(p[4]<0||p[4]>1)throw std::runtime_error("Invalid VFX opacity");
  struct Tables{double linear[256];unsigned char display[4096];Tables(){
   for(int i=0;i<256;i++){double v=i/255.;linear[i]=v<=.04045?v/12.92:std::pow((v+.055)/1.055,2.4);}
   for(int i=0;i<4096;i++){double v=i/4095.;display[i]=(unsigned char)std::clamp(std::floor((v<=.0031308?v*12.92:1.055*std::pow(v,1/2.4)-.055)*255+.5),0.,255.);}
  }};static const Tables table;
  memcpy(output,background,size_t(width)*height*4);
  for(UINT y=0;y<height;y++)for(UINT x=0;x<width;x++){
   double px=double(left)+x,py=double(top)+y,dx=(px+.5-p[0])/p[2],dy=(py+.5-p[1])/p[3],rho=dx*dx+dy*dy;
   if(!std::isfinite(rho))throw std::runtime_error("VFX coverage overflow");
   if(rho>1)continue;
   double mediumX=std::floor(p[5]+px+.5-p[0]-mx),mediumY=std::floor(p[6]+py+.5-p[1]-my);
   if(!std::isfinite(mediumX)||!std::isfinite(mediumY))throw std::runtime_error("VFX medium coordinate overflow");
   if(mediumX<0||mediumY<0||mediumX>=double(mw)||mediumY>=double(mh))continue;
   UINT ix=(UINT)mediumX,iy=(UINT)mediumY;
   if(!medium[size_t(iy)*mw+ix])continue;
   if(protect&&px>=0&&py>=0&&px<pw&&py<ph&&protect[size_t(py)*pw+size_t(px)])continue;
   double coverage=p[14]?std::pow(std::max(0.,1-rho),2):1.;
   double alpha=std::floor(255*coverage*p[4]+.5)/255.;
   if(!std::isfinite(alpha))throw std::runtime_error("VFX alpha overflow");
   double lx=p[7]-px,ly=p[8]-py,d2=lx*lx+ly*ly+116*116;
   double diffuse=p[10]+p[9]*1.32/(1+d2/32000)*116/std::sqrt(d2)*.88;
   if(!std::isfinite(d2)||!std::isfinite(diffuse))throw std::runtime_error("VFX lighting overflow");
   size_t i=(size_t(y)*width+x)*4;
   for(int c=0;c<3;c++){
    double v=(1-alpha)*table.linear[output[i+c]]+alpha*p[11+c]*diffuse;
    if(!std::isfinite(v))throw std::runtime_error("VFX radiance overflow");
    int index=(int)std::floor(std::clamp(v,0.,1.)*4095+.5);output[i+c]=table.display[index];
   }
  }return 1;
 }catch(const std::exception& e){error=e.what();return 0;}
}
EXPORT int cpu_vfx_pose(const float* a,const float* b,UINT count,UINT stride,double u,const double* transform,double* output){
 try{
  if(!a||!b||!transform||!output||!count||count>250000||(stride!=2&&stride!=6)||!std::isfinite(u)||u<0||u>1)throw std::runtime_error("Invalid VFX pose");
  for(UINT i=0;i<6;i++)if(!std::isfinite(transform[i]))throw std::runtime_error("Nonfinite VFX transform");
  for(UINT i=0;i<count;i++)for(int axis=0;axis<2;axis++){
   double v=transform[axis]+double(a[i*stride+axis])+(double(b[i*stride+axis])-double(a[i*stride+axis]))*u-transform[2+axis]-transform[4+axis];
   if(!std::isfinite(v))throw std::runtime_error("Nonfinite VFX pose");output[i*2+axis]=v;
  }return 1;
 }catch(const std::exception& e){error=e.what();return 0;}
}
EXPORT int cpu_vfx_crossings(const double* a,const double* b,UINT count,const UINT* indices,UINT indexN,double waterY,double lo,double hi,double* out){
 try{
  if(!a||!b||!out||!count||count>250000||indexN>1500000||indexN%3||(indexN&&!indices)||!std::isfinite(waterY)||!std::isfinite(lo)||!std::isfinite(hi)||lo>=hi)throw std::runtime_error("Invalid VFX crossing");
  std::fill(out,out+18,0.);out[0]=out[2]=INFINITY;out[1]=out[3]=-INFINITY;out[4]=out[8]=out[12]=out[14]=INFINITY;out[13]=-INFINITY;
  double airLo=0.,airHi=1.;
  for(UINT i=0;i<count;i++){
   double ay=a[i*2+1],by=b[i*2+1],dy=by-ay;
   if(!std::isfinite(ay)||!std::isfinite(by))throw std::runtime_error("Nonfinite VFX trajectory");
   if(dy<0)airLo=std::max(airLo,(waterY-ay)/dy);else if(dy>0)airHi=std::min(airHi,(waterY-ay)/dy);else if(ay>=waterY)airHi=-INFINITY;
  }
  if(airLo<airHi){out[12]=airLo;out[13]=airHi;}
  auto accept=[&](double u,double x,double vx,double vy){
   if(!std::isfinite(u)||!std::isfinite(x)||!std::isfinite(vx)||!std::isfinite(vy))throw std::runtime_error("Nonfinite VFX crossing result");
   if(u<=0||u>1||x<lo||x>hi||vy==0)return;int j=vy<0?4:8;
   if(std::make_tuple(u,x,vx,vy)<std::make_tuple(out[j],out[j+1],out[j+2],out[j+3])){out[j]=u;out[j+1]=x;out[j+2]=vx;out[j+3]=vy;}
   if(vy>0&&out[12]<out[13]&&u>out[12]&&std::make_tuple(u,x,vx,vy)<std::make_tuple(out[14],out[15],out[16],out[17])){out[14]=u;out[15]=x;out[16]=vx;out[17]=vy;}
  };
  for(UINT i=0;i<count;i++){
   double ax=a[i*2],ay=a[i*2+1],bx=b[i*2],by=b[i*2+1];
   if(!std::isfinite(ax)||!std::isfinite(ay)||!std::isfinite(bx)||!std::isfinite(by))throw std::runtime_error("Nonfinite VFX trajectory");
   out[0]=std::min(out[0],ay);out[1]=std::max(out[1],ay);out[2]=std::min(out[2],by);out[3]=std::max(out[3],by);
   if(ay==by)continue;double u=(waterY-ay)/(by-ay),x=ax+(bx-ax)*u;
   accept(u,x,(bx-ax)*120,(by-ay)*120);
  }
  // Linear vertex trajectories cannot reach the water when both complete poses lie on one side.
  if(std::min(out[0],out[2])>waterY||std::max(out[1],out[3])<waterY)return 1;
  auto cross=[](double x,double y,double xx,double yy){return x*yy-y*xx;};
  for(UINT i=0;i<indexN;i+=3)for(UINT edge=0;edge<3;edge++){
   UINT ia=indices[i+edge],ib=indices[i+(edge+1)%3];if(ia>=count||ib>=count)throw std::runtime_error("VFX mesh index out of range");
   if(ia>ib)std::swap(ia,ib);
   double ax=a[ia*2],ay=a[ia*2+1],bx=a[ib*2],by=a[ib*2+1],dax=b[ia*2]-ax,day=b[ia*2+1]-ay,dbx=b[ib*2]-bx,dby=b[ib*2+1]-by;
   for(double x:{lo,hi}){
    double aa=cross(dax,day,dbx,dby),bb=cross(dax,day,bx-x,by-waterY)+cross(ax-x,ay-waterY,dbx,dby),cc=cross(ax-x,ay-waterY,bx-x,by-waterY);
    if(!std::isfinite(aa)||!std::isfinite(bb)||!std::isfinite(cc))throw std::runtime_error("VFX mesh arithmetic overflow");
    double roots[2];UINT n=0;
    if(aa==0){if(bb!=0)roots[n++]=-cc/bb;}
    else{double disc=bb*bb-4*aa*cc;if(!std::isfinite(disc))throw std::runtime_error("VFX mesh discriminant overflow");if(disc<0)continue;
     double q=-.5*(bb+std::copysign(std::sqrt(disc),bb));if(q==0)roots[n++]=-bb/(2*aa);else{roots[n++]=q/aa;roots[n++]=cc/q;}}
    for(UINT j=0;j<n;j++){double u=roots[j];if(u<=0||u>1)continue;
     double px=ax+u*dax,py=ay+u*day,ex=bx+u*dbx-px,ey=by+u*dby-py,len=ex*ex+ey*ey;if(len<=1e-24)continue;
     double v=((x-px)*ex+(waterY-py)*ey)/len;
     if(v>=-1e-9&&v<=1+1e-9){v=std::clamp(v,0.,1.);accept(u,x,((1-v)*dax+v*dbx)*120,((1-v)*day+v*dby)*120);}
    }
   }
  }return 1;
 }catch(const std::exception& e){error=e.what();return 0;}
}

// Position stage matches cpu_rig_skin exactly; contact never needs face-angle normals.
EXPORT int cpu_vfx_skin_xy(const float* bind,UINT sourceN,const uint16_t* bones,const uint16_t* weights,UINT boneN,
 const float* coeff,UINT coeffN,const UINT* mapping,UINT vertexN,const int16_t* residual,UINT residualN,float* out,UINT outN){
 try{
  if(!bind||!sourceN||sourceN>250000||!bones||!weights||!boneN||boneN>256||!coeff||coeffN!=boneN*12||!mapping||!vertexN||vertexN>250000||
     (residualN&&(!residual||residualN!=sourceN*3))||!out||outN!=vertexN*2)throw std::runtime_error("Invalid VFX skin buffers");
  for(UINT i=0;i<coeffN;i++)if(!std::isfinite(coeff[i]))throw std::runtime_error("Nonfinite weighted 2D transform");
  std::vector<float> p(sourceN*3);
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
  for(UINT v=0;v<vertexN;v++){UINT source=mapping[v];if(source>=sourceN)throw std::runtime_error("Weighted 2D seam vertex out of bounds");out[v*2]=p[source*3];out[v*2+1]=p[source*3+1];}
  return 1;
 }catch(const std::exception& e){error=e.what();return 0;}
}
