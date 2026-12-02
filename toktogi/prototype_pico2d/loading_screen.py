"""Black native loading frame with a reusable authored flight-roll indicator."""
from concurrent.futures import ThreadPoolExecutor,TimeoutError
from io import BytesIO
from pathlib import Path
from time import monotonic
from zipfile import ZipFile
from PIL import Image
from interaction_hint import tile

class LoadingScreen:
    def __init__(self,backend,screen,poses):
        self.backend,self.screen=backend,screen
        self.started=monotonic();self.frames=[]
        with ZipFile(poses) as archive:
            names=sorted((n for n in archive.namelist() if n.startswith('flight_roll_right/right/') and n.endswith('.png')),key=lambda n:int(Path(n).stem))
            for name in names:
                if archive.getinfo(name).file_size>512*1024:raise ValueError('Loading sprite exceeds bounds')
                with Image.open(BytesIO(archive.read(name))) as image:
                    if image.width!=128 or image.height>640:raise ValueError('Invalid loading sprite')
                    self.frames.append(image.crop((0,0,128,128)).convert('RGBA'))
        if not self.frames:raise ValueError('Loading animation flight roll is missing')

    def show(self,label):
        self.screen.paste((0,0,0,255),(0,0,*self.screen.size))
        caption=tile(label)
        w,h=self.screen.size
        self.screen.alpha_composite(caption,((w-caption.width)//2,h-caption.height-22))
        frame=self.frames[int((monotonic()-self.started)*24)%len(self.frames)]
        self.screen.alpha_composite(frame,(w-144,h-144))
        import ctypes
        event=self.backend.sdl.SDL_Event()
        while self.backend.sdl.SDL_PollEvent(ctypes.byref(event)):
            if event.type==self.backend.sdl.SDL_QUIT:raise LoadingCancelled('Loading cancelled')
        self.backend.present(self.screen)

    def run(self,label,operation):
        # Decode/validate CPU resources in a worker while SDL stays on its owner thread.
        pool=ThreadPoolExecutor(max_workers=1)
        future=pool.submit(operation)
        try:
            while True:
                self.show(label)
                try:return future.result(timeout=1/24)
                except TimeoutError:
                    if future.done():return future.result()
        except BaseException:
            def dispose(completed):
                try:
                    resource=completed.result()
                    if hasattr(resource,'close'):resource.close()
                except BaseException:pass
            future.add_done_callback(dispose)
            future.cancel()
            raise
        finally:pool.shutdown(wait=False,cancel_futures=True)

    def close(self):
        for image in self.frames:image.close()
        self.frames=[]

class LoadingCancelled(RuntimeError):pass
