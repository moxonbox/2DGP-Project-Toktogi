"""Actor-local foreground coverage for emission seeds, independent of physics masks."""
from types import SimpleNamespace
from PIL import Image,ImageChops
from surface_render import paint_surface


class EmissionOcclusion:
    def __init__(self,view):
        self.view=view;self.alpha={};self.front=None;self.front_key=None

    def foreground(self,origin,size):
        tiles=[]
        for tile,at in getattr(getattr(self.view,'art',None),'front_tiles',()):
            key=id(tile)
            if key not in self.alpha:self.alpha[key]=tile.getchannel('A')
            tiles.append((key,self.alpha[key],self.view.camera.point(*at)))
        if not tiles:return Image.new('L',size)
        left=min(at[0] for _,_,at in tiles);top=min(at[1] for _,_,at in tiles)
        key=tuple((identity,x-left,y-top) for identity,_,(x,y) in tiles)
        if key!=self.front_key:
            if self.front:self.front.close()
            right=max(at[0]+alpha.width for _,alpha,at in tiles)
            bottom=max(at[1]+alpha.height for _,alpha,at in tiles)
            self.front=Image.new('L',(right-left,bottom-top))
            for _,alpha,(x,y) in tiles:
                box=(x-left,y-top,x-left+alpha.width,y-top+alpha.height)
                with self.front.crop(box) as previous,ImageChops.screen(previous,alpha) as merged:self.front.paste(merged,box[:2])
            self.front_key=key
        x,y=origin
        return self.front.crop((x-left,y-top,x-left+size[0],y-top+size[1]))

    def mask(self,origin,size,*,game=None,surfaces=False,player=False,foreground=True):
        view=self.view;ox,oy=map(round,origin)
        mask=self.foreground((ox,oy),size) if foreground else Image.new('L',size)
        occupied=mask.getbbox()
        def merge(alpha,offset=(0,0)):
            nonlocal occupied
            bounds=alpha.getbbox()
            if bounds is None:return
            dx,dy=map(round,offset)
            left,top=max(0,bounds[0]+dx),max(0,bounds[1]+dy)
            right,bottom=min(size[0],bounds[2]+dx),min(size[1],bounds[3]+dy)
            if left>=right or top>=bottom:return
            box=(left,top,right,bottom)
            with alpha.crop((left-dx,top-dy,right-dx,bottom-dy)) as source:
                if occupied is None or right<=occupied[0] or bottom<=occupied[1] or left>=occupied[2] or top>=occupied[3]:
                    mask.paste(source,(left,top))
                else:
                    with mask.crop(box) as previous,ImageChops.screen(previous,source) as combined:mask.paste(combined,(left,top))
            occupied=box if occupied is None else (min(left,occupied[0]),min(top,occupied[1]),max(right,occupied[2]),max(bottom,occupied[3]))
        art=getattr(view,'art',None)
        if surfaces and game is not None:
            camera=SimpleNamespace(point=lambda x,y:(view.camera.point(x,y)[0]-ox,view.camera.point(x,y)[1]-oy))
            with Image.new('RGBA',size) as solids:
                if art:
                    from math import sin
                    phase=round(2*sin(game.time*.8))+2
                    for i,frames in enumerate(art.platform_frames):
                        tile,at=frames[phase];x,y=view.camera.point(*at)
                        if x>=ox+size[0]+8 or y>=oy+size[1]+8 or x+tile.width+8<=ox or y+tile.height+8<=oy:continue
                        platform=game.course.platforms[i]
                        if art.bindings[i]['asset']=='A01':
                            key=view.world.platform_ids[id(platform)]
                            source=getattr(getattr(game,'water',None),'motion_sources',{}).get(key)
                            if source is not None and key in art.dynamic_leaves:
                                if any(round(a*8) for a in source.a) or source.slope:
                                    from water_leaf import warp_rgba,render_pose
                                    _,leaf_at=art.dynamic_leaves[key]
                                    with warp_rgba(tile,leaf_at,render_pose(source)) as bent:solids.alpha_composite(bent,camera.point(leaf_at[0],leaf_at[1]-18))
                                else:solids.alpha_composite(tile,(x-ox,y-oy))
                            else:paint_surface(solids,tile,at,camera,game.physics._surface(platform))
                        else:solids.alpha_composite(tile,(x-ox,y-oy))
                else:
                    for platform in view.world.course.platforms:
                        tile=getattr(view,'leaves',{}).get(id(platform))
                        if tile is not None:solids.alpha_composite(tile,camera.point(platform.x0,platform.y-9))
                with solids.getchannel('A') as alpha:
                    merge(alpha)
        if player and game is not None:
            maps=view.assets.maps(game.visual());tile=maps['sprite'];x,y=view.camera.point(game.x,game.y)
            if game.water:y+=round(game.water.player_offset)
            px,py=view.assets.pivot
            if x-px<ox+size[0] and y-py<oy+size[1] and x-px+tile.width>ox and y-py+tile.height>oy:
                with tile.getchannel('A') as alpha:
                    merge(alpha,(x-px-ox,y-py-oy))
        return mask

    def surface_evaluations(self,origin,size,game):
        """Full nearest-warp targets used by mask(), including offscreen source extent."""
        from math import sin,cos,ceil
        view=self.view;art=getattr(view,'art',None)
        if art is None:return ()
        ox,oy=map(round,origin);phase=round(2*sin(game.time*.8))+2;boxes=[]
        for i,frames in enumerate(art.platform_frames):
            tile,at=frames[phase];x,y=view.camera.point(*at)
            if x>=ox+size[0]+8 or y>=oy+size[1]+8 or x+tile.width+8<=ox or y+tile.height+8<=oy:continue
            if art.bindings[i]['asset']!='A01':continue
            platform=game.course.platforms[i];key=view.world.platform_ids[id(platform)]
            source=getattr(getattr(game,'water',None),'motion_sources',{}).get(key)
            if source is not None and key in art.dynamic_leaves:
                if any(round(a*8) for a in source.a) or source.slope:
                    boxes.append((0,0,tile.width,tile.height+36))
            else:
                pose=game.physics._surface(platform)
                if abs(pose.angle)>=1e-8:
                    pad=max(8,ceil(max(tile.size)*abs(sin(pose.angle)))+2)
                    boxes.append((0,0,tile.width+2*pad,tile.height+2*pad))
        return tuple(boxes)

    def close(self):
        if self.front:self.front.close();self.front=None
        for image in self.alpha.values():image.close()
        self.alpha.clear()
