"""Conservative pre-skin bounds for immutable validated rigs and mutable pose inputs."""
import math,struct
import ctypes as C
_FLOAT=struct.Struct('<f')
_UNIT=2.**-24
_GAMMA=128*_UNIT/(1-128*_UNIT)
_MAX_MAGNITUDE=3.4028234663852886e38/4

def _view_boxes(rig,bind):
    n=rig.source_count;bones=rig.bone_count
    if len(bind)!=n*3 or len(rig.weights)!=n*4 or len(rig.bone_ids)!=n*4:return None
    used=bytearray(n)
    for index in rig.indices:
        if not 0<=index<len(rig.source_index):return None
        source=rig.source_index[index]
        if not 0<=source<n:return None
        used[source]=1
    if not any(used):return None
    boxes=[None]*bones
    for vertex in range(n):
        point=bind[vertex*3:vertex*3+3]
        if not all(map(math.isfinite,point)):return None
        total=0
        for influence in range(4):
            offset=vertex*4+influence;weight=rig.weights[offset]
            if not 0<=weight<=65535:return None
            total+=weight
            if not weight:continue
            bone=rig.bone_ids[offset]
            if not 0<=bone<bones:return None
            if not used[vertex]:continue
            box=boxes[bone]
            if box is None:boxes[bone]=[*point,*point]
            else:
                for axis in range(3):box[axis]=min(box[axis],point[axis]);box[axis+3]=max(box[axis+3],point[axis])
        # NativeSkin rejects zero/incorrect weight sums; unknown bounds keep that validation path.
        if total!=65535:return None
    return tuple((bone,tuple(box)) for bone,box in enumerate(boxes) if box is not None)

def build_projected_boxes(rig):
    """Build once at load time; static bind/topology are asset-owned immutable inputs."""
    views={};shared={}
    try:
        for name,bind in rig.bind.items():
            key=id(bind)
            if key not in shared:shared[key]=_view_boxes(rig,bind)
            views[name]=shared[key]
    except (ValueError,TypeError,IndexError,OverflowError):return {}
    return views

def pack_projected_boxes(views):
    """Immutable owned little-endian float64 boxes; shared views share storage."""
    result={};shared={}
    for name,boxes in views.items():
        if boxes is None:result[name]=None;continue
        key=id(boxes)
        if key not in shared:shared[key]=b''.join(struct.pack('<7d',bone,*box) for bone,box in boxes)
        result[name]=shared[key]
    return result

def _float_coefficients(value,count):
    view=memoryview(value)
    return view.c_contiguous and view.itemsize==4 and view.format in ('f','<f','=f') and len(view)==count

def _residual_limit(value,count):
    view=memoryview(value)
    if not view.c_contiguous or view.itemsize!=2 or view.format not in ('h','<h','=h') or len(view) not in (0,count*3):return None
    # Any mutable signed-int16 residual is included without a per-frame vertex scan.
    return 0. if len(view)==0 else 32768/4096.

def _pose_box(boxes,coeff):
    result=[math.inf,math.inf,-math.inf,-math.inf];magnitude=1.
    for bone,box in boxes:
        for axis,row in ((0,0),(1,4)):
            offset=bone*12+row;translation=coeff[offset+3]
            low=high=translation;absolute=abs(translation)
            for j in range(3):
                coefficient=coeff[offset+j];a,b=coefficient*box[j],coefficient*box[j+3];low+=min(a,b);high+=max(a,b);absolute+=abs(coefficient)*max(abs(box[j]),abs(box[j+3]))
            if not math.isfinite(absolute) or absolute>_MAX_MAGNITUDE:return None
            result[axis]=min(result[axis],low);result[axis+2]=max(result[axis+2],high);magnitude=max(magnitude,absolute)
    return result,magnitude

def projected_bounds(boxes,coeff_a,coeff_b,blend,residual_a,residual_b,source_count,bone_count,outline,padding=0.):
    """Canvas-pixel (left,top,right,bottom), including raster/outline/Bloom; None means keep visible.

    Skin weights are nonnegative and sum to 65535. Each skinned vertex lies in the convex
    union of its influenced bone AABBs. Endpoint interval interpolation includes render lerp.
    gamma128 covers <=4 influences, dot/weight accumulation, residual add and float32 lerp.
    One extra pixel covers 24.8 snapping and raster pixel centres; Bloom extends six pixels.
    """
    try:
        if not boxes or not math.isfinite(padding) or padding<0 or not math.isfinite(outline) or not 0<=outline<=4:return None
        if not math.isfinite(blend) or not 0<=blend<=1:return None
        if not _float_coefficients(coeff_a,bone_count*12) or not _float_coefficients(coeff_b,bone_count*12):return None
        # Unused bones must still be finite, matching the normal NativeSkin validation path.
        if not all(map(math.isfinite,coeff_a)) or not all(map(math.isfinite,coeff_b)):return None
        ra,rb=_residual_limit(residual_a,source_count),_residual_limit(residual_b,source_count)
        if ra is None or rb is None:return None
        first,second=_pose_box(boxes,coeff_a),_pose_box(boxes,coeff_b)
        if first is None or second is None:return None
        a,ma=first;b,mb=second;u=_FLOAT.unpack(_FLOAT.pack(blend))[0]
        rounding=_GAMMA*max(ma+ra,mb+rb,1.)
        margin=float(padding)+max(6.,float(outline))+1.+rounding
        result=((1-u)*(a[0]-ra)+u*(b[0]-rb)-margin,(1-u)*(a[1]-ra)+u*(b[1]-rb)-margin,
                (1-u)*(a[2]+ra)+u*(b[2]+rb)+margin,(1-u)*(a[3]+ra)+u*(b[3]+rb)+margin)
        return result if all(map(math.isfinite,result)) and result[0]<=result[2] and result[1]<=result[3] else None
    except (ValueError,TypeError,OverflowError,IndexError,BufferError):return None

class NativeProjectedBounds:
    """Same interval proof without per-bone Python loops; no GPU context is needed."""
    def __init__(self,dll,packed,bone_count,source_count,outline):
        from gpu_rig import bind_rig_api,_buffer
        if not isinstance(packed,bytes) or not packed or len(packed)%56:raise ValueError('Invalid packed projected boxes')
        self.dll=bind_rig_api(dll);self.boxes,count,self.owner=_buffer(packed,8)
        self.box_n=count//7;self.bone_n=bone_count;self.source_n=source_count;self.outline=float(outline)
        self.output=(C.c_double*4)()

    def __call__(self,coeff_a,coeff_b,blend,residual_a,residual_b,padding=0.):
        from gpu_rig import _buffer
        try:
            if not math.isfinite(blend) or not 0<=blend<=1 or not math.isfinite(padding) or padding<0:return None
            if not _float_coefficients(coeff_a,self.bone_n*12) or not _float_coefficients(coeff_b,self.bone_n*12):return None
            if _residual_limit(residual_a,self.source_n) is None or _residual_limit(residual_b,self.source_n) is None:return None
            a,na,k1=_buffer(coeff_a);b,nb,k2=_buffer(coeff_b);ra,nra,k3=_buffer(residual_a,2);rb,nrb,k4=_buffer(residual_b,2)
            valid=self.dll.cpu_rig_projected_bounds(self.boxes,self.box_n,a,na,b,nb,self.bone_n,blend,ra,nra,rb,nrb,self.source_n,self.outline,padding,self.output,4)
            return tuple(self.output) if valid else None
        except (ValueError,TypeError,OverflowError,IndexError,BufferError):return None
