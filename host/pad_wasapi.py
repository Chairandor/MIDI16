"""Shared-mode WASAPI RAW playback for the Windows desktop."""
from array import array
import ctypes as c
from dataclasses import dataclass
from queue import Empty, SimpleQueue
import threading
from uuid import UUID
from weakref import WeakKeyDictionary

from music_core import SAMPLE_RATE


_POINTER = c.c_void_p
_UINT = c.c_uint32
_RESULT = c.c_long
_REF = c.byref
_RELEASE_SECONDS = .075
_BUS_LIMITS = {'live': 32, 'loop': 16, 'preview': 16, 'click': 1}


def _guid(value):
    return (c.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le)


def _method(obj, slot, result, *params):
    address = c.cast(obj, c.POINTER(c.POINTER(_POINTER)))[0][slot]
    call = c.WINFUNCTYPE(result, _POINTER, *params)(address)
    return lambda *args: call(obj, *args)


def _check(result, operation):
    if result < 0:
        raise OSError(f'{operation} (0x{result & 0xffffffff:08x})')


def _release(handle):
    if handle:
        _method(handle, 2, _UINT)()


class _PropertyKey(c.Structure):
    _fields_ = [('guid', c.c_ubyte * 16), ('property_id', _UINT)]


class _Properties(c.Structure):
    _fields_ = [('size', _UINT), ('offload', _UINT), ('category', _UINT), ('options', _UINT)]


def _named_endpoint(mm, ole, name):
    endpoints = _POINTER()
    pointer = c.POINTER(_POINTER)
    _check(_method(mm, 3, _RESULT, _UINT, _UINT, pointer)(0, 1, _REF(endpoints)), '枚举音频输出')
    try:
        count = _UINT()
        _check(_method(endpoints, 3, _RESULT, c.POINTER(_UINT))(_REF(count)), '读取设备数')
        key = _PropertyKey(_guid('a45c254e-df1c-4efd-8020-67d146a850e0'), 14)
        for index in range(count.value):
            endpoint, store = _POINTER(), _POINTER()
            _check(_method(endpoints, 4, _RESULT, _UINT, pointer)(index, _REF(endpoint)), '读取音频设备')
            keep = False
            try:
                _check(_method(endpoint, 4, _RESULT, _UINT, pointer)(0, _REF(store)), '读取设备属性')
                value = c.create_string_buffer(24)
                _check(_method(store, 5, _RESULT, c.POINTER(_PropertyKey), _POINTER)(
                    _REF(key), value), '读取设备名称')
                try:
                    if c.c_uint16.from_buffer(value).value == 31:
                        display_name = c.c_wchar_p.from_buffer(value,8).value
                        keep = display_name is not None and display_name.casefold() == name.casefold()
                finally:
                    ole.PropVariantClear(value)
                if keep:
                    return endpoint
            finally:
                _release(store)
                if not keep:
                    _release(endpoint)
    finally:
        _release(endpoints)
    raise OSError('找不到指定音频输出')


def _resample(pcm, rate):
    samples = array('h')
    samples.frombytes(pcm)
    if rate == SAMPLE_RATE:
        return array('f', (sample / 32768 for sample in samples))
    count = len(samples)
    if not count:
        return array('f')
    result = array('f')
    for frame in range(round(count * rate / SAMPLE_RATE)):
        base, fraction = divmod(frame * SAMPLE_RATE, rate)
        low = samples[base]
        high = samples[min(base + 1, count - 1)]
        result.append((low + (high - low) * fraction / rate) / 32768)
    return result


@dataclass
class _Voice:
    pcm: array
    gain: float
    bus: str
    sustained: bool
    gate: int | None
    cursor: int = 0


