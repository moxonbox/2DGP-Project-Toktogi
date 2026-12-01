"""Preserve planted feet while swiveling L1's bend plane past L2."""
from pathlib import Path
import hashlib,json,math,sys
from zipfile import ZipFile,ZIP_DEFLATED
import bpy
import numpy as np
from mathutils import Matrix
root=Path(sys.argv[sys.argv.index('--')+1]).resolve()
from collections import Counter
from mathutils import Vector
with Path(bpy.data.filepath).open('rb') as stream:
    assert hashlib.file_digest(stream,'sha256').hexdigest()=='f6dbeb7f0583cebc0dfc3b9fd015d01d9a61e4e48632eb0d5f2d812bf88f259d','Use the archived pre-correction rig'
scope={'__name__':'repair'}
exec(bpy.data.texts['SET_RUNTIME_POSE.py'].as_string(),scope)
select=scope['select_runtime']
rig=bpy.data.objects['Toktogi_Rig']
skin=bpy.data.objects['Toktogi_Skinned']
def swivel(degrees):
 bones=[rig.pose.bones['Leg_L1_'+n] for n in ('Upper','Lower','Ankle')]
 claw=rig.pose.bones['Leg_L1_Claw']
 matrices=[b.matrix.copy() for b in bones];claw_matrix=claw.matrix.copy()
 start=bones[0].head.copy();end=bones[-1].tail.copy()
 turn=Matrix.Rotation(np.deg2rad(degrees),4,(end-start).normalized())
 for bone,old in zip(bones,matrices):
  new=turn@old;new.translation=start+turn.to_3x3()@(old.translation-start)
  bone.matrix=new;bpy.context.view_layer.update()
 claw.matrix=claw_matrix;bpy.context.view_layer.update()
select('ground_spin_left',0)
action=rig.animation_data.action
original_action=action.name
assert bpy.context.scene.get('spin_correction') is None,'Use the archived pre-correction rig'
bpy.context.scene['spin_correction']='2026-11-26-L1-clearance'
frames=[1+n/4 for n in range(489)]
bones=[rig.pose.bones['Leg_L1_'+n] for n in ('Upper','Lower','Ankle','Claw')]
updates=[]
def ease(a,b,f):
 u=min(1,max(0,(f-a)/(b-a)))
 return u*u*(3-2*u)
def correction(f):
 return -25*ease(106,108,f)*(1-ease(111,113,f))+15*ease(113,115,f)*(1-ease(117,120,f))
for f in frames:
 select('ground_spin_left',(f-1)/50)
 swivel(correction(f))
 updates.append([b.matrix_basis.copy() for b in bones])
select('ground_spin_left',0)
for f,matrices in zip(frames,updates):
 for b,m in zip(bones,matrices):b.matrix_basis=m
 for b in bones:
  for prop in ('location','rotation_quaternion','scale'):
   b.keyframe_insert(data_path=prop,frame=f,group=b.name)
# Ensure quaternion interpolation stays on the short arc.
for layer in action.layers:
 for strip in layer.strips:
  for bag in strip.channelbags:
   for b in bones:
    paths=[next(fc for fc in bag.fcurves if fc.data_path==b.path_from_id('rotation_quaternion') and fc.array_index==i) for i in range(4)]
    old=None
    for keys in zip(*(fc.keyframe_points for fc in paths)):
     v=np.array([k.co.y for k in keys])
     if old is not None and v@old<0:
      v=-v
      for k,q in zip(keys,v):k.co.y=q
     old=v
    for fc in paths:fc.update()
runtime=scope['runtime']
embedded=bpy.data.texts['RUNTIME_R2_MANIFEST.json']
env={'__name__':'export'}
code=bpy.data.texts['EXPORT_PLAYABLE.py'].as_string()
exec(code[:code.index('manifest["source_blend_sha256"]')],env)
env['active_clip']='idle'
profile='ground_spin_left'
old_zip=root/'toktogi_runtime_poses.zip'
new_zip=root/'corrected_runtime.zip'
rows=json.loads((root/'spin_validation.json').read_bytes())
changed=[]
with ZipFile(old_zip) as old,ZipFile(new_zip,'w',ZIP_DEFLATED,compresslevel=4) as out:
 for name in old.namelist():
  if not name.startswith(profile+'/') and name!='runtime_poses.json':out.writestr(name,old.read(name))
 for i,sample in enumerate(runtime['clips'][profile]['samples']):
  select(profile,(sample['frame']-1)/50)
  maps,markers,_,geometry=env['surface_data'](False)
  path=root/'spin_cell.png';env['png'](path,np.concatenate([maps[p] for p in ('sprite','base','normal','rm','emissive')]))
  name=f'{profile}/left/{i}.png';blob=path.read_bytes();out.writestr(name,blob)
  if blob!=old.read(name):changed.append(i)
  sample['views']['left']['markers']=markers
  row=next(row for row in rows['cells'] if row['profile']==profile and row['sample']==i)
  row['geometry_hash']=geometry
  print('CELL',i,flush=True)
 out.writestr('runtime_poses.json',json.dumps(runtime,ensure_ascii=False,sort_keys=True))
print('UPDATE_EMBEDDED',flush=True)
embedded.from_string(json.dumps(runtime,ensure_ascii=False,indent=2))
print('EMBEDDED_READY',flush=True)
select('ground_spin_left',0)
bpy.context.preferences.filepaths.save_version=0
print('SAVE',flush=True)
bpy.ops.wm.save_as_mainfile(filepath=str(root/'toktogi_framework_r4.blend'),relative_remap=False)
print('SAVED',flush=True)
new_zip.replace(old_zip)
(root/'runtime_poses.json').write_text(json.dumps(runtime,ensure_ascii=False,indent=2))
(root/'spin_validation.json').write_text(json.dumps(rows,indent=2))
lock=json.loads((root/'toktogi_runtime_poses.source.json').read_bytes())
lock['bundle_sha256']=hashlib.sha256(old_zip.read_bytes()).hexdigest()
lock['runtime_blend_sha256']=hashlib.sha256((root/'toktogi_framework_r4.blend').read_bytes()).hexdigest()
(root/'toktogi_runtime_poses.source.json').write_text(json.dumps(lock,indent=2))
(root/'correction.json').write_text(json.dumps({'action':original_action,'changed_left_cells':changed,'L1_swivel_degrees':[-25,15],'native_sample_step':.25},indent=2))
print('CORRECTED',changed,flush=True)
