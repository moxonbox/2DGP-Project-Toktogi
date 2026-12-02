"""Small procedural E01 patches, linear transmission, moving highlights; no emissive input."""
from array import array
from collections import OrderedDict
from math import sqrt,ceil,floor,exp,sin,pi
from PIL import Image,ImageDraw
from water_geometry import add,sub,mul,dot,clamp
from canvas_render import DeferredMaterial,water_compose,generating

def linear(v):
    v/=255
    return v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4

BASE=tuple(linear(v) for v in (157,190,198))
INK=tuple(linear(v) for v in (34,49,59))
def display(v):
    v=floor(clamp(v,0,1)*4095+.5)/4095
    return int(clamp(floor((v*12.92 if v<=.0031308 else 1.055*v**(1/2.4)-.055)*255+.5),0,255))

def drop_box(drop,camera,size,tick):
    x,y=camera.point(*drop.p);radius=drop.shape.radius+2
    tau=clamp(sqrt(drop.shape.r**3/556),.10,.48);age=(tick-drop.merge_tick)/120
    neck=drop.lobes if 0<=age<.075+tau else ()
    rx=max([radius]+[abs(p[0])+r+2 for p,r in neck]);ry=max([radius]+[abs(p[1])+r+2 for p,r in neck])
    return max(0,floor(x-rx)),max(0,floor(y-ry)),min(size[0],ceil(x+rx+1)),min(size[1],ceil(y+ry+1))

def group_layout(boxes):
    pending=[(i,b) for i,b in enumerate(boxes) if b[2]>b[0] and b[3]>b[1]]
    while pending:
        i,box=pending.pop(0);indices=[i];left,top,right,bottom=box
        for entry in pending[:]:
            j,b=entry;l,t,r,d=min(left,b[0]),min(top,b[1]),max(right,b[2]),max(bottom,b[3])
            if r-l<=64 and d-t<=64:indices.append(j);pending.remove(entry);left,top,right,bottom=l,t,r,d
        yield tuple(indices),(left,top,right,bottom)

def leaf_column_basis(source,origin,width):
    rows=[];half=(source.right-source.left)/2;middle=(source.left+source.right)/2
    for left in range(0,width,4):
        right=min(left+4,width);xa=origin+left;xb=origin+min(right,width-1);slopes=[]
        for x in range(left,right):
            values=[]
            for f in (.25,.5,.75):
                u=(origin+x-(source.left+2*half*f))/half
                values.append(-4*u*(1-u*u)/half if abs(u)<1 else 0.)
            slopes.append(values)
        rows.append((left,right,xa-middle,xb-middle,source.basis(xa),source.basis(xb),slopes))
    return rows

def shade_patch(background,normals,light,power,ambient):
    data=bytearray(background.tobytes());w,h=background.size
    for i in range(w*h):
        nx,ny,nz,c=normals[4*i:4*i+4]
        if not c:continue
        x,y=i%w,i//w;dx,dy=light[0]-x,light[1]+y
        d2=dx*dx+dy*dy+116**2;inv=d2**-.5
        L=(dx*inv,dy*inv,116*inv);ndl=max(0,nx*L[0]+ny*L[1]+nz*L[2])
        att=power*1.32/(1+d2/32000);hn=(2+2*L[2])**-.5
        ndh=max(0,nx*L[0]*hn+ny*L[1]*hn+nz*(L[2]+1)*hn)
        gloss=2/.16**2-2;spec=att*ndl*(gloss+2)/8*ndh**gloss
        F=.02+.98*(1-nz)**5
        for k in range(3):
            b=linear(data[4*i+k]);D=(INK[k] if ny<-.5 else BASE[k])*(ambient+att*ndl*.88)
            value=(1-c)*b+c*((1-F)*(.75*b+.25*D)+F*spec)
            data[4*i+k]=display(value)
    return Image.frombytes('RGBA',background.size,bytes(data))

