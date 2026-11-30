"""Headless Beetle PSX / SwanStation driver for X-Men: COTA (reused from xvsf).

    from common.emu import E
    e = E()                  # boots disc/cota.cue
    e.step(60, "start"); e.shot("title"); e.u32(0x800e0600)
"""
import sys, os, ctypes as C

sys.path.insert(0, r"F:\Isos\Saturn\snatcher\lib")
from emurun import Emu, BTN

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
DEFAULT_CUE = os.path.join(ROOT, "disc", "msh.cue")

BTN = dict(BTN)
BTN["l2"] = 12
BTN["r2"] = 13


class E(Emu):
    def _env(self, cmd, data):
        if os.environ.get("PSXCORE") == "swan" and (cmd & 0xFFFF) == 15 and data:
            key = C.string_at(C.cast(data, C.POINTER(C.c_char_p))[0]).decode()
            if key == "swanstation_Console_Enable8MBRAM" and os.environ.get("SWAN8") == "1":
                self._ob8 = C.c_char_p(b"true")
                C.cast(data, C.POINTER(C.c_void_p))[1] = C.cast(self._ob8, C.c_void_p)
                return True
            if key == "swanstation_CPU_ExecutionMode" and os.environ.get("SWMODE"):
                self._obm = C.c_char_p(os.environ["SWMODE"].encode())
                C.cast(data, C.POINTER(C.c_void_p))[1] = C.cast(self._obm, C.c_void_p)
                return True
        return super()._env(cmd, data)

    def __init__(self, cue=DEFAULT_CUE, **kw):
        self.root = ROOT
        self.work = os.path.join(ROOT, "work")
        for d in ("emu", "states"):
            os.makedirs(os.path.join(self.work, d), exist_ok=True)
        cwd = os.getcwd()
        os.chdir(self.root)
        if os.environ.get("PSXCORE") == "swan" and "core" not in kw:
            kw["core"] = os.path.join(
                os.environ["APPDATA"], "emudeck", "Emulators", "RetroArch", "cores",
                "swanstation_libretro.dll",
            )
        super().__init__(**kw)
        self.options["beetle_psx_hw_renderer"] = "software"
        if os.environ.get("PSXCORE") == "swan":
            self.options.update({
                "swanstation_GPU_Renderer": "Software",
                "swanstation_BIOS_PatchFastBoot": "false",
                "swanstation_CDROM_RegionCheck": "false",
            })
            if os.environ.get("SWMODE"):
                self.options["swanstation_CPU_ExecutionMode"] = os.environ["SWMODE"]
            if os.environ.get("SWAN8") == "1":
                self.options["swanstation_Console_Enable8MBRAM"] = "true"
        self.pads = {0: set(), 1: set()}
        self.load(cue)
        os.chdir(cwd)
        c = self.core
        c.retro_get_memory_data.restype = C.c_void_p
        c.retro_get_memory_size.restype = C.c_size_t
        self._ram = c.retro_get_memory_data(2)
        self.mask = 0x1FFFFF
        if os.environ.get("SWAN8") == "1":
            self.mask = c.retro_get_memory_size(2) - 1
        self.f = 0

    def _input(self, port, device, index, ident):
        return 1 if device == 1 and ident in self.pads.get(port, ()) else 0

    def ram(self, a, n): return C.string_at(self._ram + (a & self.mask), n)
    def allram(self): return C.string_at(self._ram, self.mask + 1)
    def poke(self, a, data): C.memmove(self._ram + (a & self.mask), data, len(data))
    def u8(self, a): return self.ram(a, 1)[0]
    def u16(self, a): return int.from_bytes(self.ram(a, 2), "little")
    def u32(self, a): return int.from_bytes(self.ram(a, 4), "little")
    def s16(self, a): return int.from_bytes(self.ram(a, 2), "little", signed=True)

    def step(self, n=1, hold=None, p2=None):
        if hold is not None:
            self.pads[0] = {BTN[b] for b in hold.split("+")} if hold else set()
        if p2 is not None:
            self.pads[1] = {BTN[b] for b in p2.split("+")} if p2 else set()
        for _ in range(n):
            self.run()
            self.f += 1

    def tap(self, btn, hold=3, after=10, port=0):
        if port == 0:
            self.step(hold, btn); self.step(after, "")
        else:
            self.step(hold, None, btn); self.step(after, None, "")

    def shot(self, name):
        p = os.path.join(self.work, "emu", name + ".png")
        self.image().save(p)
        return p

    def dump(self, name):
        p = os.path.join(self.work, name + ".bin")
        open(p, "wb").write(self.allram())
        return p

    SFX = ("_swan8" if os.environ.get("SWAN8") == "1" else "_swan") if os.environ.get("PSXCORE") == "swan" else ""

    def save(self, name):
        open(os.path.join(self.work, "states", name + self.SFX + ".st"), "wb").write(self.state())

    def loadst(self, name):
        self.restore(open(os.path.join(self.work, "states", name + self.SFX + ".st"), "rb").read())


def sheet(paths, out, cols=6, scale=0.5):
    from PIL import Image, ImageDraw
    ims = [Image.open(p) for p in paths]
    w = int(max(i.width for i in ims) * scale)
    h = int(max(i.height for i in ims) * scale) + 12
    rows = (len(ims) + cols - 1) // cols
    S = Image.new("RGB", (w * cols, h * rows), (40, 40, 40))
    d = ImageDraw.Draw(S)
    for k, (p, im) in enumerate(zip(paths, ims)):
        x, y = (k % cols) * w, (k // cols) * h
        S.paste(im.resize((int(im.width * scale), int(im.height * scale))), (x, y + 12))
        d.text((x + 2, y), os.path.splitext(os.path.basename(p))[0], fill=(255, 255, 0))
    S.save(out)
    return out