class _Mix:
    def __init__(self, rate):
        self.rate = rate
        self.release_frames = max(1, round(rate * _RELEASE_SECONDS))
        self.voices = []

    def add(self, sounds, gain, bus, duration):
        for pcm, sustained in sounds:
            lanes = [index for index, voice in enumerate(self.voices) if voice.bus == bus]
            if len(lanes) >= _BUS_LIMITS[bus]:
                del self.voices[lanes[0]]
            gate = round(duration * self.rate) if sustained and duration is not None else None
            self.voices.append(_Voice(pcm, gain, bus, sustained, gate))

    def stop(self, bus):
        self.voices = [voice for voice in self.voices if voice.bus != bus]

    def pedal_up(self):
        for voice in self.voices:
            if voice.bus == 'live' and voice.sustained:
                voice.gate = voice.cursor if voice.gate is None else min(voice.gate, voice.cursor)

    def render(self, frames, channels):
        if not self.voices:
            return None
        mix = [0.0] * frames
        remaining = []
        for voice in self.voices:
            length = len(voice.pcm)
            gate = length if voice.gate is None else voice.gate
            end = min(length, gate + self.release_frames)
            count = min(frames, end - voice.cursor)
            gain = voice.gain
            offset = voice.cursor
            full = max(0, min(count, gate - offset))
            for i in range(full):
                mix[i] += voice.pcm[offset+i] * gain
            for i in range(full, count):
                taper = (gate + self.release_frames - offset - i) / self.release_frames
                mix[i] += voice.pcm[offset+i] * gain * taper
            voice.cursor += count
            if voice.cursor < end:
                remaining.append(voice)
        self.voices = remaining
        limited = (max(-1.0, min(1.0, value)) for value in mix)
        return array('f', (value for sample in limited for value in (sample,) * channels))


