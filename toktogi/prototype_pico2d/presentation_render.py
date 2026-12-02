"""Small authored-pixel primitives, shared linear composition and private owned history."""
from array import array
from dataclasses import dataclass
from functools import partial
from math import floor,ceil,hypot,sqrt
import json
import base64,hashlib
from PIL import Image
from depth import DrawItem
from presentation_fx import FxContractError,PRIORITY,PRIVATE_LIMIT
from presentation_native import api,checked,merge,tint

LINEAR=tuple((v/255/12.92 if v/255<=.04045 else ((v/255+.055)/1.055)**2.4) for v in range(256))


class TintFrame:
    """Change only source colour, before the existing over/Bloom/waterline composition."""
    def __init__(self,frame,dll,value):self.frame=frame;self.dll=dll;self.presentation_tint=value
    def __getattr__(self,key):return getattr(self.frame,key)
    def alpha_composite(self,image,dest=(0,0)):
        if getattr(self.frame,'is_gpu_viewport',False):
            self.frame.canvas.presentation(self.presentation_tint)
            try:self.frame.alpha_composite(image,dest)
            finally:self.frame.canvas.presentation()
        else:
            with tint(self.dll,image,self.presentation_tint) as output:self.frame.alpha_composite(output,dest)
    def paint_rig(self,*args,**kwargs):
        self.frame.canvas.presentation(self.presentation_tint)
        try:return self.frame.paint_rig(*args,**kwargs)
        finally:self.frame.canvas.presentation()


@dataclass(frozen=True)
class Plan:
    pieces: tuple
    skipped: frozenset
    pixels: int
    evaluations: tuple


