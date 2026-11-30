"""Dark/gold startup window with a bounded estimated progress indicator."""
import math
from pathlib import Path
import time
import tkinter as tk

DARK = '#11161e'
GOLD = '#c6a66a'
TRACK = '#303847'
HERE = Path(__file__).resolve().parent


def create_root():
    import ui_dpi

    ui_dpi.enable()
    root = tk.Tk()
    root.withdraw()
    root.configure(bg=DARK)
    ui_dpi.configure_tk(root)
    return root


class EstimatedProgress:
    def __init__(self):
        self.value = 0.0
        self.target = 35.0
        self.ready = False

    def stage(self, target):
        self.target = max(self.target, min(92.0, float(target)))

    def complete(self):
        self.ready = True
        self.target = 100.0

    def advance(self, seconds):
        dt = max(0.0, min(.12, float(seconds)))
        speed = 180.0 if self.ready else min(20.0, max(.7, (self.target-self.value)*.55))
        self.value = min(self.target, self.value + dt*speed)
        return self.value


class StartupSplash:
    def __init__(self, root, asset_dir=None, visible=True):
        self.root = root
        self.progress = EstimatedProgress()
        self.closed = False
        self._callback = None
        self._tick_job = self._image_job = None
        self._image = self._photo = self._footer_fade = None
        self._video = self._last_video_frame = None
        self._frame = 0
        self._last_tick = time.monotonic()
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.title('正在打开影之诗助手')
        self.window.overrideredirect(True)
        self.window.resizable(False, False)
        self.window.configure(bg=GOLD)
        self.window.attributes('-topmost', True)
        self.window.protocol('WM_DELETE_WINDOW', lambda: None)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        width = min(900, sw-80, int((sh-150)*16/9))
        self.size = (max(320,width), round(max(320,width)*9/16))
        body = tk.Frame(self.window, bg=DARK)
        body.pack(fill='both', expand=True, padx=2, pady=2)
        self.canvas = tk.Canvas(body, width=self.size[0], height=self.size[1],
                                bg=DARK, bd=0, highlightthickness=0)
        self.canvas.pack(padx=3, pady=(3,0))
        self._image_item = self.canvas.create_image(0,0,anchor='nw')
        footer = tk.Frame(body, bg=DARK)
        footer.pack(fill='x',padx=12,pady=(9,10))
        heading = tk.Frame(footer,bg=DARK)
        heading.pack(fill='x')
        tk.Label(heading,text='影之诗助手',bg=DARK,fg=GOLD,
                 font=('Microsoft YaHei UI',10,'bold')).pack(side='left')
        self.status = tk.StringVar(root,value='正在打开影之诗助手')
        tk.Label(heading,textvariable=self.status,bg=DARK,fg='#ccc5b6',
                 font=('Microsoft YaHei UI',9)).pack(side='right')
        self.bar = tk.Canvas(footer,height=6,bg=TRACK,bd=0,highlightthickness=0)
        self.bar.pack(fill='x',pady=(8,0))
        self._fill = self.bar.create_rectangle(0,0,0,6,fill=GOLD,outline='')
        self._load_image(Path(asset_dir) if asset_dir else HERE/'assets')
        if self._photo is None:
            self.canvas.create_text(self.size[0]/2,self.size[1]/2,
                                    text='影之诗助手',fill=GOLD,
                                    font=('Microsoft YaHei UI',26,'bold'))
        self.window.update_idletasks()
        width,height = self.window.winfo_reqwidth(),self.window.winfo_reqheight()
        self.window.geometry('%dx%d%+d%+d'%(width,height,max(0,(sw-width)//2),max(0,(sh-height)//2)))
        if visible:
            self.window.deiconify()
            self.window.lift()
            self.window.update()
        self._tick()

    def _load_image(self, assets):
        import splash_gallery as gallery
        chosen=gallery.settings()
        fps = gallery.frame_limit(chosen, "active")
        self._frame_interval = 1 / fps
        key = chosen.get("active", gallery.DEFAULT)
        preferred = gallery.path_for(key, assets) if isinstance(key, str) and key else assets/gallery.DEFAULT
        for path in dict.fromkeys((preferred, assets/"startup.webp", assets/"startup.png")):
            if not path.is_file():
                continue
            try:
                from PIL import Image, ImageTk
                motion = chosen.get('splash_motion', True)
                if motion and path.with_suffix(".hd.mp4").is_file():
                    from page_artwork import video_for
                    self._video = video_for(path, fps, 960)
                poster = path.with_suffix(".hd.jpg") if self._video else path
                self._image = Image.open(poster if poster.is_file() else path)
                self._Image, self._ImageTk = Image, ImageTk
                self._draw_image()
                if self._video:
                    self._fallback_path = path
                    self._image.close()
                    self._image = None
                    self._video.start()
                    self._image_job = self.root.after(1, self._animate_video)
                elif motion:
                    self._start_image_animation()
                return
            except Exception:
                if self._video:
                    self._video.stop()
                    self._video = None
                if self._image:
                    self._image.close()
                    self._image = None
        # A first-run environment may have Tk but not Pillow yet.
        path=assets/'startup.png'
        if path.is_file():
            try:
                photo=tk.PhotoImage(master=self.canvas,file=str(path))
                factor=max(1,round(photo.width()/self.size[0]))
                self._photo=photo.subsample(factor,factor)
                self.canvas.itemconfigure(self._image_item,image=self._photo)
            except tk.TclError:
                pass

    def _start_image_animation(self):
        if getattr(self._image, 'n_frames', 1) > 1:
            now = time.monotonic()
            self._next_frame = now + self._frame_duration()
            self._schedule_frame(now)

    def _animate_video(self):
        self._image_job = None
        if self.closed or self._video is None:
            return
        if self._video.failed:
            self._video.stop()
            self._video = self._last_video_frame = None
            try:
                self._image = self._Image.open(self._fallback_path)
                self._start_image_animation()
            except (OSError, ValueError):
                pass
            return
        started = time.monotonic()
        frame = self._video.take()
        if frame is not None and frame[:2] != self._last_video_frame:
            self._last_video_frame = frame[:2]
            self._draw_image(frame[2])
        elapsed = time.monotonic() - started
        delay = 4 if frame is None else max(1, math.ceil((self._frame_interval - elapsed) * 1000))
        self._image_job = self.root.after(delay, self._animate_video)

    def _draw_image(self, frame=None):
        image=(self._image if frame is None else frame).convert('RGBA')
        if image.size!=self.size:
            from PIL import ImageOps
            image=ImageOps.fit(image,self.size,method=self._Image.Resampling.LANCZOS)
        # A short fade joins the illustration to the dark footer without a gap.
        if self._footer_fade is None:
            fade_size = (image.width, min(32, image.height))
            self._footer_fade = self._Image.new('RGBA', fade_size, DARK)
            self._footer_fade.putalpha(self._Image.linear_gradient('L').resize(fade_size))
        image.alpha_composite(self._footer_fade, (0, image.height - self._footer_fade.height))
        if self._photo is None:
            self._photo = self._ImageTk.PhotoImage(image, master=self.canvas)
            self.canvas.itemconfigure(self._image_item, image=self._photo)
        else:
            self._photo.paste(image)

    def _frame_duration(self):
        return max(.001, (self._image.info.get("duration") or 67) / 1000)

    def _schedule_frame(self, started):
        now = time.monotonic()
        work = now - started
        rest = work / 3 if self._frame_interval < 1 / 30 else work
        delay = max(self._next_frame - now, self._frame_interval - work, rest, .001)
        self._image_job = self.root.after(max(1, math.ceil(delay * 1000)), self._animate)

    def _animate(self):
        self._image_job=None
        if self.closed or self._image is None:
            return
        started = time.monotonic()
        if self._next_frame > started:
            self._schedule_frame(started)
            return
        try:
            for _ in range(4):
                if self._next_frame > started:
                    break
                self._frame = (self._frame + 1) % self._image.n_frames
                self._image.seek(self._frame)
                self._image.load()
                self._next_frame += self._frame_duration()
            self._draw_image()
        except (EOFError, OSError, ValueError):
            return
        if self._next_frame < started - .3:
            self._next_frame = started
        self._schedule_frame(started)

    def stage(self, message, target):
        if not self.closed:
            self.status.set(message)
            self.progress.stage(target)
            self.window.update_idletasks()

    def finish(self, on_done):
        if self.closed:
            on_done()
            return
        self._callback=on_done
        self.status.set('正在打开影之诗助手')
        self.progress.complete()

    def _tick(self):
        self._tick_job=None
        if self.closed:
            return
        now=time.monotonic()
        value=self.progress.advance(now-self._last_tick)
        self._last_tick=now
        width=max(1,self.bar.winfo_width())
        self.bar.coords(self._fill,0,0,width*value/100,6)
        if self.progress.ready and value>=100:
            self.bar.update_idletasks()
            self._tick_job=self.root.after(40,self._finish)
        else:
            self._tick_job=self.root.after(20,self._tick)

    def _finish(self):
        self._tick_job=None
        callback,self._callback=self._callback,None
        try:
            if callback:
                callback()
        finally:
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed=True
        for job in (self._tick_job,self._image_job):
            if job is not None:
                try:self.root.after_cancel(job)
                except tk.TclError:pass
        self._tick_job=self._image_job=None
        if self._video is not None:
            self._video.stop()
            self._video = self._last_video_frame = None
        if self._image is not None:
            self._image.close()
            self._image=None
        self._photo=None
        try:self.window.destroy()
        except tk.TclError:pass
