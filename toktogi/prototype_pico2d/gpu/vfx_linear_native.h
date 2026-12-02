#pragma once
// Background-independent half of cpu_vfx_particle; retain its double arithmetic order.
EXPORT int cpu_vfx_linear(double* output,UINT outputN,UINT width,UINT height,int left,int top,
 const double* p,UINT np,const unsigned char* medium,UINT mw,UINT mh,UINT mediumN,double mx,double my,
 const unsigned char* protect,UINT pw,UINT ph,UINT protectN){
 try{
  if(!output||!p||np!=15||!width||!height||width>64||height>64||outputN!=size_t(width)*height*4||
     left < -1000000||left>1000000||top < -1000000||top>1000000||!medium||!mw||!mh||
     size_t(mw)*mh>2*1024*1024||mediumN!=size_t(mw)*mh||!std::isfinite(mx)||!std::isfinite(my))
      throw std::runtime_error("Invalid VFX linear buffers");
  if(protect?(!pw||!ph||size_t(pw)*ph>4*1024*1024||protectN!=size_t(pw)*ph):(pw||ph||protectN))
      throw std::runtime_error("Invalid VFX linear protection");
  for(UINT i=0;i<np;i++)if(!std::isfinite(p[i]))throw std::runtime_error("Nonfinite VFX linear material");
  if(p[2]<=0||p[3]<=0||p[4]<0||p[4]>1||(p[14]!=0&&p[14]!=1))
      throw std::runtime_error("Invalid VFX linear material");
  std::vector<double> values(outputN,0.);
  for(UINT y=0;y<height;y++)for(UINT x=0;x<width;x++){
   size_t i=(size_t(y)*width+x)*4;values[i]=1.;
   double px=double(left)+x,py=double(top)+y,dx=(px+.5-p[0])/p[2],dy=(py+.5-p[1])/p[3],rho=dx*dx+dy*dy;
   if(!std::isfinite(rho))throw std::runtime_error("VFX coverage overflow");
   if(rho>1)continue;
   double mediumX=std::floor(p[5]+px+.5-p[0]-mx),mediumY=std::floor(p[6]+py+.5-p[1]-my);
   if(!std::isfinite(mediumX)||!std::isfinite(mediumY))throw std::runtime_error("VFX medium coordinate overflow");
   if(mediumX<0||mediumY<0||mediumX>=double(mw)||mediumY>=double(mh))continue;
   UINT ix=UINT(mediumX),iy=UINT(mediumY);
   if(!medium[size_t(iy)*mw+ix])continue;
   if(protect&&px>=0&&py>=0&&px<pw&&py<ph&&protect[size_t(py)*pw+size_t(px)])continue;
   double coverage=p[14]?std::pow(std::max(0.,1-rho),2):1.;
   double alpha=std::floor(255*coverage*p[4]+.5)/255.;
   if(!std::isfinite(alpha))throw std::runtime_error("VFX alpha overflow");
   double lx=p[7]-px,ly=p[8]-py,d2=lx*lx+ly*ly+116*116;
   double diffuse=p[10]+p[9]*1.32/(1+d2/32000)*116/std::sqrt(d2)*.88;
   if(!std::isfinite(d2)||!std::isfinite(diffuse))throw std::runtime_error("VFX lighting overflow");
   values[i]=1-alpha;
   for(int c=0;c<3;c++){
    values[i+1+c]=alpha*p[11+c]*diffuse;
    if(!std::isfinite(values[i+1+c]))throw std::runtime_error("VFX radiance overflow");
   }
  }
  memcpy(output,values.data(),values.size()*sizeof(double));return 1;
 }catch(const std::exception& e){error=e.what();return 0;}
}
