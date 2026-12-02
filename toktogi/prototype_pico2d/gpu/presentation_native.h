#pragma once
struct PresentationTables {
 double linear[256];unsigned char display[4096];
 PresentationTables(){
  for(int i=0;i<256;i++){double x=i/255.;linear[i]=x<=.04045?x/12.92:std::pow((x+.055)/1.055,2.4);}
  for(int i=0;i<4096;i++){double x=i/4095.;display[i]=(unsigned char)std::clamp(std::floor((x<=.0031308?x*12.92:1.055*std::pow(x,1/2.4)-.055)*255+.5),0.,255.);}
 }
 unsigned char channel(double x)const{return display[(int)std::floor(std::clamp(x,0.,1.)*4095.+.5)];}
};
EXPORT int cpu_presentation_merge(const unsigned char* bg,UINT n,const double* coeff,UINT cn,unsigned char* output,UINT on){
 try{
  if(!bg||!coeff||!output||!n||n>64*64*4||n%4||cn!=n||on!=n)throw std::runtime_error("Invalid presentation merge buffers");
  for(UINT i=0;i<n;i+=4){if(!std::isfinite(coeff[i])||coeff[i]<0||coeff[i]>1)throw std::runtime_error("Invalid transmission");for(int c=1;c<4;c++)if(!std::isfinite(coeff[i+c])||coeff[i+c]<0||coeff[i+c]>1.e6)throw std::runtime_error("Invalid radiance");}
  static const PresentationTables table;std::vector<unsigned char> owned(bg,bg+n);
  for(UINT i=0;i<n;i+=4)for(int c=0;c<3;c++)owned[i+c]=table.channel(table.linear[bg[i+c]]*coeff[i]+coeff[i+c+1]);
  memcpy(output,owned.data(),n);return 1;
 }catch(const std::exception& e){error=e.what();return 0;}
}
EXPORT int cpu_presentation_tint(const unsigned char* source,UINT n,unsigned char* output,UINT on,UINT colour,double k,UINT opacity){
 try{
  if(!source||!output||!n||n>1024*1024||n%4||on!=n||colour>0xffffff||!std::isfinite(k)||k<0||k>.2||opacity>255)throw std::runtime_error("Invalid presentation tint buffers");
  static const PresentationTables table;std::vector<unsigned char> owned(source,source+n);
  for(UINT i=0;i<n;i+=4){if(k>0)for(int c=0;c<3;c++)owned[i+c]=table.channel(table.linear[source[i+c]]*(1-k)+table.linear[(colour>>(c*8))&255]*k);owned[i+3]=(source[i+3]*opacity+127)/255;}
  memcpy(output,owned.data(),n);return 1;
 }catch(const std::exception& e){error=e.what();return 0;}
}
EXPORT int gpu_presentation_snapshot(Engine* engine,Texture* source,uint64_t revision,Texture* target,UINT x,UINT y,UINT w,UINT h){
 try{
  if(!engine||!source||!target||source==target||source->owner!=engine||target->owner!=engine||source->bytes!=4||target->bytes!=4||source->revision!=revision||!w||!h||w>128||h>128||target->width!=w||target->height!=h||uint64_t(x)+w>source->width||uint64_t(y)+h>source->height)throw std::runtime_error("Invalid owned presentation snapshot");
  auto* context=engine->active_context();D3D11_BOX box{x,y,0,x+w,y+h,1};context->CopySubresourceRegion(target->image.Get(),0,0,0,0,source->image.Get(),0,&box);texture_touch(target);target->pending=false;target->validX=target->validY=0;target->validW=w;target->validH=h;return 1;
 }catch(const std::exception& e){error=e.what();return 0;}
}