class PresentationRenderer:
    def __init__(self,game,view):
        from gpu_device import native_library
        self.dll=api(native_library());self.game=game;self.view=view
        self.history={};self.plan=None;self.painted={};self.closed=False
        self.qa_omitted=frozenset();self.visibility={'status':'NOT_RUN','rendered_frames':{}}
        self.capture_pixels=0
        self.capture_rejected=set()
        self.reserved_bytes=PRIVATE_LIMIT

    def expire(self):
        live={v.render_id for v in self.game.presentation_fx.histories}
        self.capture_rejected.intersection_update(live)
        for key in tuple(self.history):
            if key not in live:
                value=self.history.pop(key)
                if value[0]=='gpu':value[1].release(value[2])
                else:value[1].close()

    def capture(self):
        fx=self.game.presentation_fx;self.expire()
        for history in fx.histories:
            if history.render_id in self.history or history.render_id in self.capture_rejected:continue
            data=json.loads(history.data);context=data['context']
            if context is None:continue
            if len(self.history)>=3:raise FxContractError('FX history owned allocation cap')
            if self.capture_pixels+128*128>65536:
                self.capture_rejected.add(history.render_id);fx.reasons['capture_budget']+=1;continue
            renderer=self.game.assets.renderer;key=tuple(data['pose']);at=tuple(context['origin'])
            light=context['light'];power=context['power'];ambient=context['ambient']
            device=getattr(renderer,'device',None)
            if device is not None and getattr(device,'shared_context',None):
                renderer.prepare_lit(key,light[0]-at[0],at[1]-light[1],power=power,ambient=ambient)
                texture=device.texture((128,128))
                try:
                    revision=device.shared_context.canvas.texture_revision(device.output)
                    checked(self.dll,self.dll.gpu_presentation_snapshot(device.handle,device.output,revision,texture,0,0,128,128))
                except BaseException:device.release(texture);raise
                revision=device.shared_context.canvas.texture_revision(texture)
                self.history[history.render_id]=('gpu',device,texture,revision)
            else:
                with self.game.assets.render(key,'lit',at,light,power=power,ambient=ambient) as image:
                    if image.size!=(128,128):raise FxContractError('FX history size')
                    self.history[history.render_id]=('cpu',image.copy())
            self.capture_pixels+=128*128

    def prepare(self,size,camera,*,base_pixels=0):
        fx=self.game.presentation_fx;pieces=[];costs={};evaluations=[]
        for effect in (*fx.bursts,*fx.states.values()):
            if effect.effect=='V03':continue
            if effect.effect=='V01':
                data=json.loads(effect.data)
                if not data.get('active',False):continue
                shapes=((effect.point,(32,32),.95,'arc'),)
            elif effect.effect=='V04':shapes=((effect.point,(16,20),.95,'warn'),)
            else:shapes=fx.pieces(effect)
            for index,(point,extent,alpha,shape) in enumerate(shapes):
                x,y=camera.point(*point);w,h=extent
                # Authored 1px marks occupy exactly one logical pixel, including odd sizes.
                left0=round(x-(w-1)/2);top0=round(y-(h-1)/2)
                x,y=left0+w/2,top0+h/2
                left=max(0,left0);top=max(0,top0);right=min(size[0],left0+w);bottom=min(size[1],top0+h)
                if right<=left or bottom<=top:continue
                box=(left,top,right,bottom)
                if right-left>64 or bottom-top>64:raise FxContractError('FX tile cap')
                pixels=(right-left)*(bottom-top)
                pieces.append((effect,index,point,(x,y),extent,alpha,shape,box))
                # BRDF/material evaluation + linear composition + conservative transfer rectangle.
                costs[effect.render_id]=costs.get(effect.render_id,0)+pixels*3
                evaluations.append((effect.render_id,box,('material','linear_composition','transfer')))
        for history in fx.histories:costs[history.render_id]=128*128*3
        # Tint evaluates real actor coverage and conservatively reserves its full source target.
        for (_,actor),effect in fx.states.items():
            if effect.effect=='V03':
                limit=128*128
                if actor!='C011':
                    player=(self.view.fish.player if actor=='C261' else
                            getattr(getattr(self.game.npcs,'motion',None),'weighted',{}).get(actor))
                    player=getattr(player,'player',player)
                    bounds=player.projected_bounds() if player is not None and hasattr(player,'projected_bounds') else None
                    if bounds is None:limit=512*512
                    else:limit=max(1,ceil(bounds[2])-floor(bounds[0])+4)*max(1,ceil(bounds[3])-floor(bounds[1])+4)
                costs[effect.render_id]=limit*2
        fixed=self.capture_pixels
        if fixed>65536:raise FxContractError('FX capture plan exceeds extra quota')
        skipped=set();total=fixed+sum(costs.values());priority={v.render_id:PRIORITY[v.effect] for v in (*fx.bursts,*fx.states.values(),*fx.histories)}
        for key in sorted(costs,key=lambda k:(priority.get(k,3),k),reverse=True):
            if total<=65536:break
            skipped.add(key);total-=costs[key]
        # E01's existing plan and skipped set remain immutable; this is the separate extra quota.
        skipped.update(self.qa_omitted)
        skipped.update(self.capture_rejected)
        self.plan=Plan(tuple(pieces),frozenset(skipped),total,tuple(evaluations));self.painted={}
        self.capture_pixels=0
        return self.plan

    def actor_tint(self,actor):
        fx=self.game.presentation_fx;state=fx.states.get(('V03',actor))
        if state is None or state.render_id in self.plan.skipped:return None
        return fx.tint(actor)

    def frame_for(self,frame,actor):
        value=self.actor_tint(actor)
        return TintFrame(frame,self.dll,value) if value else frame

    def paint_piece(self,frame,piece,light,power,ambient,protect=None):
        effect,index,point,centre,extent,alpha,shape,box=piece
        w,h=box[2]-box[0],box[3]-box[1];coeff=array('d',[0.])*(w*h*4)
        covered=False
        bounds=json.loads(effect.data).get('bounds') if effect.effect in ('V13','V14') else None
        for y in range(h):
            for x in range(w):
                i=(y*w+x)*4;coeff[i]=1.;px,py=box[0]+x+.5,box[1]+y+.5
                dx,dy=px-centre[0],py-centre[1];rx,ry=extent[0]/2,extent[1]/2
                visible=(abs(dx)<=rx and abs(dy)<=ry)
                if shape=='ring':visible=visible and abs(hypot(dx,dy)-7.5)<=.65
                elif shape=='arc':
                    direction=json.loads(effect.data).get('direction',(1,0))[0]
                    visible=visible and 11.5<=hypot(dx,dy)<=15.5 and dx*direction>=0
                elif shape=='warn':visible=visible and (abs(dx)<1.6 and -8<=dy<=3 or abs(dx)<2 and 6<=dy<=8)
                elif shape=='spark':visible=visible and (abs(dx)<1 or abs(dy)<1)
                if protect is not None and protect[0][(box[1]+y)*protect[1][0]+box[0]+x]:visible=False
                if bounds is not None:
                    wx,wy=point[0]+px-centre[0],point[1]+py-centre[1]
                    if not bounds[0]<=wx<bounds[2] or not bounds[1]<=wy<bounds[3]:visible=False
                if not visible:continue
                a=floor(255*alpha+.5)/255.;coeff[i]=1-a
                if a:covered=True
                lx,ly=light[0]-(px-.5),light[1]-(py-.5);d2=lx*lx+ly*ly+116*116
                diffuse=ambient+power*1.32/(1+d2/32000)*116/sqrt(d2)*.88
                if effect.effect in ('V01','V02','V04','V07'):
                    diffuse=max(.85,diffuse)
                for c in range(3):coeff[i+c+1]=a*LINEAR[effect.colour[c]]*diffuse
        if not covered:return
        if getattr(frame,'is_gpu_viewport',False):frame.canvas.linear_double_patch(coeff,(w,h),box[:2]);frame._changed()
        else:
            with frame.crop(box) as background:
                with merge(self.dll,background,coeff) as output:frame.paste(output,box[:2])
        self.painted[effect.render_id]=self.painted.get(effect.render_id,0)+1

    def paint_history(self,frame,history,camera):
        cached=self.history.get(history.render_id)
        if cached is None:raise FxContractError('FX missing immutable captured pixels')
        x,y=camera.point(*history.point);at=(x-self.game.assets.pivot[0],y-self.game.assets.pivot[1])
        opacity=floor(255*.25*max(0.,1-history.age(self.game.presentation_fx.time)/.15)+.5)
        if cached[0]=='gpu':
            from gpu_frame import TextureImage
            if getattr(frame,'is_gpu_viewport',False):
                image=TextureImage(cached[1],cached[2],cached[3],(128,128))
                frame.canvas.presentation(opacity=opacity)
                try:frame.alpha_composite(image,at)
                finally:frame.canvas.presentation();image.close()
            else:
                control=cached[1].shared_context
                if not (control.suspended or getattr(self.view,'verify_fx_visibility',False) or self.game.run!='Playing'):
                    raise FxContractError('FX history needs an eligible GPU Canvas; normal play readback is forbidden')
                # An explicitly requested CPU/visibility QA or non-playing transition is outside normal GPU play.
                with Image.frombytes('RGBA',(128,128),cached[1].read(cached[2],(128,128))) as owned:
                    with tint(self.dll,owned,opacity=opacity) as image:frame.alpha_composite(image,at)
        else:
            with tint(self.dll,cached[1],opacity=opacity) as image:frame.alpha_composite(image,at)
        self.painted[history.render_id]=1

    def items(self,frame,camera,light,power,ambient,protect=None):
        result=[];fx=self.game.presentation_fx
        for piece in self.plan.pieces:
            effect,index=piece[:2]
            if effect.render_id not in self.plan.skipped:
                result.append(DrawItem(effect.render_id+'/'+str(index),effect.depth,
                    partial(self.paint_piece,frame,piece,light,power,ambient,protect)))
        for history in fx.histories:
            if history.render_id not in self.plan.skipped:
                result.append(DrawItem(history.render_id,history.depth,partial(self.paint_history,frame,history,camera)))
        return result

    def close(self):
        if self.closed:return
        for value in self.history.values():
            if value[0]=='gpu':value[1].release(value[2])
            else:value[1].close()
        self.history.clear();self.closed=True

    def snapshot(self,histories):
        """Explicit snapshot may read owned history textures; normal draw/capture never does."""
        result=[]
        for history in histories:
            value=self.history.get(history.render_id)
            if history.render_id in self.capture_rejected:
                result.append(dict(id=history.render_id,skipped='capture_budget'));continue
            if value is None:raise FxContractError('History pixels have not committed')
            if value[0]=='gpu':raw=value[1].read(value[2],(128,128))
            else:raw=value[1].tobytes()
            result.append(dict(id=history.render_id,rgba=base64.b64encode(raw).decode('ascii'),
                sha256=hashlib.sha256(raw).hexdigest()))
        return result

    def validate_restore(self,state,histories):
        if not isinstance(state,list) or len(state)!=len(histories) or len(state)>3:raise ValueError('FX history snapshot count')
        expected=[h.render_id for h in histories]
        for index,row in enumerate(state):
            if row==dict(id=expected[index],skipped='capture_budget'):continue
            if set(row)!={'id','rgba','sha256'} or row['id']!=expected[index] or not isinstance(row['rgba'],str) or len(row['rgba'])>87384:
                raise ValueError('FX history snapshot identity/size')
            raw=base64.b64decode(row['rgba'],validate=True)
            if len(raw)!=128*128*4 or hashlib.sha256(raw).hexdigest()!=row['sha256']:raise ValueError('FX history snapshot bytes')

    def restore(self,state,histories):
        if not histories:
            for value in self.history.values():
                if value[0]=='gpu':value[1].release(value[2])
                else:value[1].close()
            self.history.clear();self.capture_rejected.clear();self.capture_pixels=0;return
        self.validate_restore(state,histories);candidate={}
        device=getattr(self.game.assets.renderer,'device',None)
        try:
            for row in state:
                if 'skipped' in row:continue
                raw=base64.b64decode(row['rgba'],validate=True)
                if device is not None and getattr(device,'shared_context',None):
                    texture=device.texture((128,128),raw)
                    candidate[row['id']]=('gpu',device,texture,device.shared_context.canvas.texture_revision(texture))
                else:candidate[row['id']]=('cpu',Image.frombytes('RGBA',(128,128),raw))
        except BaseException:
            for value in candidate.values():
                if value[0]=='gpu':value[1].release(value[2])
                else:value[1].close()
            raise
        previous=self.history;self.history=candidate
        self.capture_rejected={row['id'] for row in state if 'skipped' in row}
        for value in previous.values():
            if value[0]=='gpu':value[1].release(value[2])
            else:value[1].close()