class RawOutput:
    """Render one device period ahead. All COM objects live on the render thread."""

    def __init__(self, device_name=None):
        self.device_name = device_name
        self.ready = threading.Event()
        self.quit = threading.Event()
        self.commands = SimpleQueue()
        self.available = False
        self.error = None
        self.samples = WeakKeyDictionary()
        self.worker = threading.Thread(target=self._run, name='wasapi-raw', daemon=True)
        self.worker.start()
        if not self.ready.wait(3) or not self.available:
            self.close()
            raise OSError('无法初始化低延迟输出') from self.error

    def prepare(self, sound):
        pcm = self.samples.get(sound)
        if pcm is None:
            pcm = _resample(sound.get_raw(), self.rate)
            self.samples[sound] = pcm
        return pcm

    def play(self, sounds, gain, bus, duration=None):
        data = tuple((self.prepare(sound), sustained) for sound, sustained in sounds)
        self.commands.put(('play', data, gain, bus, duration))

    def stop(self, bus):
        self.commands.put(('stop', bus))

    def pedal_up(self):
        self.commands.put(('release',))

    def close(self):
        self.quit.set()
        self.worker.join(timeout=1)

    def _run(self):
        audio_started = False
        device, client, renderer, fmt, event, mm = (_POINTER() for _ in range(6))
        initialized = False
        ole = c.OleDLL('ole32')
        kernel = c.WinDLL('kernel32', use_last_error=True)
        kernel.CreateEventW.argtypes = [_POINTER,c.c_int,c.c_int,c.c_wchar_p]
        kernel.CreateEventW.restype = _POINTER
        kernel.WaitForSingleObject.argtypes = [_POINTER,_UINT]
        kernel.WaitForSingleObject.restype = _UINT
        kernel.CloseHandle.argtypes = [_POINTER]
        pointer = c.POINTER(_POINTER)
        try:
            ole.CoInitializeEx(None,0)
            initialized = True
            ole.CoCreateInstance(_guid('bcde0395-e52f-467c-8e3d-c4579291692e'), None, 23,
                                 _guid('a95664d2-9614-4f35-a746-de8db63617e6'), _REF(mm))
            if self.device_name:
                device = _named_endpoint(mm, ole, self.device_name)
            else:
                _check(_method(mm, 4, _RESULT, _UINT, _UINT, pointer)(0, 1, _REF(device)), '选择默认输出')
            _check(_method(device, 3, _RESULT, _POINTER, _UINT, _POINTER, pointer)(
                _guid('7ed4ee07-8e67-4cd4-8c1a-2b7a5987ad42'), 23, None, _REF(client)), '打开 WASAPI 3')
            props = _Properties(c.sizeof(_Properties),0,6,1)  # GameEffects, RAW, shared mode.
            _check(_method(client,16,_RESULT,c.POINTER(_Properties))(_REF(props)), '启用 RAW')
            _check(_method(client, 8, _RESULT, pointer)(_REF(fmt)), '读取设备格式')
            self.rate = c.c_uint32.from_address(fmt.value + 4).value
            channels = c.c_uint16.from_address(fmt.value + 2).value
            tag = c.c_uint16.from_address(fmt.value).value
            bits = c.c_uint16.from_address(fmt.value + 14).value
            if tag == 0xfffe and c.c_uint16.from_address(fmt.value + 16).value >= 22:
                tag = c.c_uint16.from_address(fmt.value + 24).value
            if (tag,bits) != (3,32) or channels not in (1,2):
                raise OSError('低延迟输出要求单声道或立体声浮点混音格式')
            periods = [_UINT() for _ in range(4)]
            period_params = [c.POINTER(_UINT)] * 4
            _check(_method(client,18,_RESULT,_POINTER,*period_params)(
                fmt,*map(_REF,periods)), '查询设备缓冲周期')
            period = periods[2].value
            if not period:
                raise OSError('设备没有可用的低延迟周期')
            _check(_method(client,20,_RESULT,_UINT,_UINT,_POINTER,_POINTER)(
                0x40000,period,fmt,None), '打开低延迟共享流')
            event = kernel.CreateEventW(None,0,0,None)
            if not event:
                raise OSError('无法创建音频事件')
            _check(_method(client,13,_RESULT,_POINTER)(event), '设置音频事件')
            _check(_method(client,14,_RESULT,_POINTER,pointer)(
                _guid('f294acfc-3146-4483-a7bf-addca7c260e2'),_REF(renderer)), '获取渲染端口')
            size, padding, target = _UINT(), _UINT(), _POINTER()
            _check(_method(client,4,_RESULT,c.POINTER(_UINT))(_REF(size)), '读取缓冲长度')
            get_padding = _method(client,6,_RESULT,c.POINTER(_UINT))
            take = _method(renderer,3,_RESULT,_UINT,pointer)
            put = _method(renderer,4,_RESULT,_UINT,_UINT)
            _check(take(period,_REF(target)), '预填缓冲')
            _check(put(period,2), '预填静音')
            _check(_method(client,10,_RESULT)(), '启动音频')
            audio_started = True
            mix = _Mix(self.rate)
            self.available = True
            self.ready.set()
            while not self.quit.is_set():
                kernel.WaitForSingleObject(event, max(2, round(period * 1000 / self.rate)))
                _check(get_padding(_REF(padding)), '读取待播样本')
                frames = min(size.value,period) - padding.value
                if frames <= 0:
                    continue
                self._drain(mix)
                pcm = mix.render(frames,channels)
                _check(take(frames,_REF(target)), '请求音频缓冲')
                if pcm is not None:
                    c.memmove(target, pcm.buffer_info()[0], len(pcm) * pcm.itemsize)
                _check(put(frames,0 if pcm is not None else 2), '写入音频')
        except Exception as exc:
            self.error = exc
        finally:
            self.available = False
            self.ready.set()
            if audio_started:
                _method(client,11,_RESULT)()
            for handle in (renderer,client,device,mm):
                _release(handle)
            if event:
                kernel.CloseHandle(event)
            if fmt:
                ole.CoTaskMemFree(fmt)
            if initialized:
                ole.CoUninitialize()

    def _drain(self, mix):
        while True:
            try:
                command, *args = self.commands.get_nowait()
            except Empty:
                return
            if command == 'play':
                mix.add(*args)
            elif command == 'stop':
                mix.stop(*args)
            else:
                mix.pedal_up()