class WaterPainter:
    def __init__(self,renderer):
        self.renderer=renderer;self.textures={};self.closed=False;self.owned_textures={};self.memory_world=None
        self.normal_cache={}
        self.leaf_textures={}
        self.leaf_columns={}
        self.leaf_bases={}
        self.leaf_ready={}
        self.composites=OrderedDict()
        self.leaf_batch=None;self.leaf_batch_image=None;self.leaf_slots={}
        self.leaf_batches=OrderedDict()
        self.leaf_baselines={}
        self.material_pool=OrderedDict();self.material_cache=OrderedDict()
        self.frame_materials={};self.material_pending=None
        self.prepared_drops={};self.prepared_signature=None

    def memory_guard(self,extra=0):
        from vfx_memory import RenderReservation,LIMIT,SLACK,simulation_bytes
        from water_physics import WaterFatal
        from sys import getsizeof
        if type(extra) is not int or extra<0:raise WaterFatal('Invalid E01 render reservation')
        device=getattr(self.renderer,'device',None)
        if device:self.owned_textures={key:size for key,size in self.owned_textures.items() if key in device.textures}
        world=self.memory_world
        buffers={}
        def reserve(value):
            if value is None or id(value) in buffers:return
            if isinstance(value,DeferredMaterial):buffers[id(value)]=getsizeof(value)+value.reserved_bytes
            elif isinstance(value,(bytes,bytearray,array)):buffers[id(value)]=getsizeof(value)
            elif isinstance(value,Image.Image):buffers[id(value)]=getsizeof(value)+value.width*value.height*len(value.getbands())
        for _,normals in self.normal_cache.values():reserve(normals)
        for key,image in self.composites.items():reserve(key[1]);reserve(key[2]);reserve(image)
        for table in (self.material_cache,self.frame_materials):
            for key,value in table.items():reserve(key[1]);reserve(value[0])
        for _,groups in self.prepared_drops.values():
            for _,normals in groups:reserve(normals)
        reserve(self.leaf_batch_image)
        contact,saved=getattr(self,'memory_contact',({},None))
        for key,value in contact.items():
            for entry in key:reserve(entry)
            reserve(value)
        if saved:reserve(getattr(saved['vertices'],'data',None));reserve(saved.get('indices'))
        # Fixed scalar/container metadata and all temporary raster/upload copies.
        metadata=1024*1024+sum(len(rows)*2048 for rows in self.leaf_bases.values())
        # Sequential raster/upload scratch also covers the <=256KiB environmental particle batch.
        controller=getattr(device,'shared_context',None) if device else None
        core=controller.owned_memory() if controller else 0
        scratch=max(4*1024*1024,getattr(self,'memory_particle_scratch',0),controller.upload_scratch() if controller else 0)
        render=core+sum(buffers.values())+sum(self.owned_textures.values())+getattr(self,'memory_contact_scratch',0)+metadata+scratch+getattr(self,'memory_probe_scratch',0)
        render+=getattr(self,'memory_presentation',0)+getattr(self,'memory_view_leaf',0)
        # The next fixed tick owns both the current and candidate simulations.
        total=render+extra+(2*simulation_bytes(world) if world else 0)+SLACK
        if total>LIMIT and controller:
            # Retire only an unused upload cache; visible leaf/effect resources remain intact.
            freed=controller.release_optional_memory()
            render-=freed;total-=freed
        if total>LIMIT and (self.composites or self.normal_cache or self.material_cache):
            for image in self.composites.values():image.close()
            self.composites.clear();self.normal_cache.clear();self.material_cache.clear()
            return self.memory_guard(extra)
        if total>LIMIT:
            self.memory_failure={'render':render,'extra':extra,'total':total,'limit':LIMIT,
                                 'textures':sum(self.owned_textures.values()),'core':core}
            raise WaterFatal('E01 render memory budget')
        if world is not None:
            if not hasattr(world,'_render_reservation'):world._render_reservation=RenderReservation()
            world._render_reservation.bind(self)
            world._render_reservation.resident_bytes=render+extra
        if not extra:self.memory_guard_render_bytes=render;self.memory_guard_bytes=total
        return total

    def release_optional_memory(self):
        device=getattr(self.renderer,'device',None)
        controller=getattr(device,'shared_context',None) if device else None
        return controller.release_optional_memory() if controller else 0

    def allocate_texture(self,device,size,data=None,*,floating=False,readonly=False):
        # Reserve device, staging and upload copies before allocating the shared bridge resource.
        cost=size[0]*size[1]*(16 if floating else 4)*3
        self.memory_guard(cost)
        handle=device.texture(size,data,floating=floating,readonly=readonly)
        self.owned_textures[handle]=cost
        return handle

    def close(self):
        if self.memory_world is not None and hasattr(self.memory_world,'_render_reservation'):
            self.memory_world._render_reservation.resident_bytes=0
        if self.closed:return
        self.closed=True
        self.memory_world=None
        self.memory_contact=({},None);self.memory_contact_scratch=0
        self.normal_cache.clear()
        for textures in self.textures.values():
            for tex in textures:self.renderer.device.release(tex)
        self.textures.clear()
        for _,textures in self.leaf_textures.values():
            for tex in textures:self.renderer.device.release(tex)
        self.leaf_textures.clear()
        self.leaf_columns.clear()
        self.leaf_bases.clear()
        self.leaf_ready.clear()
        for image in self.composites.values():image.close()
        self.composites.clear()
        for target in self.leaf_batches.values():self.renderer.device.release(target)
        self.leaf_batches.clear();self.leaf_batch=None
        if self.leaf_batch_image:self.leaf_batch_image.close();self.leaf_batch_image=None
        self.leaf_slots.clear()
        for _,tex in self.leaf_baselines.values():self.renderer.device.release(tex)
        self.leaf_baselines.clear()
        for textures in self.material_pool.values():
            for tex in textures:self.renderer.device.release(tex)
        self.material_pool.clear();self.material_cache.clear();self.frame_materials.clear()
        self.material_pending=None;self.prepared_drops.clear();self.prepared_signature=None
        device=getattr(self.renderer,'device',None)
        if device:
            for texture in self.owned_textures:device.release(texture)
        self.owned_textures.clear()

    @staticmethod
    def frame_signature(world,camera,size):
        return id(world),world.epoch,world.tick,id(camera),getattr(camera,'x',None),getattr(camera,'y',None),size

    def prepare_drops(self,world,camera,size,light,power,ambient):
        if self.closed:raise RuntimeError('E01 painter is closed')
        self.prepared_drops={};self.frame_materials={};self.material_pending=None;self.prepared_signature=None
        device=getattr(self.renderer,'device',None)
        if device is None:return
        from types import SimpleNamespace
        viewport=SimpleNamespace(width=size[0],height=size[1]);needed={}
        for supported in (True,False):
            drops=tuple(d for d in world.drops.values() if bool(d.ref)==supported)
            groups=list(self._groups(viewport,world,camera,drops))
            self.prepared_drops[supported]=(tuple(d.id for d in drops),groups)
            for box,normals in groups:
                left,top,right,bottom=box;local=(light[0]-left,top-light[1])
                key=((right-left,bottom-top),normals.tobytes(),local,power,ambient)
                if key in self.material_cache:
                    self.material_cache.move_to_end(key);self.frame_materials[key]=self.material_cache[key]
                else:needed[key]=normals
        self.prepared_signature=self.frame_signature(world,camera,size)
        self.memory_guard()
        if not needed:return
        slots=[];x=y=row_height=extent=0
        for key,normals in needed.items():
            w,h=key[0]
            if x+w>1024:x=0;y+=row_height;row_height=0
            slots.append((key,normals,x,y));extent=max(extent,x+w);row_height=max(row_height,h);x+=w
        atlas=(extent,y+row_height)
        # Large workloads retain the direct tiled GPU path; no core pixels are omitted.
        if atlas[0]*atlas[1]>32768:return
        if generating(self.renderer):
            self.material_pending=(None,atlas,[(key,(y*atlas[0]+x)*16) for key,_,x,y in slots])
            return
        if atlas not in self.material_pool:
            while self.material_pool and (len(self.material_pool)>=8 or sum(w*h*48 for w,h in self.material_pool)+atlas[0]*atlas[1]*48>2*1024*1024):
                for tex in self.material_pool.popitem(last=False)[1]:device.release(tex)
            self.material_pool[atlas]=(self.allocate_texture(device,atlas,readonly=True,floating=True),self.allocate_texture(device,atlas,floating=True))
        self.material_pool.move_to_end(atlas);normal,target=self.material_pool[atlas]
        packed=array('f',[0.]*(atlas[0]*atlas[1]*4))
        for key,normals,x,y in slots:
            w,h=key[0]
            for row in range(h):
                start=((y+row)*atlas[0]+x)*4;packed[start:start+w*4]=normals[row*w*4:(row+1)*w*4]
        raw=packed.tobytes();device.check(device.dll.gpu_write(device.handle,normal,raw,len(raw)))
        for key,normals,x,y in slots:
            device.run(6,device.parameters(*key[2],power=power,ambient=ambient,size=key[0],offset=(x,y)),a=normal,out=target)
        device.stage(target);device.flush()
        self.material_pending=(target,atlas,[(key,(y*atlas[0]+x)*16) for key,_,x,y in slots])

    def finish_materials(self):
        if self.material_pending is None:return
        target,size,slots=self.material_pending
        raw=DeferredMaterial(size[0]*size[1]*16) if target is None else self.renderer.device.read(target,size,floating=True)
        self.material_pending=None
        for key,offset in slots:
            value=(raw,offset,size[0]);self.frame_materials[key]=value
            if (raw.reserved_bytes if isinstance(raw,DeferredMaterial) else len(raw))<=65536:
                self.material_cache[key]=value;self.material_cache.move_to_end(key)
                while len(self.material_cache)>8:self.material_cache.popitem(last=False)

    def retain_leaves(self,visible):
        device=getattr(self.renderer,'device',None)
        for key in self.leaf_textures.keys()-visible:
            _,textures=self.leaf_textures.pop(key)
            for texture in textures:device.release(texture)
            baseline=self.leaf_baselines.pop(key,None)
            if baseline:device.release(baseline[1])
            for table in (self.leaf_columns,self.leaf_bases,self.leaf_ready,self.leaf_slots):table.pop(key,None)

    def prepare_leaves(self,requests):
        self.leaf_slots={}
        if self.leaf_batch_image:self.leaf_batch_image.close();self.leaf_batch_image=None
        if not requests:return
        device=self.renderer.device
        if generating(self.renderer):
            for maps,at,source,light,power,ambient,baseline in requests:
                self.leaf(maps,at,source,light,power,ambient,prepare=True,baseline=baseline)
            return
        size=(sum(row[0]['sprite'].width for row in requests),max(row[0]['sprite'].height+36 for row in requests))
        if size[0]>1024 or size[1]>1024:raise RuntimeError('E01 leaf batch dimensions exceed budget')
        if size not in self.leaf_batches:
            while self.leaf_batches and (len(self.leaf_batches)>=4 or sum(w*h*8 for w,h in self.leaf_batches)+size[0]*size[1]*8>4*1024*1024):
                device.release(self.leaf_batches.popitem(last=False)[1])
            self.leaf_batches[size]=self.allocate_texture(device,size)
        self.leaf_batches.move_to_end(size)
        self.leaf_batch=(size,self.leaf_batches[size])
        x=0
        for maps,at,source,light,power,ambient,baseline in requests:
            self.leaf(maps,at,source,light,power,ambient,prepare=True,batch=(self.leaf_batch[1],x),baseline=baseline)
            x+=maps['sprite'].width
        device.stage(self.leaf_batch[1]);device.flush()

    def leaf(self,maps,origin,source,light,power,ambient,*,prepare=False,batch=None,baseline=None):
        from water_leaf import material_leaf,render_pose
        source=render_pose(source)
        device=getattr(self.renderer,'device',None)
        if device is None:return None if prepare else material_leaf(maps,origin,source,light,power,ambient,baseline)
        signature=(id(maps['sprite']),source.geometry_id,origin,maps['sprite'].size)
        cached=self.leaf_textures.get(source.instance_id)
        if cached is None or cached[0]!=signature:
            if cached:
                for tex in cached[1]:device.release(tex)
                previous=self.leaf_baselines.pop(source.instance_id,None)
                if previous:device.release(previous[1])
            w,h=maps['sprite'].size
            with Image.new('RGBA',(w*3,h*2)) as packed:
                for i,name in enumerate(('sprite','base','normal','rm','emissive','base')):packed.paste(maps[name],(i%3*w,i//3*h))
                material=self.allocate_texture(device,packed.size,packed.tobytes(),readonly=True)
            slope=self.allocate_texture(device,(w,1),readonly=True,floating=True)
            out=self.allocate_texture(device,(w,h+36))
            cached=(signature,(material,slope,out));self.leaf_textures[source.instance_id]=cached
            self.leaf_bases[source.instance_id]=leaf_column_basis(source,origin[0],w)
        w,h=maps['sprite'].width,maps['sprite'].height+36
        material,slope,out=cached[1]
        deformation_key=(tuple(source.a),source.slope)
        if self.leaf_columns.get(source.instance_id)!=(signature,deformation_key):
            columns=array('f')
            a0,a1,a2=source.a
            for left,right,xa,xb,ba,bb,slopes in self.leaf_bases[source.instance_id]:
                da=((source.slope*xa+a0*ba[0])+a1*ba[1])+a2*ba[2]
                db=((source.slope*xb+a0*bb[0])+a1*bb[1])+a2*bb[2]
                for index,sb in enumerate(slopes):
                    d=da+(db-da)*(index+.5)/(right-left)
                    s=((source.slope+a0*sb[0])+a1*sb[1])+a2*sb[2]
                    columns.extend((d,s,0.,0.))
            raw=columns.tobytes();device.check(device.dll.gpu_write(device.handle,slope,raw,len(raw)))
            self.leaf_columns[source.instance_id]=(signature,deformation_key)
        background=None
        if baseline is not None:
            prior=self.leaf_baselines.get(source.instance_id)
            if prior is None or prior[0]!=id(baseline):
                if prior:device.release(prior[1])
                background=self.allocate_texture(device,baseline.size,baseline.tobytes(),readonly=True)
                self.leaf_baselines[source.instance_id]=(id(baseline),background)
            else:background=prior[1]
        parameters=device.parameters(light[0]-origin[0],origin[1]-18-light[1],power=power,ambient=ambient,size=(w,h),palette=False,reserved=2 if baseline else 1,offset=(batch[1],0) if batch else (0,0))
        ready=(signature,deformation_key,light,power,ambient,id(baseline))
        self.memory_guard()
        if batch:
            device.run(5,parameters,a=material,b=slope,c=background,out=batch[0])
            self.leaf_slots[source.instance_id]=(ready,(batch[1],0,batch[1]+w,h))
            return None
        slot=self.leaf_slots.get(source.instance_id)
        if not prepare and slot and slot[0]==ready:
            if self.leaf_batch_image is None:
                size,target=self.leaf_batch;self.leaf_batch_image=Image.frombytes('RGBA',size,device.read(target,size))
            return self.leaf_batch_image.crop(slot[1])
        if self.leaf_ready.get(source.instance_id)!=ready:
            device.run(5,parameters,a=material,b=slope,c=background,out=out)
            device.stage(out);device.flush();self.leaf_ready[source.instance_id]=ready
        if prepare:return None
        if generating(self.renderer):return device.canvas_driver.texture_image(out,(w,h))
        return Image.frombytes('RGBA',(w,h),device.read(out,(w,h)))

    def compose(self,background,normals,light,power,ambient):
        if self.closed:raise RuntimeError('E01 painter is closed')
        from gpu_frame import Region
        if isinstance(background,Region):return water_compose(self,background,normals,light,power,ambient)
        size=background.size;normal_bytes=normals.tobytes();background_bytes=background.tobytes()
        signature=(size,normal_bytes,background_bytes,light,power,ambient)
        if signature in self.composites:
            self.composites.move_to_end(signature);return self.composites[signature].copy()
        device=getattr(self.renderer,'device',None)
        if device is None:
            result=shade_patch(background,normals,light,power,ambient)
            self.composites[signature]=result.copy()
            if len(self.composites)>16:self.composites.popitem(last=False)[1].close()
            return result
        material_key=(size,normal_bytes,light,power,ambient)
        if self.material_pending is not None:self.finish_materials()
        if material_key in self.frame_materials:
            raw,offset,pitch=self.frame_materials[material_key]
            result=Image.frombytes('RGBA',size,device.water_composite(background_bytes,size,raw,offset,pitch))
            self.composites[signature]=result.copy()
            if len(self.composites)>16:self.composites.popitem(last=False)[1].close()
            return result
        if size not in self.textures:
            if len(self.textures)>=8:
                for tex in self.textures.pop(next(iter(self.textures))):device.release(tex)
            self.textures[size]=(self.allocate_texture(device,size,floating=True,readonly=True),self.allocate_texture(device,size,readonly=True),self.allocate_texture(device,size))
        normal,source,target=self.textures[size]
        device.check(device.dll.gpu_write(device.handle,normal,normal_bytes,len(normal_bytes)))
        device.check(device.dll.gpu_write(device.handle,source,background_bytes,len(background_bytes)))
        device.run(4,device.parameters(*light,power=power,ambient=ambient,size=size),a=normal,c=source,out=target)
        result=Image.frombytes('RGBA',size,device.read(target,size))
        self.composites[signature]=result.copy()
        if len(self.composites)>16:self.composites.popitem(last=False)[1].close()
        return result

    def _groups(self,frame,world,camera,drops):
        patches=[]
        for drop in drops:self.drop(frame,world,camera,drop,None,0.,0.,patches)
        for indices,box in group_layout([entry[0] for entry in patches]):
            group=[patches[i] for i in indices];left,top,right,bottom=box
            w,h=right-left,bottom-top;merged=array('f',[0.]*(w*h*4))
            for b,n in group:
                width=b[2]-b[0]
                for y in range(b[3]-b[1]):
                    start=((b[1]-top+y)*w+b[0]-left)*4
                    for x in range(width):
                        src=(y*width+x)*4
                        if n[src+3]:merged[start+x*4:start+x*4+4]=n[src:src+4]
            for ty in range(0,h,64):
                for tx in range(0,w,64):
                    tw,th=min(64,w-tx),min(64,h-ty);tile=array('f')
                    for row in range(th):
                        start=((ty+row)*w+tx)*4;tile.extend(merged[start:start+tw*4])
                    if not any(tile[3::4]):continue
                    yield (left+tx,top+ty,left+tx+tw,top+ty+th),tile

    def group(self,frame,world,camera,drops,light,power,ambient):
        signature=self.frame_signature(world,camera,(frame.width,frame.height))
        ready=self.prepared_drops.get(bool(drops and drops[0].ref)) if signature==self.prepared_signature else None
        groups=ready[1] if ready and ready[0]==tuple(d.id for d in drops) else self._groups(frame,world,camera,drops)
        for box,normals in groups:
            left,top,right,bottom=box
            with frame.crop(box) as background:
                with self.compose(background,normals,(light[0]-left,top-light[1]),power,ambient) as output:frame.paste(output,(left,top))

    def drop(self,frame,world,camera,drop,light,power,ambient,collect=None):
        source=world.sources[drop.ref.instance_id] if drop.ref else None;shape=drop.shape
        c=source.sample(drop.ref) if source else None
        x,y=camera.point(*drop.p);radius=shape.radius+2
        tau=clamp(sqrt(shape.r**3/556),.10,.48)
        age=(world.tick-drop.merge_tick)/120
        neck=drop.lobes if 0<=age<.075+tau else ()
        settled=max(0.,age-.075)
        wobble=min(.12,.5/max(shape.r,1))*exp(-.6*2*pi*settled/tau)*sin(2*pi*settled/tau) if neck and age>=.075 else 0.
        stretch=min(.15,1/max(shape.r,1))*clamp(drop.v[1]/1500,0,1) if not c else 0.
        scale_x=(1+wobble)/(1+stretch);scale_y=(1+stretch)/(1+wobble)
        left,top,right,bottom=drop_box(drop,camera,frame.size if hasattr(frame,'size') else (frame.width,frame.height),world.tick)
        if right<=left or bottom<=top:return
        w,h=right-left,bottom-top
        signature=(world.epoch,tuple(round(v) for v in drop.p),drop.volume,drop.generation,drop.lobes,round(stretch*100),
                   (source.geometry_id,tuple(round(v*256) for v in c.normal),tuple(round(v*4) for v in c.point)) if source else None,
                   world.tick if neck else None,w,h,left-x,top-y)
        cached=self.normal_cache.get(drop.id)
        if cached and cached[0]==signature:
            if collect is not None:collect.append(((left,top,right,bottom),cached[1]));return
            with frame.crop((left,top,right,bottom)) as background:
                with self.compose(background,cached[1],(light[0]-left,top-light[1]),power,ambient) as output:frame.paste(output,(left,top))
            return
        heights=[0.]*(w*h)
        n=c.normal if c else (0.,-1.);T=c.tangent if c else (1.,0.)
        if c:
            a,cap_h,R,z=shape.cap;origin=add(drop.p,mul(n,cap_h-R-z))
        else:origin=drop.p;R=shape.r
        ox,oy=camera.point(*origin)
        visible_mask=None
        if source:
            visible_mask=bytearray(w*h);segments=[];indices=[];batch=getattr(source,'occluded_many',None)
            def flush_visibility():
                try:
                    hidden=batch(segments,filter=drop.layer) if callable(batch) else tuple(source.occluded(segment,filter=drop.layer) for segment in segments)
                    if len(hidden)!=len(indices):raise ValueError('E01 occlusion batch length mismatch')
                    for index,blocked in zip(indices,hidden):visible_mask[index]=not blocked
                except Exception as error:
                    from water_physics import WaterFatal
                    raise WaterFatal('E01_FATAL: render occlusion query: '+str(error)) from error
                segments.clear();indices.clear()
            for py in range(h):
                for px in range(w):
                    dx,dy=left+px-ox,top+py-oy
                    if R*R-(dx/scale_x)**2-(dy/scale_y)**2<=0 and not neck:continue
                    point=(drop.p[0]+left+px-x,drop.p[1]+top+py-y)
                    if dot(sub(point,c.point),n)<-.25:continue
                    segments.append((drop.p,point));indices.append(py*w+px)
                    if len(indices)==64:flush_visibility()
            if indices:flush_visibility()
        for py in range(h):
            for px in range(w):
                dx,dy=left+px-ox,top+py-oy
                val=R*R-(dx/scale_x)**2-(dy/scale_y)**2
                if val<=0 and not neck:continue
                visible=visible_mask is None or visible_mask[py*w+px]
                if val>0 and visible:heights[py*w+px]=sqrt(val)
                if neck:
                    amount=1 if age<.075 else max(0,1-(age-.075)/tau)
                    for offset,r in neck:
                        lx,ly=x+offset[0]*amount,y+offset[1]*amount
                        v=r*r-(left+px-lx)**2-(top+py-ly)**2
                        if v>0 and visible:
                            heights[py*w+px]=max(heights[py*w+px],sqrt(v)*amount)
                    # A narrow bridge keeps N-way lobes visibly connected during neck formation.
                    if age<.075 and heights[py*w+px]==0 and visible:
                        for offset,r in neck:
                            dx,dy=offset;den=dx*dx+dy*dy
                            if den:
                                u=clamp(((left+px-x)*dx+(top+py-y)*dy)/den,0,1)
                                if (left+px-x-u*dx)**2+(top+py-y-u*dy)**2<.8:
                                    heights[py*w+px]=.6
        normals=array('f',[0.]*(w*h*4))
        for py in range(h):
            for px in range(w):
                i=py*w+px;H=heights[i]
                if H<=0:continue
                hx=(heights[py*w+min(px+1,w-1)]-heights[py*w+max(px-1,0)])/2
                hy=(heights[min(py+1,h-1)*w+px]-heights[max(py-1,0)*w+px])/2
                inv=(hx*hx+hy*hy+1)**-.5
                normals[i*4:i*4+4]=array('f',(-hx*inv,hy*inv,inv,1.))
        self.normal_cache.pop(drop.id,None)
        while self.normal_cache and (len(self.normal_cache)>=128 or sum(len(row[1])*4 for row in self.normal_cache.values())+len(normals)*4>4*1024*1024):
            self.normal_cache.pop(next(iter(self.normal_cache)))
        if len(normals)*4<=4*1024*1024:self.normal_cache[drop.id]=(signature,normals)
        if collect is not None:collect.append(((left,top,right,bottom),normals));return
        with frame.crop((left,top,right,bottom)) as background:
            with self.compose(background,normals,(light[0]-left,top-light[1]),power,ambient) as output:frame.paste(output,(left,top))

    def ripples(self,frame,world,camera,power,ambient,light=None):
        from vfx_render import paint_physical_ripples
        paint_physical_ripples(frame,world,camera,self,light or (0.,0.),power,ambient)
